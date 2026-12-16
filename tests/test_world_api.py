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
    """A box running the real firmware (Wokwi) posts its signed packets: the crash happens to
    YOUR car, at the box's position, and its bytes go out over the simulated radios."""
    import time
    from resqbox.protocol import CrashFlags, FlashAlert, FullReport, VehicleType, demo_key
    from resqbox.world.engine import HW_DEVICES
    dev = next(iter(HW_DEVICES))
    key = demo_key(dev)
    now = int(time.time())
    with TestClient(create_world_app(seed=1)) as c:
        car = next(v for v in c.get("/api/world?room=wokwi").json()["world"]["vehicles"] if v["is_user"])
        alert = FlashAlert(dev, 0x4242, now, car["lat"], car["lon"], CrashFlags.IMPACT | CrashFlags.ROLLOVER).encode(key)
        report = FullReport(dev, 0x4242, now + 1, 3.2, 41.0, 88, VehicleType.CAR, 2, False, 99, 0, 120).encode(key)
        r = c.post("/api/device/uplink?room=wokwi", json={"hex": alert.hex()}).json()
        assert r["ok"] and r["state"] == "sending" and "ack_hex" not in r      # not confirmed yet
        assert c.post("/api/device/uplink?room=wokwi", json={"hex": report.hex()}).json()["ok"]
        w = c.get("/api/world?room=wokwi").json()["world"]
        s = next(x for x in w["sessions"] if x["hardware"])
        assert s["vehicle_id"] == USER and s["vehicle"].startswith("Your car")   # the box is in YOUR car
        assert s["peak_g"] == 3.2 and set(s["flags"]) >= {"impact", "rollover"}
        assert any(v["id"] == USER and v["state"] == "crashed" for v in w["vehicles"])
        assert not any(v["id"] == dev for v in w["vehicles"])
        assert not c.get("/api/world").json()["world"]["sessions"]           # other rooms never see it


def _hw_world(sat_loss=0.0):
    from resqbox.world.engine import World
    T = [1_800_000_000.0]
    w = World(seed=3, clock=lambda: T[0], use_cache=False)
    w.sat.loss = sat_loss
    pushed = []
    w.hw_push = pushed.append
    return w, T, pushed


def _run(w, T, seconds, dt=0.5):
    for _ in range(int(seconds / dt)):
        T[0] += dt
        w.step()


def _box_alert(w, T, lat, lon, msg=7):
    from resqbox.protocol import CrashFlags, FlashAlert, demo_key
    from resqbox.world.engine import HW_DEVICES
    dev = next(iter(HW_DEVICES))
    return FlashAlert(dev, msg, int(T[0]), lat, lon, CrashFlags.IMPACT | CrashFlags.SUDDEN_STOP).encode(demo_key(dev))


def test_firmware_box_with_signal_goes_over_mobile_network():
    from resqbox.protocol import Ack, decode, demo_key
    from resqbox.world.engine import HW_DEVICES
    w, T, pushed = _hw_world()
    car = w.vehicles[USER]
    assert car.in_network
    r = w.hardware_uplink(_box_alert(w, T, car.lat, car.lon))
    assert r["path"] == "mobile network"
    _run(w, T, 5)
    s = next(x for x in w.sessions.values() if x.hardware)
    assert s.state == "confirmed" and s.confirmed_via == "mobile network"
    ack = decode(pushed[-1], demo_key(next(iter(HW_DEVICES))))       # pushed to the real box
    assert isinstance(ack, Ack) and ack.msg_id == 7
    again = w.hardware_uplink(_box_alert(w, T, car.lat, car.lon))    # a resend gets it in the reply
    assert again["ack_hex"] == pushed[-1].hex()


def test_firmware_box_in_dead_zone_uses_satellite_and_lora():
    w, T, pushed = _hw_world()
    r1 = w.net.routes["R1"]
    w.move_vehicle(USER, *r1.point_at(r1.length * 0.72))              # you put your car in the ghat dead zone
    lat, lon, _ = w.hardware_gps()                                    # the box reads its GPS from your car
    assert not w.vehicles[USER].in_network
    r = w.hardware_uplink(_box_alert(w, T, lat, lon))
    assert r["path"] == "satellite + LoRa" and not pushed
    _run(w, T, 1)
    s = next(x for x in w.sessions.values() if x.hardware)
    assert s.state == "sending" and s.t_station is None               # nothing direct to the station
    _run(w, T, 30)
    assert s.state == "confirmed"
    assert s.confirmed_via == "satellite" or s.confirmed_via.startswith("LoRa relay")
    assert pushed and s.tx_log[0][2] == "satellite"


