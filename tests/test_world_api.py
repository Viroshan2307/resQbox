from fastapi.testclient import TestClient

from resqbox.world.app import create_world_app

USER = 0xB0C5A001


def test_world_api_flow():
    with TestClient(create_world_app(seed=1)) as c:
        assert c.get("/").status_code == 200 and c.get("/classic").status_code == 200
        st = c.get("/api/world").json()
        assert st["static"]["zones"] and st["world"]["vehicles"]
        r = c.post("/api/world/crash", json={"vehicle_id": USER, "crash_type": "impact"}).json()
        assert r["state"] == "countdown"
        assert c.post("/api/world/crash", json={"vehicle_id": USER, "crash_type": "impact"}).status_code == 400
        assert c.post(f"/api/world/session/{r['session_id']}/cancel").status_code == 200
        assert c.post(f"/api/world/session/{r['session_id']}/cancel").status_code == 400
        sat = c.post("/api/world/sat", json={"loss": 0.3, "satellites": 2, "blocked": True}).json()
        assert sat["loss"] == 0.3 and sat["satellites"] == 2 and sat["blocked"]
        assert c.post("/api/world/roads", json={"routes": {"R1": [[1, 2]]}}).status_code == 400
        assert c.post("/api/world/vehicles").json()["ok"]
        assert "resQbox simulation results" in c.get("/api/world/results").text
        with c.websocket_connect("/ws/world") as ws:
            assert ws.receive_json()["type"] == "static"
        assert c.post("/api/world/reset").json()["ok"]
