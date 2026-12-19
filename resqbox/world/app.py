"""Interactive simulation server: the world engine + the real ground station in one process.

Run:  python -m resqbox.sim        then open http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import os
import re
import time

from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import config
from ..geo import distance_km
from . import mqtt_bridge
from .engine import CRASH_TYPES, World
from .results import results_markdown

GS_STATIC = Path(__file__).parents[1] / "ground_station" / "static"
STATIC = Path(__file__).parent / "static"
DEFAULT_ROOM = "main"
ROOM_RE = re.compile(r"[A-Za-z0-9-]{3,24}")
ROOM_IDLE_S = 30 * 60
MAX_ROOMS = int(os.environ.get("RESQBOX_MAX_ROOMS", 25))


class CrashBody(BaseModel):
    vehicle_id: int
    crash_type: str


class MoveBody(BaseModel):
    lat: float
    lon: float


class HoldBody(BaseModel):
    held: bool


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


class UplinkBody(BaseModel):
    hex: str


class RoadsBody(BaseModel):
    routes: dict[str, list[list[float]]]
    source: str = "OpenStreetMap via OSRM"


def create_world_app(profile: str = "demo", seed: int | None = None, tick_s: float = 0.1,
                     max_rooms: int = MAX_ROOMS) -> FastAPI:
    """Each visitor gets their own simulation ("room", from ?room=... in the URL), so people
    watching the hosted site do not crash or reset each other's cars. Rooms idle for
    ROOM_IDLE_S are dropped; at most max_rooms run at once (oldest idle one is evicted)."""
    rooms: dict[str, World] = {}

    def get_world(room: str = Query(DEFAULT_ROOM)) -> World:
        if not ROOM_RE.fullmatch(room):
            raise HTTPException(400, "room must be 3-24 letters, digits or dashes")
        w = rooms.get(room)
        if w is None:
            if len(rooms) >= max_rooms:
                oldest = min(rooms, key=lambda k: rooms[k]._last_seen)
                del rooms[oldest]
            w = rooms[room] = World(profile, seed=seed)
            w._sockets, w._static_v = set(), 0
        w._last_seen = time.time()
        return w

    async def runner():
        n = 0
        while True:
            await asyncio.sleep(tick_s)
            n += 1
            now = time.time()
            for key, world in list(rooms.items()):
                if not world._sockets and now - world._last_seen > ROOM_IDLE_S:
                    del rooms[key]
                    continue
                world.step()
                if world._sockets:
                    world._last_seen = now
                if not world._sockets or n % 2:
                    continue
                msgs = [json.dumps({"type": "world", "data": world.snapshot()})]
                if n % 10 == 0:
                    msgs.append(json.dumps({"type": "station", "data": world.gs.snapshot()}))
                for ws in list(world._sockets):
                    try:
                        if getattr(ws, "_static_v", -1) != world._static_v:
                            await ws.send_text(json.dumps({"type": "static", "data": world.static_snapshot()}))
                            ws._static_v = world._static_v
                        for m in msgs:
                            await ws.send_text(m)
                    except Exception:
                        world._sockets.discard(ws)

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(runner())
        bridge = None
        if mqtt_bridge.enabled():
            try:
                bridge = mqtt_bridge.MqttBridge(get_world, asyncio.get_running_loop(), rooms=rooms)
                bridge.start()
            except Exception as e:      # the simulation works without it
                print(f"MQTT bridge not started: {e}")
                bridge = None
        app.state.mqtt = bridge
        yield
        task.cancel()
        if bridge:
            bridge.stop()

    app = FastAPI(title="resQbox interactive simulation", lifespan=lifespan)
    app.state.rooms = rooms
    app.state.get_world = get_world
    WD = Depends(get_world)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "sim.html")

    @app.get("/healthz")
    def healthz():
        b = getattr(app.state, "mqtt", None)
        return {"ok": True, "rooms": len(rooms),
                "mqtt": None if b is None else {"broker": b.host, "connected": b.client.is_connected(),
                                                 "packets": b.received, "boxes_on": sorted(b.boxes),
                                                 "units_on": len(b.nodes), "last_box_packet": b.last_box,
                                                 "errors": b.errors}}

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
    async def world_state(world: World = WD):
        return {"static": world.static_snapshot(), "world": world.snapshot()}

    @app.get("/api/state")
    async def station_state(world: World = WD):
        return world.gs.snapshot()

    @app.post("/api/world/crash")
    async def crash(b: CrashBody, world: World = WD):
        s = guard(world.crash, b.vehicle_id, b.crash_type)
        return {"ok": True, "session_id": s.id, "state": s.state}

    @app.post("/api/world/session/{sid}/cancel")
    async def cancel(sid: int, world: World = WD):
        guard(world.cancel, sid)
        return {"ok": True}

    @app.post("/api/world/session/{sid}/send_now")
    async def send_now(sid: int, world: World = WD):
        guard(world.send_now, sid)
        return {"ok": True}

    @app.post("/api/world/session/{sid}/lora")
    async def lora_off(sid: int, b: OffBody, world: World = WD):
        guard(world.set_lora_off, sid, b.off)
        return {"ok": True, "lora_off": b.off}

    @app.post("/api/world/vehicle/{vid}/move")
    async def move_vehicle(vid: int, b: MoveBody, world: World = WD):
        return guard(world.move_vehicle, vid, b.lat, b.lon)

    @app.post("/api/world/vehicle/{vid}/hold")
    async def hold_vehicle(vid: int, b: HoldBody, world: World = WD):
        guard(world.hold_vehicle, vid, b.held)
        return {"ok": True, "held": b.held}

    @app.get("/api/world/session/{sid}/packets")
    async def session_packets(sid: int, world: World = WD):
        return guard(world.packets, sid)

    @app.post("/api/world/lora")
    async def lora(b: LoraBody, world: World = WD):
        if b.terrain is not None:
            guard(world.set_terrain, b.terrain)
        if b.max_hops is not None:
            world.max_hops = max(1, min(b.max_hops, 6))
        return world.snapshot()["lora"]

    @app.post("/api/world/zones")
    async def zones(b: ZoneBody, world: World = WD):
        guard(world.set_zone_size, b.size)
        world._static_v += 1
        return {"ok": True, "size": world.zone_size}

    @app.post("/api/world/vehicle_count")
    async def vehicle_count(b: CountBody, world: World = WD):
        return {"ok": True, "others": world.set_vehicle_count(b.n)}

    @app.post("/api/world/popup/{vid}/{sid}")
    async def answer(vid: int, sid: int, b: AnswerBody, world: World = WD):
        guard(world.answer_popup, vid, sid, b.accept)
        return {"ok": True}

    @app.post("/api/world/sat")
    async def sat(b: SatBody, world: World = WD):
        if b.loss is not None:
            world.sat.loss = min(max(b.loss, 0.0), 0.95)
        if b.blocked is not None:
            world.sat.blocked = b.blocked
        if b.satellites is not None:
            world.sat.satellites = max(0, min(b.satellites, 24))
        return world.snapshot()["sat"]

    @app.post("/api/world/speed")
    async def speed(b: SpeedBody, world: World = WD):
        world.speedup = min(max(b.speedup, 1.0), 120.0)
        return {"speedup": world.speedup}

    @app.post("/api/world/vehicles")
    async def add_vehicle(world: World = WD):
        v = world.add_random_vehicle()
        return {"ok": True, "id": v.id, "name": v.name}

    @app.delete("/api/world/vehicles/{vid}")
    async def remove_vehicle(vid: int, world: World = WD):
        guard(world.remove_vehicle, vid)
        return {"ok": True}

    @app.post("/api/world/reset")
    async def reset(world: World = WD):
        world.reset()
        return {"ok": True}

    @app.post("/api/world/roads")
    async def roads(b: RoadsBody, world: World = WD):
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
            wps = ROUTE_WAYPOINTS[rid][1]
            if distance_km(*p[-1], *wps[-1]) > 3.0 or (rid == "R1" and distance_km(*p[0], *wps[0]) > 3.0):
                raise HTTPException(400, f"route {rid} does not start/end near its waypoints")
            pts[rid] = [tuple(x) for x in p]
        try:
            world.set_roads(pts, b.source)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        world._static_v += 1
        return {"ok": True, "source": world.road_source}

    @app.post("/api/device/uplink")
    async def device_uplink(b: UplinkBody, world: World = WD):
        """Uplink for black boxes running the real firmware (firmware/wokwi) over Wi-Fi.
        Body: {"hex": "<one signed packet>"}. The station verifies the HMAC tag like on every
        other path; for an alert the reply carries "ack_hex", the station-signed confirmation
        the box checks before it stops resending. Open the same ?room= in a browser to watch."""
        h = b.hex.replace(" ", "")
        if len(h) > 256:
            raise HTTPException(413, "packet too long")
        try:
            raw = bytes.fromhex(h)
        except ValueError:
            raise HTTPException(400, "hex is not valid hex")
        return world.hardware_uplink(raw)

    @app.get("/api/device/time")
    async def device_time():
        """UTC time for boxes that have no GPS date yet (the Wokwi GPS stand-in has none)."""
        return PlainTextResponse(str(int(time.time())))

    @app.post("/api/alerts/{aid}/resolve")
    async def resolve(aid: int, world: World = WD):
        if not world.gs.db.alert(aid):
            raise HTTPException(404)
        world.gs.resolve(aid)
        return {"ok": True}

    @app.get("/api/world/results", response_class=PlainTextResponse)
    async def results(world: World = WD):
        return results_markdown(world)

    @app.websocket("/ws/world")
    async def ws_world(ws: WebSocket, room: str = DEFAULT_ROOM):
        if not ROOM_RE.fullmatch(room):
            await ws.close(code=1008)
            return
        world = get_world(room)
        sockets = world._sockets
        await ws.accept()
        await ws.send_text(json.dumps({"type": "static", "data": world.static_snapshot()}))
        ws._static_v = world._static_v
        await ws.send_text(json.dumps({"type": "station", "data": world.gs.snapshot()}))
        sockets.add(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            sockets.discard(ws)

    @app.websocket("/ws")
    async def ws_station(ws: WebSocket, room: str = DEFAULT_ROOM):
        """Keeps the classic dashboard (/classic?room=...) working against the same station."""
        world = get_world(room) if ROOM_RE.fullmatch(room) else get_world(DEFAULT_ROOM)
        await ws.accept()
        try:
            while True:
                await ws.send_text(json.dumps({"type": "snapshot", "data": world.gs.snapshot()}))
                await asyncio.sleep(1)
        except Exception:
            pass

    @app.get("/api/sim")
    async def sim_status(world: World = WD):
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
    p.add_argument("--host", default=os.environ.get("HOST", config.HOST),
                   help="0.0.0.0 to accept connections from other machines (hosting)")
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", config.GS_HTTP_PORT)))
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("--open", action="store_true", help="open the browser")
    a = p.parse_args(argv)
    url = f"http://{'127.0.0.1' if a.host == '0.0.0.0' else a.host}:{a.port}"
    print(f"\n  resQbox interactive simulation (satellite link and 112/108/1033 are SIMULATED)\n"
          f"  Open {url} in your browser. Ctrl+C to stop.\n")
    if a.open:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_world_app(a.profile, a.seed), host=a.host, port=a.port, log_level="warning",
                proxy_headers=True, forwarded_allow_ips="*")
