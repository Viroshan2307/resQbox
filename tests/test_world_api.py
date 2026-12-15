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


def test_each_room_is_a_separate_simulation():
    with TestClient(create_world_app(seed=1)) as c:
        r = c.post("/api/world/crash?room=alice", json={"vehicle_id": USER, "crash_type": "manual_sos"}).json()
        assert r["state"] == "countdown"
        assert c.get("/api/world?room=alice").json()["world"]["sessions"]
        assert not c.get("/api/world?room=bob").json()["world"]["sessions"]
        assert not c.get("/api/world").json()["world"]["sessions"]          # default room untouched
        assert c.get("/api/world?room=../etc").status_code in (400, 422)
        assert c.get("/healthz").json()["rooms"] == 3


def test_room_limit_evicts_oldest():
    with TestClient(create_world_app(seed=1, max_rooms=2)) as c:
        for r in ("aaa", "bbb", "ccc"):
            c.get(f"/api/world?room={r}")
        assert c.get("/healthz").json()["rooms"] == 2


def test_roads_must_match_the_region():
    with TestClient(create_world_app(seed=1)) as c:
        far = [[20.0, 80.0], [20.05, 80.05]]
        r = c.post("/api/world/roads?room=xyz", json={"routes": {"R1": far, "R2": far}})
        assert r.status_code == 400
