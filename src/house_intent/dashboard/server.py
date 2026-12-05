"""HTTP server for the House Intent interactive visual dashboard."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from aiohttp import web

from house_intent.dashboard.tracer import DashboardEngine

STATIC_DIR = Path(__file__).resolve().parent / "static"
ENGINE_KEY: web.AppKey[DashboardEngine] = web.AppKey("engine", DashboardEngine)


async def create_dashboard_app(*, prefer_live_jev: bool = False) -> web.Application:
    engine = DashboardEngine(prefer_live_jev=prefer_live_jev)
    await engine.init()

    app = web.Application(client_max_size=128 * 1024)
    app[ENGINE_KEY] = engine

    async def on_cleanup(app: web.Application) -> None:
        await engine.aclose()

    app.on_cleanup.append(on_cleanup)

    async def index(request: web.Request) -> web.FileResponse:
        return web.FileResponse(STATIC_DIR / "index.html")

    async def bootstrap(request: web.Request) -> web.Response:
        home = await engine.home_snapshot()
        return web.json_response({
            "home": home,
            "traces": engine.traces[:20],
            "eval_runs": engine.list_eval_runs(),
        })

    async def route_cmd(request: web.Request) -> web.Response:
        try:
            body: dict[str, Any] = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="Invalid JSON") from None
        text = str(body.get("text") or "").strip()
        if not text:
            raise web.HTTPBadRequest(text="text is required")
        area = body.get("area")
        person = body.get("person")
        policy_overrides = body.get("policy")
        if "use_live_jev" in body:
            await engine.set_mode(use_live_jev=bool(body["use_live_jev"]))
        payload = await engine.route(
            text,
            area=area,
            person=person,
            policy_overrides=policy_overrides if isinstance(policy_overrides, dict) else None,
        )
        return web.json_response(payload)

    async def update_config(request: web.Request) -> web.Response:
        try:
            body: dict[str, Any] = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="Invalid JSON") from None
        await engine.set_mode(
            use_live_jev=body.get("use_live_jev"),
            policy_overrides=body.get("policy") if isinstance(body.get("policy"), dict) else None,
        )
        return web.json_response({"home": await engine.home_snapshot()})

    async def reset_home(request: web.Request) -> web.Response:
        home = await engine.reset()
        return web.json_response({"home": home, "traces": []})

    async def safety_probe(request: web.Request) -> web.Response:
        try:
            body: dict[str, Any] = await request.json()
        except ValueError:
            raise web.HTTPBadRequest(text="Invalid JSON") from None
        return web.json_response(engine.probe_safety(body))

    async def eval_runs(request: web.Request) -> web.Response:
        return web.json_response({"runs": engine.list_eval_runs()})

    async def eval_cases(request: web.Request) -> web.Response:
        run_id = request.match_info["run_id"]
        tag = request.query.get("tag") or None
        status = request.query.get("status") or None
        limit = min(200, max(1, int(request.query.get("limit", "80"))))
        return web.json_response(engine.get_eval_cases(run_id, tag=tag, status=status, limit=limit))

    app.router.add_get("/", index)
    app.router.add_get("/api/bootstrap", bootstrap)
    app.router.add_post("/api/route", route_cmd)
    app.router.add_post("/api/config", update_config)
    app.router.add_post("/api/reset", reset_home)
    app.router.add_post("/api/safety-probe", safety_probe)
    app.router.add_get("/api/eval-runs", eval_runs)
    app.router.add_get("/api/eval-runs/{run_id}/cases", eval_cases)
    app.router.add_static("/static", STATIC_DIR, show_index=False)
    return app


def run_dashboard(host: str = "127.0.0.1", port: int = 8765, *, prefer_live_jev: bool = False) -> None:
    print(f"House Intent Dashboard -> http://{host}:{port}")
    web.run_app(create_dashboard_app(prefer_live_jev=prefer_live_jev), host=host, port=port, access_log=None)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the House Intent interactive routing dashboard.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--live-jev", action="store_true", help="Use real Jev API when TYPESAFE_API_KEY is set")
    args = parser.parse_args()
    run_dashboard(args.host, args.port, prefer_live_jev=args.live_jev)


if __name__ == "__main__":
    main()
