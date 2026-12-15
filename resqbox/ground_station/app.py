"""FastAPI app: REST + WebSocket + dashboard, plus the satellite terminal (UDP).

Run:  python -m resqbox.ground_station --profile demo
Then open http://127.0.0.1:8000
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .. import config
from ..netsim import open_udp, udp_request
from .core import GroundStation, log
from .store import Store

STATIC = Path(__file__).parent / "static"


class RawPacket(BaseModel):
    hex: str
    path: str = "relay"     # relay | gateway | satellite
    via: str | None = None  # e.g. volunteer node id that carried it


class Heartbeat(BaseModel):
    lat: float
    lon: float


class AcceptBody(BaseModel):
    volunteer_id: int


class SimControl(BaseModel):
    loss: float | None = None
    blocked: bool | None = None
    delay_min: float | None = None
    delay_max: float | None = None


def create_app(profile: str = "demo", db_path: str = ":memory:") -> FastAPI:
    sockets: set[WebSocket] = set()
    state: dict = {}

    async def broadcast():
        if not sockets:
            return
        msg = json.dumps({"type": "snapshot", "data": state["gs"].snapshot()})
        for ws in list(sockets):
            try:
                await ws.send_text(msg)
            except Exception:
                sockets.discard(ws)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        sat_down_addr = (config.HOST, config.SAT_DOWNLINK_PORT)
        holder = {}
        gs = GroundStation(Store(db_path), config.TIMERS[profile],
                           send_downlink=lambda raw: holder["ep"].send(raw, sat_down_addr))
        state["gs"] = gs
        gs.loop = asyncio.get_running_loop()
        holder["ep"] = await open_udp(lambda data, addr: gs.ingest(data, "satellite"),
                                      (config.HOST, config.GS_SAT_PORT))
        gs.listeners.add(broadcast)

        async def ticker():
            while True:
                await asyncio.sleep(1)
                gs.tick()

        task = asyncio.create_task(ticker())
        log.info(f"ground station up: dashboard http://{config.HOST}:{config.GS_HTTP_PORT}  "
                 f"satellite terminal udp:{config.GS_SAT_PORT}  profile={profile}")
        yield
        task.cancel()
        holder["ep"].transport.close()

    app = FastAPI(title="resQbox ground station", lifespan=lifespan)
    app.state.s = state

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/api/state")
    def get_state():
        return state["gs"].snapshot()

    @app.post("/api/ingest")
    async def ingest(p: RawPacket):
        """Store-and-forward upload (volunteer node that reached network) or LoRa gateway."""
        if p.path not in ("relay", "gateway"):
            raise HTTPException(400, "path must be relay or gateway (satellite arrives over UDP)")
        try:
            raw = bytes.fromhex(p.hex)
        except ValueError:
            raise HTTPException(400, "hex is not valid hex")
        path = p.path if not p.via else f"{p.path}:{p.via}"
        return state["gs"].ingest(raw, path)

    @app.post("/api/volunteers/{vid}/heartbeat")
    async def heartbeat(vid: int, hb: Heartbeat):
        gs = state["gs"]
        if not gs.db.one("SELECT id FROM volunteers WHERE id=?", vid):
            raise HTTPException(404, "unknown volunteer")
        import time as _t
        gs.db.x("UPDATE volunteers SET lat=?, lon=?, last_seen=? WHERE id=?", hb.lat, hb.lon, _t.time(), vid)
        gs.changed()
        return {"ok": True}

    @app.post("/api/alerts/{aid}/accept")
    async def accept(aid: int, body: AcceptBody):
        gs = state["gs"]
        if not gs.db.alert(aid):
            raise HTTPException(404)
        return gs.volunteer_accepted(aid, body.volunteer_id, "volunteer app (dashboard button)")

    @app.post("/api/alerts/{aid}/resolve")
    async def resolve(aid: int):
        if not state["gs"].db.alert(aid):
            raise HTTPException(404)
        state["gs"].resolve(aid)
        return {"ok": True}

    # mock control-room endpoints, so a hand-off can also be posted from outside
    @app.post("/mock/control-room/{service}")
    async def mock_control_room(service: str, payload: dict):
        if service not in ("112", "108", "1033"):
            raise HTTPException(404)
        state["gs"].mock_handoff(payload.get("alert_id"), service, payload)
        return {"ok": True, "mock": True}

    @app.get("/api/sim")
    async def sim_status():
        sat = await udp_request((config.HOST, config.SAT_CONTROL_PORT), {})
        lora = await udp_request((config.HOST, config.LORA_CONTROL_PORT), {})
        return {"satellite": sat, "lora": lora}

    @app.post("/api/sim/satellite")
    async def sim_sat(c: SimControl):
        r = await udp_request((config.HOST, config.SAT_CONTROL_PORT), c.model_dump(exclude_none=True))
        if r is None:
            raise HTTPException(503, "satellite simulator is not running")
        return r

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        await ws.accept()
        sockets.add(ws)
        await ws.send_text(json.dumps({"type": "snapshot", "data": state["gs"].snapshot()}))
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            sockets.discard(ws)

    return app


def main(argv=None):
    import uvicorn
    p = argparse.ArgumentParser(description="resQbox ground station")
    p.add_argument("--profile", choices=list(config.TIMERS), default="demo")
    p.add_argument("--db", default=os.environ.get("RESQBOX_DB", "resqbox.db"),
                   help="SQLite file (use :memory: for a clean run)")
    p.add_argument("--port", type=int, default=config.GS_HTTP_PORT)
    a = p.parse_args(argv)
    config.GS_HTTP_PORT = a.port
    uvicorn.run(create_app(a.profile, a.db), host=config.HOST, port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
