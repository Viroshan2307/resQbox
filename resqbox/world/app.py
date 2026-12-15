"""Interactive simulation server: the world engine + the real ground station in one process.

Run:  python -m resqbox.sim        then open http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import config
from ..geo import distance_km
from .engine import CRASH_TYPES, World
from .results import results_markdown

GS_STATIC = Path(__file__).parents[1] / "ground_station" / "static"
STATIC = Path(__file__).parent / "static"


class CrashBody(BaseModel):
    vehicle_id: int
    crash_type: str


class AnswerBody(BaseModel):
    accept: bool


class SatBody(BaseModel):
    loss: float | None = None
    blocked: bool | None = None
    satellites: int | None = None


class SpeedBody(BaseModel):
    speedup: float


class LoraBody(BaseModel):
    terrain: str | None = None
    max_hops: int | None = None


class ZoneBody(BaseModel):
    size: str


class CountBody(BaseModel):
    n: int


class OffBody(BaseModel):
    off: bool


class RoadsBody(BaseModel):
    routes: dict[str, list[list[float]]]
    source: str = "OpenStreetMap via OSRM"


def create_world_app(profile: str = "demo", seed: int | None = None, tick_s: float = 0.1) -> FastAPI:
    world = World(profile, seed=seed)
    sockets: set[WebSocket] = set()
    static_version = {"v": 0}

    async def runner():
        n = 0
        while True:
            await asyncio.sleep(tick_s)
            world.step()
            n += 1
            if not sockets:
                continue
            msgs = [json.dumps({"type": "world", "data": world.snapshot()})]
            if n % 5 == 0:
                msgs.append(json.dumps({"type": "station", "data": world.gs.snapshot()}))
            if n % 2 == 0:
                for ws in list(sockets):
                    try:
                        if getattr(ws, "_static_v", -1) != static_version["v"]:
                            await ws.send_text(json.dumps({"type": "static", "data": world.static_snapshot()}))
                            ws._static_v = static_version["v"]
                        for m in msgs:
                            await ws.send_text(m)
                    except Exception:
                        sockets.discard(ws)

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(runner())
        yield
        task.cancel()

    app = FastAPI(title="resQbox interactive simulation", lifespan=lifespan)
    app.state.world = world

    @app.get("/")
    def index():
        return FileResponse(STATIC / "sim.html")

    @app.get("/classic")
    def classic():
        return FileResponse(GS_STATIC / "index.html")

    app.mount("/static/world", StaticFiles(directory=STATIC), name="world-static")
    app.mount("/static", StaticFiles(directory=GS_STATIC), name="static")

    def guard(fn, *a):
        try:
            return fn(*a)
        except (ValueError, KeyError) as e:
            raise HTTPException(400, str(e).strip("'"))

    @app.get("/api/world")
    async def get_world():
        return {"static": world.static_snapshot(), "world": world.snapshot()}

    @app.get("/api/state")
    async def station_state():
        return world.gs.snapshot()

    @app.post("/api/world/crash")
    async def crash(b: CrashBody):
        s = guard(world.crash, b.vehicle_id, b.crash_type)
        return {"ok": True, "session_id": s.id, "state": s.state}

    @app.post("/api/world/session/{sid}/cancel")
    async def cancel(sid: int):
        guard(world.cancel, sid)
        return {"ok": True}

    @app.post("/api/world/session/{sid}/send_now")
    async def send_now(sid: int):
        guard(world.send_now, sid)
        return {"ok": True}

    @app.post("/api/world/session/{sid}/lora")
    async def lora_off(sid: int, b: OffBody):
        guard(world.set_lora_off, sid, b.off)
        return {"ok": True, "lora_off": b.off}

    @app.post("/api/world/lora")
    async def lora(b: LoraBody):
        if b.terrain is not None:
            guard(world.set_terrain, b.terrain)
        if b.max_hops is not None:
            world.max_hops = max(1, min(b.max_hops, 6))
        return world.snapshot()["lora"]

    @app.post("/api/world/zones")
    async def zones(b: ZoneBody):
        guard(world.set_zone_size, b.size)
        static_version["v"] += 1
        return {"ok": True, "size": world.zone_size}

    @app.post("/api/world/vehicle_count")
    async def vehicle_count(b: CountBody):
        return {"ok": True, "others": world.set_vehicle_count(b.n)}

    @app.post("/api/world/popup/{vid}/{sid}")
    async def answer(vid: int, sid: int, b: AnswerBody):
        guard(world.answer_popup, vid, sid, b.accept)
        return {"ok": True}

    @app.post("/api/world/sat")
    async def sat(b: SatBody):
        if b.loss is not None:
            world.sat.loss = min(max(b.loss, 0.0), 0.95)
        if b.blocked is not None:
            world.sat.blocked = b.blocked
        if b.satellites is not None:
            world.sat.satellites = max(0, min(b.satellites, 24))
        return world.snapshot()["sat"]

    @app.post("/api/world/speed")
    async def speed(b: SpeedBody):
        world.speedup = min(max(b.speedup, 1.0), 120.0)
        return {"speedup": world.speedup}

    @app.post("/api/world/vehicles")
    async def add_vehicle():
        v = world.add_random_vehicle()
        return {"ok": True, "id": v.id, "name": v.name}

    @app.delete("/api/world/vehicles/{vid}")
    async def remove_vehicle(vid: int):
        guard(world.remove_vehicle, vid)
        return {"ok": True}

    @app.post("/api/world/reset")
    async def reset():
        world.reset()
        return {"ok": True}

    @app.post("/api/world/roads")
    async def roads(b: RoadsBody):
        from .region import ROUTE_WAYPOINTS
        if set(b.routes) != set(ROUTE_WAYPOINTS):
            raise HTTPException(400, f"need routes {sorted(ROUTE_WAYPOINTS)}")
        pts = {}
        for rid, p in b.routes.items():
            if len(p) < 2 or any(len(x) != 2 for x in p):
                raise HTTPException(400, f"route {rid}: need [[lat, lon], ...]")
            km = sum(distance_km(*a, *c) for a, c in zip(p, p[1:]))
            if not 1 <= km <= 300:
                raise HTTPException(400, f"route {rid} is {km:.0f} km, outside 1-300 km")
            pts[rid] = [tuple(x) for x in p]
        try:
            world.set_roads(pts, b.source)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        static_version["v"] += 1
        return {"ok": True, "source": world.road_source}

    @app.post("/api/alerts/{aid}/resolve")
    async def resolve(aid: int):
        if not world.gs.db.alert(aid):
            raise HTTPException(404)
        world.gs.resolve(aid)
        return {"ok": True}

    @app.get("/api/world/results", response_class=PlainTextResponse)
    async def results():
        return results_markdown(world)

    @app.websocket("/ws/world")
    async def ws_world(ws: WebSocket):
        await ws.accept()
        await ws.send_text(json.dumps({"type": "static", "data": world.static_snapshot()}))
        ws._static_v = static_version["v"]
        await ws.send_text(json.dumps({"type": "station", "data": world.gs.snapshot()}))
        sockets.add(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            sockets.discard(ws)

    @app.websocket("/ws")
    async def ws_station(ws: WebSocket):
        """Keeps the classic dashboard (/classic) working against the same station."""
        await ws.accept()
        try:
            while True:
                await ws.send_text(json.dumps({"type": "snapshot", "data": world.gs.snapshot()}))
                await asyncio.sleep(1)
        except Exception:
            pass

    @app.get("/api/sim")
    async def sim_status():
        sat = world.snapshot()["sat"]
        return {"satellite": {"loss": sat["loss"], "blocked": sat["blocked"], "delay_min": sat["delay"][0],
                              "delay_max": sat["delay"][1], "stats": {k: sat["stats"][k] for k in
                                                                       ("up_sent", "up_lost", "down_sent", "down_lost")}},
                "lora": {"sf": world.lora_sf, "range_km": world.lora_range_km, "nodes": len(world.vehicles)}}

    return app


def main(argv=None):
    import uvicorn
    import webbrowser
    import threading
    p = argparse.ArgumentParser(description="resQbox interactive simulation")
    p.add_argument("--profile", choices=list(config.TIMERS), default="demo")
    p.add_argument("--port", type=int, default=config.GS_HTTP_PORT)
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--open", action="store_true", help="open the browser")
    a = p.parse_args(argv)
    url = f"http://{config.HOST}:{a.port}"
    print(f"\n  resQbox interactive simulation (satellite link and 112/108/1033 are SIMULATED)\n"
          f"  Open {url} in your browser. Ctrl+C to stop.\n")
    if a.open:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_world_app(a.profile, a.seed), host=config.HOST, port=a.port, log_level="warning")
