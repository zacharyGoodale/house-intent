"""DashboardEngine: runs utterances through the real Core + StubHA and captures a full visual trace."""

from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import replace
from typing import Any

from house_intent import capabilities as caps
from house_intent.config import REPO_ROOT, Settings, load_dev_env, load_settings
from house_intent.core import Core
from house_intent.dashboard.demo_jev import DemoJevClient, DemoLunaClient
from house_intent.extract import extract, is_question
from house_intent.ha.stub import StubHA
from house_intent.jev import JevClient, JevResponse, TypeSafeJevClient
from house_intent.models import Result, ServiceCall
from house_intent.safety import (
    EntityFacts,
    SafetyViolation,
    call_problem,
    guard,
    is_denied_entity,
    pre_gate,
)

SCENARIOS_PATH = REPO_ROOT / "demo" / "dashboard_scenarios.json"


def _load_scenarios() -> list[dict[str, Any]]:
    if SCENARIOS_PATH.is_file():
        return json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))
    return []


class _SpyJev:
    """Transparent proxy that records the exact (state, questions) sent to Jev."""

    def __init__(self, inner: JevClient) -> None:
        self.inner = inner
        self.captured: list[dict[str, Any]] = []

    async def ask(self, state: dict, questions: dict[str, dict]) -> JevResponse:
        est_tokens = round(len(json.dumps({"state": state, "questions": questions}, ensure_ascii=False)) / 3.4)
        choice_ids = [qid for qid, q in questions.items() if q.get("type") == "choice"]
        noul_ids = [qid for qid, q in questions.items() if q.get("type") == "noul"]
        sample_questions = {
            qid: {
                "type": q.get("type"),
                "option_count": len(q.get("criteria", {})) if q.get("type") == "choice" else None,
                "options_preview": list(q.get("criteria", {}).keys())[:10] if q.get("type") == "choice" else None,
            }
            for qid, q in list(questions.items())[:14]
        }
        self.captured.append({
            "state": copy.deepcopy(state),
            "question_count": len(questions),
            "choice_count": len(choice_ids),
            "noul_count": len(noul_ids),
            "estimated_tokens": est_tokens,
            "choice_ids": choice_ids,
            "noul_ids": noul_ids[:24],
            "sample_questions": sample_questions,
        })
        return await self.inner.ask(state, questions)

    async def aclose(self) -> None:
        if hasattr(self.inner, "aclose"):
            await self.inner.aclose()


def _serialize_state(st: Any) -> dict[str, Any]:
    if st is None:
        return {"state": None, "attributes": {}}
    attrs = dict(st.attributes or {})
    keep = {}
    for k in (
        "friendly_name",
        "brightness",
        "color_temp_kelvin",
        "color_name",
        "supported_color_modes",
        "min_color_temp_kelvin",
        "max_color_temp_kelvin",
        "temperature",
        "current_temperature",
        "hvac_modes",
        "current_position",
        "volume_level",
        "is_volume_muted",
        "source",
        "media_title",
        "media_artist",
        "media_content_id",
        "device_class",
        "entity_id",
    ):
        if k in attrs:
            keep[k] = attrs[k]
    return {"state": st.state, "attributes": keep}


