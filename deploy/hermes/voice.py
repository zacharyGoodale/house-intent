"""Install the House Intent voice adapter inside the pinned Hermes container.

Run from /opt/hermes. Default to checking only. See docs/hermes-voice.md.
"""
import argparse
import hashlib
import os
from pathlib import Path
import textwrap

ROUTES = "gateway/platforms/api_server_openai_routes.py"
SERVER = "gateway/platforms/api_server.py"
CODEX = "agent/codex_runtime.py"
DIGESTS = {
    ROUTES: "04a316c2c2030695b53f958c255b85b68a3f4b7c71020eb4a5d6f8ba8e4bcf3c",
    SERVER: "2134d96326faaff71d7e6b8dfe8fe49ad875c117829c68cfd71861d26eac6382",
    CODEX: "366952ebcb0df2923c490e253c835bb9974885e69f555b6c2abcbcb2c6fe7584",
}

# Keep audio out of the normalized messages, history, hooks and request dumps.
DECODE = '''
house_audio = None
if isinstance(raw_input, dict) and "house_voice_v1" in raw_input:
    from house_voice import decode_voice
    try:
        raw_input, house_audio = decode_voice(body)
    except ValueError:
        return _error_response("Invalid House Intent voice request", 400)
    body["input"] = raw_input
'''
BIND = '''
if house_audio:
    if (agent.model != "gpt-6.3-astra" or agent.provider != "openai-codex"
            or agent.api_mode != "codex_responses" or not agent._is_codex_backend()):
        raise ValueError("Unexpected voice runtime")
    agent.house_audio = house_audio
'''
ATTACH = '''
if getattr(agent, "house_audio", None):
    from house_voice import attach_voice
    attach_voice(agent, stream_kwargs)
    logger.info("house_voice model=%s effort=%s tools=%d",
                stream_kwargs["model"], stream_kwargs["reasoning"]["effort"],
                len(stream_kwargs.get("tools", [])))
'''


def decode_voice(body):
    import base64
    import io
    import wave

    item = body["input"]
    text, encoded = item["house_voice_v1"], item.get("pcm16")
    if (body.get("model") != "gpt-6.3-astra" or body.get("provider") != "openai-codex"
            or not isinstance(text, str) or not text.strip() or len(text) > 4000
            or not isinstance(encoded, str) or not 0 < len(encoded) <= 2560000):
        raise ValueError("Invalid voice request")
    pcm = base64.b64decode(encoded, validate=True)
    if not pcm or len(pcm) % 2:
        raise ValueError("Invalid PCM")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(pcm)
    return text, "data:audio/wav;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def attach_voice(agent, payload):
    if (payload.get("model") != "gpt-6.3-astra" or agent.provider != "openai-codex"
            or not agent._is_codex_backend() or (payload.get("reasoning") or {}).get("effort") != "low"):
        raise ValueError("Unexpected voice provider or effort")
    items = list(payload["input"])
    for i in reversed(range(len(items))):
        if items[i].get("role") != "user":
            continue
        content = items[i]["content"]
        if isinstance(content, str):
            content = [{"type": "input_text", "text": content}]
        items[i] = {**items[i], "content": [*content, {"type": "input_audio", "audio_url": agent.house_audio}]}
        payload["input"] = items
        return
    raise ValueError("No current user message")


def insert(source, anchor, addition, indent):
    if source.count(anchor) != 1:
        raise ValueError(f"Expected exactly one insertion point at {anchor!r}")
    return source.replace(anchor, textwrap.indent(addition.strip(), " " * indent) + "\n" + anchor)


def patch(path, source):
    if path == ROUTES:
        source = insert(source, '        if raw_input is None:', DECODE, 8)
        return insert(source, '            ephemeral_system_prompt=instructions, session_id=session_id,',
                      'house_audio=house_audio,', 12)
    if path == SERVER:
        source = insert(source, '        approval_session_key: Optional[str] = None) -> tuple:',
                        'house_audio: Optional[str] = None,', 8)
        return insert(source, '                    if agent_ref is not None:\n                        agent_ref[0] = agent',
                      BIND, 20)
    return insert(source, '        stream_kwargs["stream"] = True', ATTACH, 8)


def write(path, content):
    tmp = path.with_suffix(".house-tmp")
    with tmp.open("x") as f:
        f.write(content)
    if path.exists():
        stat = path.stat()
        os.chmod(tmp, stat.st_mode & 0o777)
        os.chown(tmp, stat.st_uid, stat.st_gid)
    tmp.replace(path)


def main():
    import yaml
    from tools.tool_search import load_config_readonly

    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["check", "install", "restore"], default="check", nargs="?")
    args = parser.parse_args()
    config = Path(os.environ["HERMES_HOME"]) / "config.yaml"
    changes = {}
    for name, digest in DIGESTS.items():
        path = Path(name)
        old = path.with_suffix(".house-original")
        original = old if old.exists() else path
        if hashlib.sha256(original.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Unsupported Hermes source: {name}")
        target = patch(name, original.read_text())
        compile(target, name, "exec")
        if path.read_text() not in (target, original.read_text()):
            raise RuntimeError(f"Local edits in {name}")
        changes[path] = original.read_text() if args.action == "restore" else target

    marker = "\n# House Intent compact catalog v1\n"
    current = config.read_text()
    baseline = current.split(marker, 1)[0]
    if "tools" in yaml.safe_load(baseline):
        raise RuntimeError("Merge existing tools settings manually")
    deferred = load_config_readonly().effective_defer_tools | set(
        "browser_exec browser_vault_enter_code browser_vault_fill browser_vault_list "
        "browser_vault_save_login browser_vault_unlock execute_code delegate_task patch "
        "read_file search_files write_file terminal skill_manage vision_analyze".split())
    block = yaml.safe_dump({"tools": {"tool_search": {
        "enabled": "on", "listing": "auto", "listing_max_tokens": 600, "defer": sorted(deferred)}}})
    if marker in current and current != baseline + marker + block:
        raise RuntimeError("Unexpected config edits after managed section")
    changes[config] = baseline if args.action == "restore" else baseline + marker + block
    if args.action != "check":
        for path, target in changes.items():
            backup = path.with_suffix(".house-original")
            if not backup.exists():
                write(backup, path.read_text())
                os.chmod(backup, 0o600)
            if target != path.read_text():
                write(path, target)
    print("House Intent adapter:", args.action, "OK")


if __name__ == "__main__":
    main()
