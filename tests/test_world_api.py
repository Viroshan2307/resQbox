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


def test_move_hold_and_packet_viewer():
    with TestClient(create_world_app(seed=1)) as c:
        w = c.get("/api/world").json()["world"]
        user = next(v for v in w["vehicles"] if v["is_user"])
        zone = c.get("/api/world").json()["static"]["zones"][0]
        # move the car into the middle of a no-network zone
        pts = zone["polygon"] if isinstance(zone, dict) else zone
        lat = sum(p[0] for p in pts) / len(pts)
        lon = sum(p[1] for p in pts) / len(pts)
        r = c.post(f"/api/world/vehicle/{user['id']}/move", json={"lat": lat, "lon": lon})
        assert r.status_code == 200
        assert c.post(f"/api/world/vehicle/{user['id']}/hold", json={"held": True}).json()["held"] is True
        w = c.get("/api/world").json()["world"]
        me = next(v for v in w["vehicles"] if v["is_user"])
        assert me["held"] and abs(me["lat"] - r.json()["lat"]) < 1e-9
        sid = c.post("/api/world/crash", json={"vehicle_id": user["id"], "crash_type": "impact"}).json()["session_id"]
        c.post(f"/api/world/session/{sid}/send_now")
        p = c.get(f"/api/world/session/{sid}/packets").json()
        assert p["alert"]["size"] == 30 and p["report"]["size"] == 33
        assert p["alert"]["fields"][-1]["name"] == "tag" and sum(f["size"] for f in p["alert"]["fields"]) == 30
        assert p["transmissions"] and p["transmissions"][0]["retry"] == 0
        # a crashed car can't be moved
        assert c.post(f"/api/world/vehicle/{user['id']}/move", json={"lat": lat, "lon": lon}).status_code == 400


def test_firmware_box_uplink_over_wifi():
    """A box running the real firmware (Wokwi) posts its signed packets; the crash shows on the
    map, nearby simulated vehicles hear it on LoRa, and the reply carries the signed confirmation."""
    import time
    from resqbox.protocol import (Ack, AckStatus, CrashFlags, FlashAlert, FullReport, VehicleType,
                                  decode, demo_key)
    from resqbox.world.engine import HW_DEVICES
    dev = next(iter(HW_DEVICES))
    key = demo_key(dev)
    now = int(time.time())
    lat, lon = 11.2700, 78.2900       # on the ghat road, inside the no-network zone
    alert = FlashAlert(dev, 0x4242, now, lat, lon, CrashFlags.IMPACT | CrashFlags.ROLLOVER).encode(key)
    report = FullReport(dev, 0x4242, now + 1, 3.2, 41.0, 88, VehicleType.CAR, 2, False, 99, 0, 120).encode(key)
    with TestClient(create_world_app(seed=1)) as c:
        r = c.post("/api/device/uplink?room=wokwi", json={"hex": alert.hex()}).json()
        assert r["ok"] and not r["duplicate"]
        ack = decode(bytes.fromhex(r["ack_hex"]), key)          # signed with the box's own key
        assert isinstance(ack, Ack) and ack.status == AckStatus.DISPATCHED and ack.msg_id == 0x4242
        assert c.post("/api/device/uplink?room=wokwi", json={"hex": report.hex()}).json()["ok"]
        w = c.get("/api/world?room=wokwi").json()["world"]
        s = next(x for x in w["sessions"] if x["hardware"])
        assert s["state"] == "confirmed" and s["confirmed_via"].startswith("Wi-Fi")
        assert s["peak_g"] == 3.2 and set(s["flags"]) >= {"impact", "rollover"}
        assert s["vehicle_id"] == USER and s["vehicle"].startswith("Your car")   # the box is in YOUR car
        assert any(v["id"] == USER and v["state"] == "crashed" for v in w["vehicles"])
        assert not any(v["id"] == dev for v in w["vehicles"])
        st = c.get("/api/state?room=wokwi").json()
        assert "Your car" in str(st)
        assert w["ambulances"], "an ambulance should be dispatched"
        # a resend (same message id) is merged, still answered with the confirmation
        again = FlashAlert(dev, 0x4242, now, lat, lon, CrashFlags.IMPACT | CrashFlags.ROLLOVER, 1, 1).encode(key)
        r2 = c.post("/api/device/uplink?room=wokwi", json={"hex": again.hex()}).json()
        assert r2["duplicate"] and r2["ack_hex"]
        assert len(c.get("/api/state?room=wokwi").json()["alerts"]) == 1
        # the box is re-armed and crashes again: still your car, a second session
        second = FlashAlert(dev, 0x4243, now + 60, lat + 0.01, lon, CrashFlags.MANUAL_SOS).encode(key)
        assert c.post("/api/device/uplink?room=wokwi", json={"hex": second.hex()}).json()["ok"]
        hw = [x for x in c.get("/api/world?room=wokwi").json()["world"]["sessions"] if x["hardware"]]
        assert len(hw) == 2 and {x["vehicle_id"] for x in hw} == {USER}
        # the other rooms never see it
        assert not c.get("/api/world").json()["world"]["sessions"]