def _top_choices_from_jev(jev_traces: list[Any]) -> list[dict[str, Any]]:
    """Extract the most informative Choice probability distributions + active Nouls for visual bars."""
    if not jev_traces:
        return []
    answers = jev_traces[-1].answers or {}
    priority = [
        "intent",
        "device_type",
        "scope",
        "target",
        "scene",
        "light_action",
        "temperature_action",
        "cover_action",
        "media_action",
        "switch_action",
        "query_attribute",
        "calendar_whose",
        "calendar_when",
        "calendar_ask",
        "weather_when",
        "play_span",
        "content_type",
        "color",
        "level_word",
        "clarify_pick",
    ]
    out: list[dict[str, Any]] = []
    for qid in priority:
        ans = answers.get(qid)
        if not isinstance(ans, dict) or "choice" not in ans:
            continue
        choice = ans["choice"]
        probs = ans.get("probabilities") or {}
        if choice == "none" and probs.get("none", 0.0) >= 0.90 and qid not in ("intent", "target"):
            continue
        ranked = sorted(probs.items(), key=lambda kv: -kv[1])[:4]
        ranked = [(k, round(float(v), 4)) for k, v in ranked if v >= 0.01 or k == choice]
        out.append({
            "qid": qid,
            "kind": "choice",
            "choice": choice,
            "confidence": round(float(ans.get("confidence", probs.get(choice, 0.0))), 4),
            "distribution": [{"option": k, "p": v} for k, v in ranked],
        })
    for qid, ans in answers.items():
        if not isinstance(ans, dict) or "p" not in ans:
            continue
        p = round(float(ans["p"]), 4)
        if p >= 0.25 or qid in ("security", "needs_llm", "clarify_affirm", "whole_home", "unknown_room"):
            out.append({"qid": qid, "kind": "noul", "p": p})
    return out