def test_firmware_box_in_dead_zone_with_sky_blocked_and_no_lora_never_gets_out():
    w, T, pushed = _hw_world()
    w.sat.blocked = True
    for vid in [v for v in w.vehicles if v != USER]:                 # nobody around to hear LoRa
        del w.vehicles[vid]
    r1 = w.net.routes["R1"]
    w.move_vehicle(USER, *r1.point_at(r1.length * 0.72))
    lat, lon, _ = w.hardware_gps()
    w.hardware_uplink(_box_alert(w, T, lat, lon))
    s = next(x for x in w.sessions.values() if x.hardware)
    s.lora_off = True
    for _ in range(4):                                               # the ESP32 keeps resending
        _run(w, T, 10)
        w.hardware_uplink(_box_alert(w, T, lat, lon))
    assert s.state == "sending" and not pushed and s.t_station is None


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
    from resqbox.protocol import CrashFlags, FlashAlert, demo_key
    from resqbox.world.engine import HW_DEVICES, World
    from resqbox.world.mqtt_bridge import MqttBridge

    rooms = {}
    def get_world(room):
        return rooms.setdefault(room, World(seed=1))
    sent = []
    loop = asyncio.new_event_loop()
    b = MqttBridge(get_world, loop, host="127.0.0.1", port=1, rooms=rooms)
    b.client.publish = lambda topic, payload: sent.append((topic, payload))
    dev = next(iter(HW_DEVICES))
    b._handle("wokwi", "hello")
    assert sent[-1][0] == "resqbox/v1/wokwi/down" and sent[-1][1].startswith("time ")
    alert = FlashAlert(dev, 5, int(time.time()), 11.27, 78.29, CrashFlags.IMPACT | CrashFlags.SUDDEN_STOP)
    b._handle("wokwi", alert.encode(demo_key(dev)).hex())
    w = rooms["wokwi"]
    assert any(x.hardware for x in w.sessions.values())
    w.hw_push(b"\x03\x01")                    # a confirmation the sim delivers later goes to the box
    assert sent[-1] == ("resqbox/v1/wokwi/down", "ack 0301")
    before = (w.vehicles[USER].lat, w.vehicles[USER].lon)
    b._handle("wokwi", "pos 11.2500 78.2610 37.5")   # older firmware: ignored, the map is the world
    assert (w.vehicles[USER].lat, w.vehicles[USER].lon) == before
    sent.clear()
    b.push_gps()                                       # the box hears where its car is
    assert sent and sent[-1][0] == "resqbox/v1/wokwi/down" and sent[-1][1].startswith("gps ")
    n = len(sent)
    b._handle("junk1", "zz-not-hex")
    b._handle("junk2", alert.encode(b"k" * 32).hex())
    assert len(sent) == n and set(rooms) == {"wokwi"}
    loop.close()


def test_map_decides_where_your_car_is_and_the_box_follows_it():
    """Placing, Hold and Drive on the map are never overridden by the box: the box reads its GPS
    from your car, an impact stops the car where it is, the crash happens there, and once the box
    is re-armed the car can drive on."""
    w, T, pushed = _hw_world()
    car = w.vehicles[USER]
    r1 = w.net.routes["R1"]
    w.move_vehicle(USER, *r1.point_at(r1.length * 0.30))
    w.hold_vehicle(USER, False)                                       # Drive
    s0 = car.pos.s
    lat, lon, kmh = w.hardware_gps()
    assert kmh > 4 and (lat, lon) == (car.lat, car.lon)
    _run(w, T, 20)
    assert car.pos.s != s0 and not car.held                           # it really drives
    assert w.hardware_gps()[:2] == (car.lat, car.lon)                 # and the box GPS goes with it
    w.hold_vehicle(USER, True)
    assert w.hardware_gps()[2] == 0.0                                 # held = standing still
    w.hold_vehicle(USER, False)

    w.move_vehicle(USER, *r1.point_at(r1.length * 0.72))              # into the dead zone
    w.hardware_gps()
    assert w.hardware_hit()                                           # the box felt an impact
    assert car.held and w.hardware_gps()[2] == 0.0                    # the car stops where it is
    where = (car.lat, car.lon)
    w.hardware_uplink(_box_alert(w, T, where[0] + 0.0004, where[1]))  # box GPS rounding: car stays put
    assert car.state == "crashed" and (car.lat, car.lon) == where and not car.in_network
    s = next(x for x in w.sessions.values() if x.hardware)
    assert s.pos.s == car.pos.s
    _run(w, T, 30)
    assert s.state == "confirmed"
    assert w.hardware_armed()                                         # box reset: car back on the road
    assert car.state == "driving" and car.held and car.speed_kmh > 4
    w.hold_vehicle(USER, False)
    s1 = car.pos.s
    _run(w, T, 10)
    assert car.pos.s != s1                                            # Drive works again


def test_box_running_on_its_own_gps_still_places_the_crash():
    """Without the live map feeding it, the box uses its GPS module and the car goes there."""
    w, T, pushed = _hw_world()
    r1 = w.net.routes["R1"]
    lat, lon = r1.point_at(r1.length * 0.72)
    w.hardware_uplink(_box_alert(w, T, lat, lon))
    car = w.vehicles[USER]
    assert car.state == "crashed" and abs(car.lat - lat) < 1e-3 and not car.in_network
