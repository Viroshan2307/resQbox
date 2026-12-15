"""HTTP API with the real FastAPI app (satellite terminal opens a UDP port)."""
import time

from fastapi.testclient import TestClient

from resqbox import config
from resqbox.ground_station.app import create_app
from resqbox.protocol import CrashFlags, FlashAlert, demo_key

DEV = config.DEVICES[0][0]


def test_relay_ingest_and_state():
    with TestClient(create_app("demo", ":memory:")) as c:
        raw = FlashAlert(DEV, 77, int(time.time()), 11.2612, 78.3221, CrashFlags.IMPACT | CrashFlags.ROLLOVER).encode(demo_key(DEV))
        r = c.post("/api/ingest", json={"hex": raw.hex(), "path": "relay", "via": "bus"}).json()
        assert r["ok"] and not r["duplicate"] and len(bytes.fromhex(r["ack_hex"])) == 25
        r2 = c.post("/api/ingest", json={"hex": raw.hex(), "path": "gateway"}).json()
        assert r2["duplicate"]
        s = c.get("/api/state").json()
        assert len(s["alerts"]) == 1 and s["alerts"][0]["first_path"] == "relay:bus"
        assert c.post("/api/ingest", json={"hex": "zz", "path": "relay"}).status_code == 400
        assert c.post("/api/ingest", json={"hex": raw.hex(), "path": "satellite"}).status_code == 400
        with c.websocket_connect("/ws") as ws:
            assert ws.receive_json()["type"] == "snapshot"
        assert c.get("/").status_code == 200