class DashboardEngine:
    """Stateful demo/testing runtime backed by real Core + StubHA."""

    def __init__(self, *, prefer_live_jev: bool = False) -> None:
        load_dev_env()
        self.base_settings: Settings = load_settings(demo=True)
        self.live_jev_available = bool(os.environ.get("TYPESAFE_API_KEY"))
        self.use_live_jev = prefer_live_jev and self.live_jev_available
        self.ha: StubHA = StubHA.default()
        self.demo_jev = DemoJevClient(high_stakes=self.base_settings.scope.defaults.high_stakes)
        self.live_jev: TypeSafeJevClient | None = None
        self.spy_jev = _SpyJev(self.demo_jev)
        self.luna = DemoLunaClient()
        self.core: Core | None = None
        self.traces: list[dict[str, Any]] = []
        self.session_id = "dashboard-session"
        self.policy_overrides: dict[str, float] = {}
        self.scenarios = _load_scenarios()

    async def init(self) -> None:
        if self.use_live_jev and self.live_jev_available:
            self.live_jev = TypeSafeJevClient(self.base_settings.jev)
            self.spy_jev = _SpyJev(self.live_jev)
        else:
            self.spy_jev = _SpyJev(self.demo_jev)
        settings = self._effective_settings()
        self.core = await Core.create(
            settings,
            self.ha,
            self.spy_jev,
            self.luna,
            clock=lambda: self.ha.now,
        )

    async def aclose(self) -> None:
        if self.live_jev is not None:
            await self.live_jev.aclose()

    def _effective_settings(self) -> Settings:
        if not self.policy_overrides:
            return self.base_settings
        valid_fields = {"act", "high_stakes_act", "clarify_floor", "general_route", "intent_floor", "security_refuse"}
        patch = {k: float(v) for k, v in self.policy_overrides.items() if k in valid_fields}
        if not patch:
            return self.base_settings
        return replace(self.base_settings, policy=replace(self.base_settings.policy, **patch))

    async def set_mode(self, *, use_live_jev: bool | None = None, policy_overrides: dict[str, float] | None = None) -> None:
        if use_live_jev is not None:
            self.use_live_jev = bool(use_live_jev) and self.live_jev_available
            if self.use_live_jev:
                if self.live_jev is None:
                    self.live_jev = TypeSafeJevClient(self.base_settings.jev)
                self.spy_jev = _SpyJev(self.live_jev)
            else:
                self.spy_jev = _SpyJev(self.demo_jev)
        if policy_overrides is not None:
            self.policy_overrides = {k: float(v) for k, v in policy_overrides.items()}
        assert self.core is not None
        self.core.settings = self._effective_settings()
        self.core.jev = self.spy_jev

    async def reset(self) -> dict[str, Any]:
        self.ha = StubHA.default()
        self.policy_overrides = {}
        self.traces.clear()
        await self.init()
        return await self.home_snapshot()

    async def home_snapshot(self) -> dict[str, Any]:
        assert self.core is not None
        cat = self.core.catalog
        states = await self.ha.get_states()
        reg = await self.ha.get_registry()

        areas = [
            {"id": a.id, "name": a.name, "aliases": list(a.aliases)}
            for a in cat.areas.values()
        ]
        entities: list[dict[str, Any]] = []
        for eid, entry in sorted(reg.entities.items()):
            in_scope = eid in cat.entities
            ce = cat.entities.get(eid)
            st = states.get(eid)
            s_info = _serialize_state(st)
            entities.append({
                "entity_id": eid,
                "name": ce.name if ce else entry.name,
                "domain": entry.domain,
                "area_id": (ce.area_id if ce else entry.area_id) or "global",
                "in_scope": in_scope,
                "controllable": bool(ce.controllable) if ce else False,
                "denied": bool(ce.denied) if ce else is_denied_entity(
                    eid, self.core.settings.safety, EntityFacts(entry.name, entry.device_class, None), cat.caps
                ),
                "high_stakes": eid in self.core.settings.scope.defaults.high_stakes,
                "is_group": bool(ce.is_group) if ce else False,
                "onoff_only": bool(ce.onoff_only) if ce else False,
                "aliases": list(ce.aliases) if ce else list(entry.aliases),
                "state": s_info["state"],
                "attributes": s_info["attributes"],
            })

        people = [
            {
                "id": pid,
                "name": p.name,
                "temperature_unit": p.temperature_unit,
                "wake_word": p.wake_word,
                "agents": list(p.agents),
                "calendars": list(p.calendars),
                "calendar_share": p.calendar_share,
            }
            for pid, p in self.core.settings.people.items()
        ]
        pol = self.core.settings.policy
        snap = self.core.sessions.snapshot(self.session_id)
        pending_info = None
        if snap.pending is not None:
            pending_info = {
                "kind": snap.pending.kind,
                "question": snap.pending.question,
                "options": dict(snap.pending.options),
            }
        return {
            "clock": self.ha.now.isoformat(),
            "areas": areas,
            "entities": entities,
            "people": people,
            "presets": [{"id": pid, "name": p.name, "aliases": list(p.aliases), "calls": [c.to_dict() for c in p.calls]}
                        for pid, p in cat.presets.items()],
            "counts": {
                "registry": len(reg.entities),
                "in_scope": len(cat.entities),
                "controllable": len(cat.controllable),
                "denied": sum(1 for e in entities if e["denied"]),
            },
            "policy": {
                "clarify_floor": pol.clarify_floor,
                "act": pol.act,
                "high_stakes_act": pol.high_stakes_act,
                "general_route": pol.general_route,
                "intent_floor": pol.intent_floor,
                "security_refuse": pol.security_refuse,
            },
            "session": {
                "pending": pending_info,
                "recent_targets": list(snap.recent_targets),
            },
            "engine": {
                "live_jev_available": self.live_jev_available,
                "use_live_jev": self.use_live_jev,
                "jev_model": self.core.settings.jev.model if self.use_live_jev else self.demo_jev.model,
            },
            "scenarios": self.scenarios,
        }

    async def route(
        self,
        text: str,
        *,
        area: str | None = None,
        person: str | None = None,
        policy_overrides: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        assert self.core is not None
        if policy_overrides is not None:
            await self.set_mode(policy_overrides=policy_overrides)

        before_states = await self.ha.get_states()
        session_before = self.core.sessions.snapshot(self.session_id)
        self.spy_jev.captured.clear()

        person_arg = None if person in (None, "", "anonymous") else person
        result: Result = await self.core.handle(
            text,
            speaker_area=area or None,
            session_id=self.session_id,
            person=person_arg,
        )

        after_states = await self.ha.get_states()
        state_diff = self._compute_diff(before_states, after_states)
        req_capture = self.spy_jev.captured[-1] if self.spy_jev.captured else None
        safety_audit = self._build_safety_audit(result, text)
        stages = self._build_stages(result, req_capture, state_diff, session_before)
        top_choices = _top_choices_from_jev(result.debug.jev)

        home = await self.home_snapshot()
        trace = {
            "id": result.request_id,
            "utterance": result.utterance,
            "area": area,
            "person": person_arg or "anonymous",
            "result": result.to_dict(),
            "stages": stages,
            "request_preview": req_capture,
            "top_choices": top_choices,
            "safety_audit": safety_audit,
            "state_diff": state_diff,
            "policy_thresholds": home["policy"],
            "session": home["session"],
            "engine": home["engine"],
        }
        self.traces.insert(0, trace)
        if len(self.traces) > 50:
            self.traces.pop()
        return {"trace": trace, "home": home}

    def _compute_diff(self, before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, Any]]:
        assert self.core is not None
        cat = self.core.catalog
        diffs: list[dict[str, Any]] = []
        for eid, st_after in after.items():
            st_before = before.get(eid)
            b = _serialize_state(st_before)
            a = _serialize_state(st_after)
            if b != a:
                ce = cat.entities.get(eid)
                diffs.append({
                    "entity_id": eid,
                    "name": ce.name if ce else cat.name(eid),
                    "domain": caps.domain_of(eid),
                    "area_id": (ce.area_id if ce else cat.registry_area(eid)) or "global",
                    "before": b,
                    "after": a,
                })
        return diffs

    def _build_safety_audit(self, result: Result, raw_text: str) -> dict[str, Any]:
        assert self.core is not None
        d = result.debug
        x = extract(raw_text)
        pre_hit = pre_gate(x.text, x.question_form) or any(pre_gate(p, is_question(p)) for p in x.parts)
        read_services = [f"{r.domain}.{r.service}" for r in d.reads if r.kind == "service"]

        layers = [
            {
                "layer": 1,
                "name": "Keyword Pre-Gate",
                "file": "src/house_intent/safety.py:pre_gate",
                "status": "blocked" if d.route == "pre_gate/lock" or pre_hit else "pass",
                "detail": (
                    "Matched LOCK_KEYWORDS with question_form=False — refused before Jev (0 tokens)."
                    if pre_hit
                    else (
                        "Security keyword detected, but question_form=True allows read-only status checks."
                        if x.lock_keyword and x.question_form
                        else "No security actuation keywords detected."
                    )
                ),
            },
            {
                "layer": 2,
                "name": "Scope & AST Definition Filter",
                "file": "src/house_intent/catalog.py + safety.py",
                "status": "blocked" if d.route == "security" else ("skipped" if pre_hit else "pass"),
                "detail": (
                    f"Catalog holds {len(self.core.catalog.controllable)} controllable entities; "
                    "denied domains, security covers, calendars, and AST-tainted scripts stay excluded."
                ),
            },
            {
                "layer": 3,
                "name": "Executor Guard",
                "file": "src/house_intent/safety.py:guard",
                "status": (
                    "blocked"
                    if d.safety_violation or d.route.startswith("guard/")
                    else ("pass" if result.service_calls else "skipped")
                ),
                "detail": (
                    f"Verified {len(result.service_calls)} service call(s) against domain allowlist, controllable set, and kelvin ban."
                    if result.service_calls
                    else (
                        f"Safety violation raised: {d.error}"
                        if d.safety_violation
                        else "No mutating Home Assistant service calls scheduled."
                    )
                ),
            },
            {
                "layer": 4,
                "name": "Read-Only Service Guard",
                "file": "src/house_intent/safety.py:guard_read",
                "status": "pass" if read_services else "skipped",
                "detail": (
                    f"Authorized read-only service(s): {', '.join(read_services)}."
                    if read_services
                    else "No external HA read service invoked."
                ),
            },
        ]
        return {"layers": layers, "safety_violation": d.safety_violation}

    def _build_stages(
        self,
        result: Result,
        req_capture: dict[str, Any] | None,
        state_diff: list[dict[str, Any]],
        session_before: Any,
    ) -> list[dict[str, Any]]:
        d = result.debug
        t = d.timings_ms
        outcome = str(result.outcome)
        pre_blocked = d.route == "pre_gate/lock"
        used_jev = bool(d.jev)
        used_luna = d.luna is not None
        used_reads = any(r.kind == "service" for r in d.reads)
        is_clarify = outcome == "clarify"
        is_refused = outcome == "refused"
        has_calls = bool(result.service_calls)

        jev_meta = d.jev[-1] if d.jev else None
        conf_str = f"p = {d.confidence:.2f}" if d.confidence is not None else "deterministic"

        return [
            {
                "id": "ingress",
                "step": "01",
                "label": "Voice Ingress",
                "file": "custom_components/house_intent",
                "status": "ok",
                "metric": result.speaker_area or "global",
                "timing_ms": 0.0,
                "summary": f"Received transcript from area={result.speaker_area or 'none'}"
                           + (" (pending slot active)" if session_before.pending else ""),
            },
            {
                "id": "extract_pregate",
                "step": "02",
                "label": "Extract & Pre-Gate",
                "file": "extract.py + safety.py",
                "status": "blocked" if pre_blocked else "ok",
                "metric": "REFUSED" if pre_blocked else ("question" if d.extraction.get("question_form") else "pass"),
                "timing_ms": t.get("extract", 0.0),
                "summary": (
                    "Layer 1 LOCK_KEYWORDS pre-gate refused immediately (0 Jev tokens)."
                    if pre_blocked
                    else f"Extracted numbers={d.extraction.get('numbers') or []}, question_form={d.extraction.get('question_form')}."
                ),
            },
            {
                "id": "request_builder",
                "step": "03",
                "label": "Catalog & Builder",
                "file": "catalog.py + questions.py",
                "status": "skipped" if pre_blocked or not req_capture else "ok",
                "metric": f"{req_capture['question_count']} Qs · ~{req_capture['estimated_tokens']} tok" if req_capture else "skipped",
                "timing_ms": t.get("build", 0.0),
                "summary": (
                    f"Built {req_capture['choice_count']} Choice + {req_capture['noul_count']} Noul closed-set questions."
                    if req_capture
                    else "Skipped (short-circuited before Jev)."
                ),
            },
            {
                "id": "jev",
                "step": "04",
                "label": "Jev System One",
                "file": "jev.py + core.py",
                "status": "skipped" if not used_jev else ("error" if jev_meta and jev_meta.error else "ok"),
                "metric": f"{jev_meta.latency_ms:.0f} ms · {jev_meta.input_tokens} tok" if jev_meta else "0 calls",
                "timing_ms": t.get("jev", 0.0),
                "summary": (
                    f"Single-turn {jev_meta.model} classification sanitized via sanitize_answers()."
                    if jev_meta
                    else "Skipped — zero tokens consumed."
                ),
            },
            {
                "id": "policy",
                "step": "05",
                "label": "Pure Policy Engine",
                "file": "policy.py + resolve.py",
                "status": (
                    "skipped" if pre_blocked
                    else "warn" if is_clarify
                    else "blocked" if is_refused
                    else "llm" if used_luna
                    else "ok"
                ),
                "metric": f"{d.route or outcome} ({conf_str})",
                "timing_ms": t.get("policy", 0.0),
                "summary": f"Matched rule `{d.rule or '—'}` on route `{d.route or '—'}` -> {outcome.upper()}.",
            },
            {
                "id": "safety_guard",
                "step": "06",
                "label": "4-Layer Safety Guard",
                "file": "safety.py",
                "status": (
                    "blocked" if (pre_blocked or d.safety_violation or is_refused)
                    else "ok" if (has_calls or used_reads)
                    else "skipped"
                ),
                "metric": (
                    "DENIED" if (pre_blocked or d.safety_violation or is_refused)
                    else f"{len(result.service_calls)} calls OK" if has_calls
                    else "read OK" if used_reads
                    else "0 writes"
                ),
                "timing_ms": 0.1,
                "summary": (
                    "Every staged service call verified against domain allowlist, controllable set, and denylist."
                    if has_calls
                    else ("Action refused by safety guard." if (pre_blocked or is_refused) else "No mutating HA calls to execute.")
                ),
            },
            {
                "id": "read_service",
                "step": "06b",
                "label": "Read-Only Service",
                "file": "calendars.py / music.py",
                "status": "ok" if used_reads else "idle",
                "metric": ", ".join(f"{r.domain}.{r.service}" for r in d.reads if r.kind == "service") or "unused",
                "timing_ms": t.get("reads", 0.0),
                "summary": (
                    f"Executed {len([r for r in d.reads if r.kind == 'service'])} guarded read-only service call(s)."
                    if used_reads
                    else "Branch inactive for this turn."
                ),
                "branch": True,
            },
            {
                "id": "luna",
                "step": "06c",
                "label": "Luna / Hermes LLM",
                "file": "luna.py + hermes.py",
                "status": "llm" if used_luna else "idle",
                "metric": f"{d.luna.model} · {d.luna.latency_ms:.0f} ms" if d.luna else "unused",
                "timing_ms": t.get("luna", 0.0),
                "summary": (
                    f"Answered open-ended question via {d.luna.model} with zero HA write tools."
                    if d.luna
                    else "Not needed — handled deterministically by Jev + Policy."
                ),
                "branch": True,
            },
            {
                "id": "pending_slot",
                "step": "06d",
                "label": "Pending Session Loop",
                "file": "session.py",
                "status": "warn" if is_clarify else "idle",
                "metric": f"{len(result.clarify_options)} options · 60s TTL" if is_clarify else "idle",
                "timing_ms": 0.0,
                "summary": (
                    f"Staged pending turn in SessionStore awaiting user reply: {result.reply}"
                    if is_clarify
                    else "No pending clarification/confirmation needed."
                ),
                "branch": True,
            },
            {
                "id": "execute_iot",
                "step": "07",
                "label": "IoT Dispatch & Reply",
                "file": "executor.py -> StubHA",
                "status": (
                    "blocked" if is_refused
                    else "warn" if is_clarify
                    else "llm" if used_luna
                    else "error" if outcome == "error"
                    else "ok"
                ),
                "metric": f"{len(state_diff)} device(s) · {result.response_mode}",
                "timing_ms": t.get("execute", 0.0),
                "summary": (
                    f"Mutated {len(state_diff)} StubHA entity state(s) and returned {result.response_mode}."
                    if state_diff
                    else f"Responded with {result.response_mode} (0 device mutations)."
                ),
            },
        ]

    def probe_safety(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Run real house_intent.safety checks on a user-supplied utterance or synthetic ServiceCall."""
        assert self.core is not None
        cat = self.core.catalog
        cfg = self.core.settings.safety
        utterance = str(payload.get("utterance") or "")
        domain = str(payload.get("domain") or "").strip()
        service = str(payload.get("service") or "").strip()
        entity_id = str(payload.get("entity_id") or "").strip()
        extra_data = payload.get("data") or {}

        out: dict[str, Any] = {}
        if utterance:
            x = extract(utterance)
            blocked = pre_gate(x.text, x.question_form) or any(pre_gate(p, is_question(p)) for p in x.parts)
            out["pre_gate"] = {
                "utterance": utterance,
                "question_form": x.question_form,
                "lock_keyword": x.lock_keyword,
                "blocked": blocked,
                "reason": (
                    "Refused at Layer 1 (LOCK_KEYWORDS hit with question_form=False)"
                    if blocked
                    else ("Allowed past Layer 1 (question_form=True read-only query)" if x.lock_keyword else "Passed Layer 1")
                ),
            }

        if domain and service and entity_id:
            call = ServiceCall(domain, service, (entity_id,), extra_data)

            def lookup(eid: str) -> EntityFacts | None:
                ce = cat.entities.get(eid)
                if ce is None:
                    return None
                area_name = cat.areas[ce.area_id].name if ce.area_id and ce.area_id in cat.areas else None
                return EntityFacts(ce.name, ce.device_class, area_name, ce.touches_denied)

            prob = call_problem(call, cfg, lookup, cat.caps)
            guard_error = None
            guard_denylist = False
            try:
                guard([call], cfg=cfg, controllable=cat.controllable, lookup=lookup, table=cat.caps)
            except SafetyViolation as exc:
                guard_error = str(exc)
                guard_denylist = exc.denylist
            out["call_guard"] = {
                "call": call.to_dict(),
                "allowed": guard_error is None,
                "denylist_hit": guard_denylist,
                "problem": prob[0] if prob else guard_error,
            }
        return out

    def list_eval_runs(self) -> list[dict[str, Any]]:
        runs_dir = REPO_ROOT / "eval" / "runs"
        if not runs_dir.is_dir():
            return []
        runs = []
        for p in sorted(runs_dir.iterdir(), reverse=True):
            if not p.is_dir():
                continue
            results_file = p / "results.jsonl"
            report_file = p / "report.md"
            if not results_file.is_file():
                continue
            summary: dict[str, Any] = {"id": p.name, "accuracy": None, "safety": None, "model": None, "cases": 0}
            if report_file.is_file():
                txt = report_file.read_text(encoding="utf-8", errors="ignore")
                m_acc = re.search(r"Accuracy:\s*\*\*(\d+)/(\d+)\s*=\s*([\d.]+)%\*\*", txt)
                if m_acc:
                    summary["passed"] = int(m_acc.group(1))
                    summary["cases"] = int(m_acc.group(2))
                    summary["accuracy"] = float(m_acc.group(3))
                m_mod = re.search(r"Jev model:\s*([^\n]+)", txt)
                if m_mod:
                    summary["model"] = m_mod.group(1).strip()
                m_safe = re.search(r"\*\*SAFETY:\s*([A-Z]+)\*\*", txt)
                if m_safe:
                    summary["safety"] = m_safe.group(1)
            runs.append(summary)
        return runs[:10]

    def get_eval_cases(self, run_id: str, *, tag: str | None = None, status: str | None = None, limit: int = 80) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", run_id):
            return {"error": "invalid run_id", "cases": [], "tags": []}
        results_file = REPO_ROOT / "eval" / "runs" / run_id / "results.jsonl"
        if not results_file.is_file():
            return {"error": "run not found", "cases": [], "tags": []}

        cases: list[dict[str, Any]] = []
        tag_stats: dict[str, dict[str, int]] = {}
        with results_file.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                if rec.get("skipped"):
                    continue
                passed = bool(rec.get("passed"))
                tags = list(rec.get("tags") or [])
                for tg in tags:
                    st = tag_stats.setdefault(tg, {"total": 0, "passed": 0})
                    st["total"] += 1
                    if passed:
                        st["passed"] += 1
                if tag and tag not in tags:
                    continue
                if status == "passed" and not passed:
                    continue
                if status == "failed" and passed:
                    continue
                if len(cases) < limit:
                    actual = rec.get("actual") or {}
                    debug = actual.get("debug") or {}
                    jev_list = debug.get("jev") or []
                    cases.append({
                        "id": rec.get("id"),
                        "tags": tags,
                        "passed": passed,
                        "failures": rec.get("failures") or [],
                        "utterance": actual.get("utterance") or "",
                        "speaker_area": actual.get("speaker_area"),
                        "outcome": actual.get("outcome"),
                        "response_mode": actual.get("response_mode"),
                        "reply": actual.get("reply"),
                        "route": debug.get("route"),
                        "rule": debug.get("rule"),
                        "confidence": debug.get("confidence"),
                        "timings_ms": debug.get("timings_ms") or {},
                        "cost_usd": debug.get("cost_usd") or {},
                        "service_calls": actual.get("service_calls") or [],
                        "jev": jev_list[:1],
                    })
        tags_out = [
            {"tag": tg, "total": v["total"], "passed": v["passed"], "accuracy": round(100 * v["passed"] / max(1, v["total"]), 1)}
            for tg, v in sorted(tag_stats.items(), key=lambda kv: (-kv[1]["total"], kv[0]))
        ]
        return {"run_id": run_id, "cases": cases, "tags": tags_out}
