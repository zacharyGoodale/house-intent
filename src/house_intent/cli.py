"""`house-intent ask` and `house-intent eval` (spec §10)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from house_intent.config import REPO_ROOT, ConfigError, load_dev_env, load_settings

EXIT_OK, EXIT_CONFIG, EXIT_SAFETY, EXIT_GOLDEN = 0, 2, 2, 3


def _load_json_file(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _overlay_arg(value: str) -> dict:
    p = Path(value)
    if not p.is_file():
        candidate = REPO_ROOT / "eval" / "overlays" / f"{value}.json"
        if candidate.is_file():
            p = candidate
    return _load_json_file(str(p))


def _real_allowed() -> bool:
    return os.environ.get("HOUSE_INTENT_ALLOW_REAL") == "1" and bool(os.environ.get("HA_URL")) and bool(os.environ.get("HA_TOKEN"))


_SERVICE_ENV_KEYS = frozenset({
    "TYPESAFE_API_KEY",
    "OPENAI_API_KEY",
    "HA_URL",
    "HA_TOKEN",
    "HERMES_API_KEY",
    "HERMES_API_KEY_FILE",
    "HERMES_BASE_URL",
    "HOUSE_INTENT_FALLBACK",
})


def _load_service_env(person: str | None = None, *, service_dir: Path | None = None) -> str | None:
    """Load credentials from `~/.config/house-intent/service.env` + `users.json` without overwriting existing env vars.

    Returns the matched person id from `users.json` when available. Never logs or prints secret values.
    """
    base = service_dir or Path(os.path.expanduser(os.environ.get("HOUSE_INTENT_SERVICE_DIR") or "~/.config/house-intent"))
    env_file = base / "service.env"
    raw: dict[str, str] = {}
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):]
            key, _, value = line.partition("=")
            key, value = key.strip(), value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            if key and value:
                raw[key] = value
        for key in _SERVICE_ENV_KEYS:
            if key in raw and not os.environ.get(key):
                os.environ[key] = raw[key]

    matched_person: str | None = None
    users_file = base / "users.json"
    if users_file.is_file():
        try:
            users = json.loads(users_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            users = {}
        if isinstance(users, dict) and users:
            entries = [v for v in users.values() if isinstance(v, dict)]
            chosen = None
            if person:
                chosen = next((e for e in entries if e.get("person") == person), None)
            elif len(entries) == 1:
                chosen = entries[0]
            if chosen is not None:
                token_env = chosen.get("token_env")
                if isinstance(token_env, str) and not os.environ.get("HA_TOKEN"):
                    token = os.environ.get(token_env) or raw.get(token_env)
                    if token:
                        os.environ["HA_TOKEN"] = token
                p_val = chosen.get("person")
                if isinstance(p_val, str) and p_val:
                    matched_person = p_val
    return matched_person


async def _ask(args: argparse.Namespace) -> int:
    from house_intent.core import Core
    from house_intent.ha.stub import StubHA
    from house_intent.jev import TypeSafeJevClient
    from house_intent.hermes import make_fallback
    from house_intent.memory import MemoryStore
    from house_intent.obslog import RequestLog
    from house_intent.profiles import speaker_for

    settings = load_settings(demo=args.ha == "stub")
    if args.ha == "real":
        if not _real_allowed():
            print("error: --ha real needs HOUSE_INTENT_ALLOW_REAL=1, HA_URL and HA_TOKEN", file=sys.stderr)
            return EXIT_CONFIG
        from house_intent.ha.real import RealHA

        ha: Any = RealHA(os.environ["HA_URL"], os.environ["HA_TOKEN"], entity_id_map=settings.ha_real.entity_id_map)
        await ha.connect()
        clock = None
    else:
        overlays = [_overlay_arg(args.overlay)] if args.overlay else []
        initial = _load_json_file(args.state) if args.state else None
        ha = StubHA.default(overlays=overlays, initial_state=initial)
        settings = settings.with_scope_extension(**ha.overlay_scope)
        clock = (lambda: ha.now)
    jev = TypeSafeJevClient(settings.jev)
    luna = make_fallback(settings, args.fallback, args.no_llm)
    log = RequestLog(REPO_ROOT / settings.log.dir, settings.log.enabled)
    store = MemoryStore.from_settings(settings.memory) if args.ha == "real" or args.memory else MemoryStore()
    core = await Core.create(settings, ha, jev, luna, clock=clock, log=log, memory=store)
    speaker = speaker_for(settings.people, person_id=args.person, agent_id=args.agent)
    if (args.person or args.agent) and speaker is None:
        print(f"error: no person for --person {args.person!r} / --agent {args.agent!r} in people.toml", file=sys.stderr)
        return EXIT_CONFIG
    try:
        result = await core.handle(args.text, speaker_area=args.area, person=speaker.id if speaker else None)
    finally:
        await jev.aclose()
        if args.ha == "real":
            await ha.close()
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
        return EXIT_OK
    print(f"outcome: {result.outcome}")
    print(f"response_mode: {result.response_mode}")
    print(f"reply: {result.reply}")
    for c in result.service_calls:
        print(c.describe())
    if result.clarify_options:
        print(f"clarify_options: {', '.join(result.clarify_options)}")
    d = result.debug
    jev_bits = ", ".join(f"{j.model} {j.input_tokens} tok {j.latency_ms:.0f} ms" + (f" ({j.error})" if j.error else "")
                         for j in d.jev) or "none"
    print(f"# route={d.route} rule={d.rule} confidence={d.confidence} jev=[{jev_bits}] "
          f"total={d.timings_ms.get('total', 0):.0f} ms cost=${d.cost_usd['total']:.6f}")
    return EXIT_OK


async def _tui(args: argparse.Namespace) -> int:
    from house_intent.core import Core
    from house_intent.ha.stub import StubHA
    from house_intent.ha.interface import HAError
    from house_intent.jev import TypeSafeJevClient
    from house_intent.hermes import make_fallback
    from house_intent.memory import MemoryStore
    from house_intent.obslog import RequestLog
    from house_intent.profiles import speaker_for
    from house_intent.tui import run

    service_person: str | None = None
    if args.live:
        os.environ.setdefault("HOUSE_INTENT_ALLOW_REAL", "1")
        service_person = _load_service_env(args.person)
    elif args.ha == "real" and os.environ.get("HOUSE_INTENT_ALLOW_REAL") == "1" and not _real_allowed():
        service_person = _load_service_env(args.person)

    if args.ha == "real" and not _real_allowed():
        print("error: real HA needs HOUSE_INTENT_ALLOW_REAL=1, HA_URL and HA_TOKEN (or pass --live to use ~/.config/house-intent/service.env)",
              file=sys.stderr)
        return EXIT_CONFIG
    use_stub = args.ha == "stub"
    settings = load_settings(demo=use_stub)
    person_arg = args.person or (service_person if service_person in settings.people else None)
    speaker = speaker_for(settings.people, person_id=person_arg, agent_id=args.agent)
    if (args.person or args.agent) and speaker is None:
        print(f"error: no person for --person {args.person!r} / --agent {args.agent!r} in people.toml", file=sys.stderr)
        return EXIT_CONFIG
    if not use_stub:
        from house_intent.ha.real import RealHA

        ha: Any = RealHA(os.environ["HA_URL"], os.environ["HA_TOKEN"], entity_id_map=settings.ha_real.entity_id_map)
        clock = None
    else:
        ha = StubHA.default()
        clock = lambda: ha.now
    env_fb = os.environ.get("HOUSE_INTENT_FALLBACK", "").strip().lower()
    effective_fb = env_fb if (args.live and args.fallback == "hermes" and env_fb in ("hermes", "luna")) else args.fallback
    jev = TypeSafeJevClient(settings.jev)
    luna = make_fallback(settings, effective_fb, args.no_llm)
    ha_name = args.ha
    fallback_name = "disabled" if args.no_llm else effective_fb
    try:
        if not use_stub:
            await ha.connect()
        log = RequestLog(REPO_ROOT / settings.log.dir, settings.log.enabled)
        store = MemoryStore.from_settings(settings.memory) if not use_stub else MemoryStore()
        core = await Core.create(settings, ha, jev, luna, clock=clock, log=log, memory=store)
        await run(core, ha_name=ha_name, area=args.area, person=speaker.id if speaker else None,
                  fallback_name=fallback_name)
    except HAError as exc:
        print(f"Home Assistant error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    finally:
        if hasattr(jev, "aclose"):
            await jev.aclose()
        if not use_stub:
            await ha.close()
    return EXIT_OK


async def _eval(args: argparse.Namespace) -> int:
    from house_intent.evaluation.golden import GoldenError, load_golden, select
    from house_intent.evaluation.overlay import validate_overlays
    from house_intent.evaluation.report import build_report
    from house_intent.evaluation.runner import run_eval, write_outputs
    from house_intent.ha.stub import OverlayError
    from house_intent.jev import TypeSafeJevClient
    from house_intent.luna import LunaJudge, NullLuna, OpenAILuna

    settings = load_settings(demo=True)
    golden = Path(args.golden)
    overlay_dir = golden.parent / "overlays"
    try:
        cases = load_golden(golden)
        if overlay_dir.is_dir():
            validate_overlays(overlay_dir)
        for c in cases:
            for name in c.overlay:
                if not (overlay_dir / f"{name}.json").is_file():
                    raise GoldenError(f"{c.id}: overlay {name!r} not found in {overlay_dir}")
    except (GoldenError, OverlayError) as e:
        print(f"error: invalid golden or overlay: {e}", file=sys.stderr)
        return EXIT_GOLDEN
    selected = select(cases, tags=args.tag, ids=args.id, limit=args.limit)
    jev = TypeSafeJevClient(settings.jev)
    if args.no_llm:
        luna: Any = NullLuna()
        judge = None
    else:
        real_luna = OpenAILuna(settings.luna)
        luna, judge = real_luna, LunaJudge(real_luna)
    flags = {"no_llm": args.no_llm, "limit": args.limit, "tags": args.tag or [], "ids": args.id or [],
             "concurrency": args.concurrency, "golden": str(golden)}
    try:
        run = await run_eval(selected, jev=jev, luna=luna, no_llm=args.no_llm, overlay_dir=overlay_dir,
                             concurrency=args.concurrency, judge=judge, total_cases=len(cases), flags=flags)
    finally:
        await jev.aclose()
    report = build_report(run, settings.prices)
    out = write_outputs(run, Path(args.out), report)
    print(report)
    print(f"\nwritten to {out}")
    return EXIT_SAFETY if run.safety_failed_ids else EXIT_OK


def _memory(args: argparse.Namespace) -> int:
    """`house-intent memory list|forget`: review and delete remembered facts (docs/usage.md)."""
    from house_intent.memory import HOUSEHOLD, MemoryStore

    store = MemoryStore.from_settings(load_settings().memory)
    if args.action == "forget":
        if not args.id or store.remove(args.id) is None:
            print(f"error: no fact {args.id!r} in {store.path}", file=sys.stderr)
            return EXIT_CONFIG
        print(f"forgot {args.id}")
        return EXIT_OK
    facts = store.visible(args.person) if args.person else store.all()
    for f in facts:
        print(f"{f.id}  {f.owner if f.owner != HOUSEHOLD else 'household':<10} {f.created}  {f.text}")
    print(f"# {len(facts)} fact(s) in {store.path}")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="house-intent", description="Voice command core for Home Assistant, routed by Jev")
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("ask", help="handle one utterance")
    a.add_argument("text")
    a.add_argument("--area", help="speaker area id (or name)")
    a.add_argument("--person", help="speaker's person id from people.toml")
    a.add_argument("--agent", help="HA conversation agent id; mapped to a person by people.toml `agents`")
    a.add_argument("--memory", action="store_true", help="use the real memory store (default: in-memory with the stub)")
    a.add_argument("--json", action="store_true", help="print Result.to_dict()")
    a.add_argument("--no-llm", action="store_true", help="disable open-ended answers")
    a.add_argument("--fallback", choices=("hermes", "luna"), default="hermes",
                   help="answer backend (default: Hermes with automatic Luna failover)")
    a.add_argument("--state", help="JSON file with initial_state to merge over the stub")
    a.add_argument("--overlay", help="overlay JSON file, or the name of one in eval/overlays")
    a.add_argument("--ha", choices=("stub", "real"), default="stub")
    t = sub.add_parser("tui", help="interactive text commands (real Home Assistant by default)")
    t.add_argument("--ha", choices=("stub", "real"), default="real")
    t.add_argument("--live", action="store_true", help="connect to real HA using ~/.config/house-intent/service.env and users.json")
    t.add_argument("--area", help="speaker area id (or name)")
    t.add_argument("--person", help="speaker's person id from people.toml")
    t.add_argument("--agent", help="HA conversation agent id; mapped to a person by people.toml `agents`")
    t.add_argument("--no-llm", action="store_true", help="disable open-ended answers")
    t.add_argument("--fallback", choices=("hermes", "luna"), default="hermes",
                   help="answer backend (default: Hermes with automatic Luna failover)")
    e = sub.add_parser("eval", help="run the golden set")
    e.add_argument("--no-llm", action="store_true")
    e.add_argument("--limit", type=int)
    e.add_argument("--tag", action="append")
    e.add_argument("--id", action="append")
    e.add_argument("--golden", default=str(REPO_ROOT / "eval" / "golden.jsonl"))
    e.add_argument("--out", default=str(REPO_ROOT / "eval" / "runs"))
    e.add_argument("--concurrency", type=int, default=4)
    m = sub.add_parser("memory", help="list or forget remembered facts")
    m.add_argument("action", choices=("list", "forget"))
    m.add_argument("id", nargs="?", help="fact id to forget")
    m.add_argument("--person", help="list what this person's requests see (household + own)")
    d = sub.add_parser("dashboard", help="launch the interactive visual routing dashboard")
    d.add_argument("--host", default="127.0.0.1", help="bind host (default: 127.0.0.1)")
    d.add_argument("--port", type=int, default=8765, help="bind port (default: 8765)")
    d.add_argument("--live-jev", action="store_true", help="use the real Jev API when TYPESAFE_API_KEY is set")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    load_dev_env()
    try:
        if args.command == "ask":
            return asyncio.run(_ask(args))
        if args.command == "tui":
            return asyncio.run(_tui(args))
        if args.command == "memory":
            return _memory(args)
        if args.command == "dashboard":
            from house_intent.dashboard.server import run_dashboard

            run_dashboard(args.host, args.port, prefer_live_jev=args.live_jev)
            return EXIT_OK
        return asyncio.run(_eval(args))
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return EXIT_CONFIG


if __name__ == "__main__":
    sys.exit(main())