def test_firmware_uplink_rejects_forgeries():
    import time
    from resqbox.protocol import CrashFlags, FlashAlert, demo_key
    from resqbox.world.engine import HW_DEVICES
    dev = next(iter(HW_DEVICES))
    now = int(time.time())
    with TestClient(create_world_app(seed=1)) as c:
        wrong_key = FlashAlert(dev, 7, now, 11.27, 78.29, CrashFlags.IMPACT).encode(b"x" * 32)
        r = c.post("/api/device/uplink?room=test1", json={"hex": wrong_key.hex()}).json()
        assert not r["ok"] and "integrity" in r["reason"]
        good = FlashAlert(dev, 8, now, 11.27, 78.29, CrashFlags.IMPACT).encode(demo_key(dev))
        moved = good[:11] + (113500000).to_bytes(4, "big") + good[15:]
        assert not c.post("/api/device/uplink?room=test1", json={"hex": moved.hex()}).json()["ok"]
        sim_car = FlashAlert(USER, 9, now, 11.27, 78.29, CrashFlags.IMPACT).encode(demo_key(USER))
        assert not c.post("/api/device/uplink?room=test1", json={"hex": sim_car.hex()}).json()["ok"]
        assert c.post("/api/device/uplink?room=test1", json={"hex": "zz"}).status_code == 400
        assert not c.get("/api/world?room=test1").json()["world"]["sessions"]
        assert int(c.get("/api/device/time").text) > 1_700_000_000


def test_mqtt_bridge_handles_box_packets():
    """The MQTT path (used from Wokwi) answers hello with the time, confirms a signed alert,
    and ignores junk or forged packets without creating rooms."""
    import asyncio
    import time
    from resqbox.protocol import Ack, CrashFlags, FlashAlert, decode, demo_key
    from resqbox.world.engine import HW_DEVICES, World
    from resqbox.world.mqtt_bridge import MqttBridge

    rooms = {}
    def get_world(room):
        return rooms.setdefault(room, World(seed=1))
    sent = []
    loop = asyncio.new_event_loop()
    b = MqttBridge(get_world, loop, host="127.0.0.1", port=1)
    b.client.publish = lambda topic, payload: sent.append((topic, payload))
    dev = next(iter(HW_DEVICES))
    b._handle("wokwi", "hello")
    assert sent[-1][0] == "resqbox/v1/wokwi/down" and sent[-1][1].startswith("time ")
    alert = FlashAlert(dev, 5, int(time.time()), 11.27, 78.29, CrashFlags.IMPACT | CrashFlags.SUDDEN_STOP)
    b._handle("wokwi", alert.encode(demo_key(dev)).hex())
    kind, hx = sent[-1][1].split(" ")
    assert kind == "ack" and isinstance(decode(bytes.fromhex(hx), demo_key(dev)), Ack)
    n = len(sent)
    b._handle("junk1", "zz-not-hex")
    b._handle("junk2", alert.encode(b"k" * 32).hex())
    assert len(sent) == n and set(rooms) == {"wokwi"}
    loop.close()
