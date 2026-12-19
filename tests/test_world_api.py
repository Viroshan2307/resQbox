from fastapi.testclient import TestClient

from resqbox.world.app import create_world_app
from resqbox.geo import distance_km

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


# ---------------------------------------------------------------- shared air: firmware units
def _air_world():
    """A world wired like the MQTT bridge does it, recording what goes to each unit."""
    w, T, pushed = _hw_world()
    to = {}
    w.air_push = lambda node, text: to.setdefault(node, []).append(text)
    w.hw_air = True
    return w, T, pushed, to


def _rx(to, node):
    """Frames a unit heard on the air: [(hops, bytes)]."""
    out = []
    for m in to.get(node, []):
        if m.startswith("rx "):
            _, h, x = m.split()
            out.append((int(h), bytes.fromhex(x)))
    return out


def test_volunteer_units_hear_the_box_accept_and_relay_over_the_shared_air():
    from resqbox.protocol import Ack, AckStatus, PacketType, decode, demo_key, peek_header
    from resqbox.world.engine import HW_DEVICES
    w, T, pushed, to = _air_world()
    for vid in [v for v in w.vehicles if v != USER]:                 # only firmware units around
        del w.vehicles[vid]
    w.sat.blocked = True                                             # nothing via satellite
    r1 = w.net.routes["R1"]
    w.move_vehicle(USER, *r1.point_at(r1.length * 0.72))             # your car in the dead zone
    w.hardware_gps()
    near, far = 0x5E000001, 0x5E000002
    assert w.add_board(near, 1.0) and w.add_board(far, 4.0)
    car = w.vehicles[USER]
    dn = distance_km(car.lat, car.lon, w.vehicles[near].lat, w.vehicles[near].lon)
    assert 0.5 < dn < 1.6 and w.board_gps(near)[3] in (0, 1)
    w.lora_loss = 0.0
    alert = _box_alert(w, T, car.lat, car.lon, msg=11)
    w.hardware_uplink(alert, via="MQTT", lora=False)                  # the modem path (sky blocked)
    assert w.hardware_air_tx(alert, 0)                                # the box's own LoRa radio
    _run(w, T, 2)
    heard = _rx(to, near)
    assert heard and heard[0] == (0, alert)                           # the near unit heard it directly
    # the near unit presses ACCEPT: a signed Accept goes back on the air
    acc = Ack(near, 11, int(T[0]), AckStatus.VOLUNTEER_ACCEPTED, 0, responder_id=next(iter(HW_DEVICES))).encode(demo_key(near))
    assert w.board_tx(near, acc, 0)
    _run(w, T, 2)
    assert any(f == acc for _, f in _rx(to, None))                    # the real box hears the Accept
    s = next(x for x in w.sessions.values() if x.hardware)
    assert near in s.volunteers and w.vehicles[near].state == "responding"
    forged = Ack(near, 11, int(T[0]), AckStatus.VOLUNTEER_ACCEPTED, 0, responder_id=1).encode(b"x" * 32)
    assert not w.board_tx(near, forged, 0)                            # a unit's Accept must carry its tag


def test_gateway_unit_uploads_and_its_rebroadcast_confirms_the_box():
    from resqbox.protocol import AckStatus, decode, demo_key
    from resqbox.world.engine import HW_DEVICES
    w, T, pushed, to = _air_world()
    for vid in [v for v in w.vehicles if v != USER]:
        del w.vehicles[vid]
    w.sat.blocked = True
    w.lora_loss = 0.0
    r1 = w.net.routes["R1"]
    w.move_vehicle(USER, *r1.point_at(r1.length * 0.72))
    w.hardware_gps()
    gw = 0x5E0000AA
    w.add_board(gw, 1.0)
    v = w.vehicles[gw]
    # put the unit somewhere with signal but still within LoRa range of your car
    best = None
    for rid, r in w.net.routes.items():
        for i in range(200):
            la, lo = r.point_at(r.length * i / 199)
            if w.in_network(la, lo) and distance_km(la, lo, w.vehicles[USER].lat, w.vehicles[USER].lon) < w.lora_range_km * 0.9:
                best = (la, lo); break
        if best: break
    assert best, "no covered road within LoRa range"
    w.move_vehicle(gw, *best)
    assert w.board_gps(gw)[3] == 1                                    # the unit's GPS line says: network yes
    alert = _box_alert(w, T, w.vehicles[USER].lat, w.vehicles[USER].lon, msg=12)
    w.hardware_uplink(alert, via="MQTT", lora=False)
    w.hardware_air_tx(alert, 0)
    _run(w, T, 2)
    assert _rx(to, gw)
    assert w.board_upload(gw, alert)                                  # the unit uploads (gateway)
    _run(w, T, 3)
    acks = [bytes.fromhex(m.split()[1]) for m in to.get(gw, []) if m.startswith("ack ")]
    assert acks, "the station's reply goes back to the unit"
    dev = next(iter(HW_DEVICES))
    assert decode(acks[0], demo_key(dev)).status == AckStatus.DISPATCHED
    s = next(x for x in w.sessions.values() if x.hardware)
    assert s.state == "sending"                                       # not until the unit rebroadcasts it
    w.board_tx(gw, acks[0], 0)                                        # the unit's LoRa rebroadcast
    _run(w, T, 2)
    assert s.state == "confirmed" and s.confirmed_via.startswith("LoRa relay")
    assert any(f == acks[0] for _, f in _rx(to, None))                # the real box heard it over the air
    assert not pushed                                                 # ...not through a shortcut


def test_unit_out_of_range_hears_only_through_a_relay():
    w, T, pushed, to = _air_world()
    for vid in [v for v in w.vehicles if v != USER]:
        del w.vehicles[vid]
    w.sat.blocked = True
    w.lora_loss = 0.0
    r1 = w.net.routes["R1"]
    w.move_vehicle(USER, *r1.point_at(r1.length * 0.72))
    w.hardware_gps()
    near, far = 0x5E000011, 0x5E000012
    w.add_board(near, 1.0)
    w.add_board(far, w.lora_range_km + 3.0)
    car, vf = w.vehicles[USER], w.vehicles[far]
    if distance_km(car.lat, car.lon, vf.lat, vf.lon) <= w.lora_range_km:
        return                                                        # roads too short here for this check
    alert = _box_alert(w, T, car.lat, car.lon, msg=13)
    w.hardware_uplink(alert, via="MQTT", lora=False)
    w.hardware_air_tx(alert, 0)
    _run(w, T, 2)
    assert _rx(to, near) and not _rx(to, far)                         # out of range: nothing
    vn = w.vehicles[near]
    if distance_km(vn.lat, vn.lon, vf.lat, vf.lon) <= w.lora_range_km:
        w.board_tx(near, alert, 1)                                    # the near unit relays (hop 1)
        _run(w, T, 2)
        assert (1, alert) in _rx(to, far)


def test_mqtt_bridge_volunteer_unit_messages():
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
    w = get_world("wokwi")
    b._handle("wokwi", "hello air")
    assert b.box_air == {"wokwi"} and sent[-1][1].startswith("time ")
    node = 0x5E00ABCD
    b._handle_node("wokwi", node, "vhello 2.0")
    assert sent[-1] == (f"resqbox/v1/wokwi/n/{node:08X}/down", sent[-1][1]) and sent[-1][1].startswith("time ")
    assert node in w.vehicles and w.vehicles[node].board
    sent.clear()
    b.push_gps()
    g = [p for t, p in sent if t.endswith(f"{node:08X}/down")]
    assert g and g[0].startswith("gps ") and len(g[0].split()) == 7
    dev = next(iter(HW_DEVICES))
    alert = FlashAlert(dev, 5, int(time.time()), 11.27, 78.29, CrashFlags.IMPACT).encode(demo_key(dev))
    b._handle("wokwi", alert.hex())                                   # modem path: no LoRa from the server
    b._handle("wokwi", f"tx 0 {alert.hex()}")                         # the box's own radio
    assert w.hw_air and any(x.hardware for x in w.sessions.values())
    b._handle("wokwi", f"tx 0 {alert[:-1].hex()}00")                  # altered: ignored
    b._handle_node("wokwi", 0x12345678, "vhello 1")                    # not a unit id: ignored
    assert 0x12345678 not in w.vehicles
    sent.clear()
    b._handle_node("wokwi", 0x5E00FFFF, "live")                       # unknown unit (server restarted)
    assert sent == [("resqbox/v1/wokwi/n/5E00FFFF/down", "who")]
    w.board_gone(node)
    assert node not in w.vehicles
    loop.close()


def test_units_stay_near_your_car_so_a_crash_is_heard_and_shown_on_the_map():
    """VIRO's run: units joined, then the ★ car was moved/driven far away and crashed. The units must
    still hear it by themselves (beep on the board), the map shows it, and only the board's ACCEPT answers."""
    w, T, pushed, to = _air_world()
    for vid in [v for v in w.vehicles if v != USER]:
        del w.vehicles[vid]
    w.lora_loss = 0.0
    near = 0x5E000021
    w.add_board(near, 1.0)
    r1 = w.net.routes["R1"]
    w.move_vehicle(USER, *r1.point_at(r1.length * 0.72))             # car moved after the unit joined
    car, u = w.vehicles[USER], w.vehicles[near]
    assert distance_km(car.lat, car.lon, u.lat, u.lon) < 1.6         # the unit parked near it again
    w.hold_vehicle(USER, False)
    _run(w, T, 30)                                                    # the car drives away ...
    w.hardware_gps()
    assert w.hardware_hit()                                           # ... and crashes
    assert distance_km(car.lat, car.lon, u.lat, u.lon) < 1.6
    alert = _box_alert(w, T, car.lat, car.lon, msg=21)
    w.hardware_uplink(alert, via="MQTT", lora=False)
    w.hardware_air_tx(alert, 0)
    _run(w, T, 2)
    assert (0, alert) in _rx(to, near)                                # heard directly: the board beeps
    snap = w.snapshot()
    pop = [p for p in snap["popups"] if p["vehicle_id"] == near]
    assert pop and pop[0]["board"] and pop[0]["state"] == "pending"   # shown on the map
    _run(w, T, 60)
    assert w.popups[(near, pop[0]["session_id"])].state == "pending"  # waits: no time-out for a real unit
    w.answer_popup(near, pop[0]["session_id"], True)                  # Accept on the map ...
    s = w.sessions[pop[0]["session_id"]]
    assert f"accept {s.device:08X} {s.msg_id}" in to[near]            # ... is sent to the board, which signs it
    assert u.state == "driving"                                       # the car goes once the board's Accept is on the air
    # a unit you dragged stays where you put it
    w.move_vehicle(near, *r1.point_at(r1.length * 0.1))
    spot = (u.lat, u.lon)
    w.board_reset(near)                                               # RESET on the unit
    assert not [k for k in w.popups if k[0] == near] and u.state == "driving" and u.board_follow
    assert distance_km(car.lat, car.lon, u.lat, u.lon) < 1.6 and spot != (u.lat, u.lon)


def test_mqtt_bridge_reset_buttons():
    import asyncio
    from resqbox.world.engine import World
    from resqbox.world.mqtt_bridge import MqttBridge
    rooms = {}
    def get_world(room):
        return rooms.setdefault(room, World(seed=1))
    loop = asyncio.new_event_loop()
    b = MqttBridge(get_world, loop, host="127.0.0.1", port=1, rooms=rooms)
    b.client.publish = lambda topic, payload: None
    w = get_world("wokwi")
    b._handle("wokwi", "hello air")
    node = 0x5E00BEEF
    b._handle_node("wokwi", node, "vhello 1.0")
    w.vehicles[node].state = "responding"
    b._handle_node("wokwi", node, "vreset")                           # RESET on the unit
    assert w.vehicles[node].state == "driving"
    w.crash(next(v for v in w.vehicles if v != node and not w.vehicles[v].is_user), "impact")
    assert w.sessions
    b._handle("wokwi", "reset")                                       # RESET on the box = map Reset
    assert not w.sessions and node in w.vehicles and w.vehicles[node].board
    loop.close()


def test_board_relay_and_map_accept_show_on_both():
    """Board -> board relay is on the map (feed + 'relaying'); a map Accept goes to the board, whose
    signed Accept then drives its car; the bridge passes the map Accept down and keeps quiet units."""
    import asyncio
    from resqbox.protocol import Ack, AckStatus, demo_key
    from resqbox.world.engine import HW_DEVICES, World
    from resqbox.world.mqtt_bridge import MqttBridge
    w, T, pushed, to = _air_world()
    for vid in [v for v in w.vehicles if v != USER]:
        del w.vehicles[vid]
    w.lora_loss = 0.0
    a_id, b_id = 0x5E000031, 0x5E000032
    w.add_board(a_id, 1.0)
    w.add_board(b_id, 2.0)
    car = w.vehicles[USER]
    alert = _box_alert(w, T, car.lat, car.lon, msg=31)
    w.hardware_uplink(alert, via="MQTT", lora=False)
    w.hardware_air_tx(alert, 0)
    _run(w, T, 2)
    assert w.board_tx(a_id, alert, 1)                                 # unit A relays (hop 1)
    _run(w, T, 2)
    assert any("relayed the crash alert" in f[2] and "5E000031" in f[2] for f in w.feed)
    sid = next(x.id for x in w.sessions.values() if x.hardware)
    snap = {p["vehicle_id"]: p for p in w.snapshot()["popups"]}
    assert snap[a_id]["relaying"] and snap[a_id]["board"]
    w.answer_popup(b_id, sid, True)                                   # Accept on the map for unit B
    s = w.sessions[sid]
    assert to[b_id][-1] == f"accept {s.device:08X} {s.msg_id}"
    acc = Ack(b_id, s.msg_id, int(T[0]), AckStatus.VOLUNTEER_ACCEPTED, 0, responder_id=s.device).encode(demo_key(b_id))
    w.board_tx(b_id, acc, 0)                                          # the board signs and sends it
    assert w.vehicles[b_id].state == "responding"
    w.answer_popup(a_id, sid, False)
    assert to[a_id][-1] == f"decline {s.device:08X} {s.msg_id}"
    # bridge: a unit silent for 2 minutes (background tab) stays on the map, shown as quiet
    rooms = {}
    loop = asyncio.new_event_loop()
    br = MqttBridge(lambda r: rooms.setdefault(r, World(seed=1)), loop, host="127.0.0.1", port=1, rooms=rooms)
    br.client.publish = lambda topic, payload: None
    wb = br.get_world("wokwi")
    br._handle_node("wokwi", 0x5E000033, "vhello 1.0")
    br.nodes[("wokwi", 0x5E000033)][0] -= 120
    wb.board_seen[0x5E000033] -= 120
    br.push_gps()
    v = next(x for x in wb.snapshot()["vehicles"] if x["id"] == 0x5E000033)
    assert v["asleep"]
    br._safe(br._handle, "wokwi", None)                               # a bad message: logged, not fatal
    assert br.errors
    loop.close()


def test_unit_names_restarted_tabs_and_map_accept_states():
    import asyncio
    from resqbox.protocol import Ack, AckStatus, demo_key
    from resqbox.world.engine import World
    from resqbox.world.mqtt_bridge import MqttBridge
    rooms = {}
    loop = asyncio.new_event_loop()
    sent = []
    T = [1_800_000_000.0]
    br = MqttBridge(lambda r: rooms.setdefault(r, World(seed=3, clock=lambda: T[0], use_cache=False)), loop,
                    host="127.0.0.1", port=1, rooms=rooms)
    br.client.publish = lambda topic, payload: sent.append((topic, payload))
    w = br.get_world("wokwi")
    br._handle_node("wokwi", 0x5E000041, "vhello 1.0 Volunteer 1")
    br._handle_node("wokwi", 0x5E000042, "vhello 3.0 Volunteer 2")
    assert w.vehicles[0x5E000041].name == "Volunteer 1 (5E000041)"
    br._handle_node("wokwi", 0x5E000043, "vhello 1.0 Volunteer 1")     # tab 1 restarted: new id, same name
    assert 0x5E000041 not in w.vehicles and 0x5E000043 in w.vehicles and 0x5E000042 in w.vehicles
    # unnamed: an old unit with the same distance that went quiet is the same tab
    br._handle_node("wokwi", 0x5E000051, "vhello 6.0")
    br.nodes[("wokwi", 0x5E000051)][0] -= 60
    br._handle_node("wokwi", 0x5E000052, "vhello 6.0")
    assert 0x5E000051 not in w.vehicles and 0x5E000052 in w.vehicles
    br._handle_node("wokwi", 0x5E000053, "vhello 6.0")                  # a second live tab: both stay
    assert 0x5E000052 in w.vehicles and 0x5E000053 in w.vehicles
    # map Accept: "asking" until the board's signed Accept is on the air, then responding
    car = next(v for v in w.vehicles.values() if v.is_user)
    w.lora_loss = 0.0
    alert = _box_alert(w, T, car.lat, car.lon, msg=41)
    w.hardware_uplink(alert, via="MQTT", lora=False)
    w.hardware_air_tx(alert, 0)
    _run(w, T, 2)
    s = next(x for x in w.sessions.values() if x.hardware)
    node = 0x5E000043
    if (node, s.id) not in w.popups:
        raise AssertionError("unit not in range")
    w.answer_popup(node, s.id, True)
    assert w.popups[(node, s.id)].state == "asking"
    assert any(p == f"accept {s.device:08X} {s.msg_id}" for t, p in sent)
    acc = Ack(node, s.msg_id, int(w.t), AckStatus.VOLUNTEER_ACCEPTED, 0, responder_id=s.device).encode(demo_key(node))
    w.board_tx(node, acc, 0)
    assert w.popups[(node, s.id)].state == "accepted" and w.vehicles[node].state == "responding"
    pop = next(p for p in w.snapshot()["popups"] if p["vehicle_id"] == node)
    assert pop["vehicle"] == "Volunteer 1 (5E000043)" and pop["vehicle_state"] == "responding"
    loop.close()


def test_parked_unit_drives_when_released():
    w, T, pushed, to = _air_world()
    node = 0x5E000061
    v = w.add_board(node, 1.0)
    assert v.held and v.speed_kmh == 0
    w.hold_vehicle(node, False)                                       # "Drive on"
    lat, lon = v.lat, v.lon
    _run(w, T, 10)
    assert v.speed_kmh > 0 and distance_km(lat, lon, v.lat, v.lon) > 0.01


def test_map_reset_makes_the_wokwi_units_forget_their_crashes():
    # Otherwise a unit keeps the old alert and uploads it as a new crash once it has network.
    w, T, pushed, to = _air_world()
    w.add_board(0x5E000111, 1.0, "Volunteer 1")
    w.reset()
    assert to.get(0x5E000111, [])[-1] == "forget"
    src = (__import__("pathlib").Path(__file__).resolve().parents[1] / "firmware" / "wokwi-volunteer")
    assert '"forget"' in (src / "radio_mqtt.h").read_text()
    assert "reset_unit(false)" in (src / "sketch.ino").read_text()


def test_slow_wokwi_box_crash_stays_where_the_car_is_and_is_heard():
    """A slow Wokwi run asks for map GPS rarely, so its alert carries an old position. The car must
    not jump there (the crash would land far from every car, LoRa heard by 0 vehicles)."""
    w, T, pushed, to = _air_world()
    unit = 0x5E000222
    w.add_board(unit, 0.8, "volunteer 1")
    car = w.vehicles[USER]
    w.hardware_gps(); _run(w, T, 1)
    assert w.hardware_hit()                       # impact: the car stops, units park around it
    here = (car.lat, car.lon)
    _run(w, T, 120)                               # a slow Wokwi countdown: no map GPS read meanwhile
    assert not w.hardware_linked()
    alert = _box_alert(w, T, here[0] + 0.05, here[1] + 0.05)     # stale GPS, ~7 km away
    w.hardware_uplink(alert, via="MQTT", lora=False)
    assert (car.lat, car.lon) == here
    w.hardware_air_tx(alert, 0)
    _run(w, T, 2)
    assert any(f == alert for _, f in _rx(to, unit))
    s = next(iter(w.sessions.values()))
    assert any("heard directly by" in t and "by 0 " not in t for _, t in s.log)


def test_units_get_their_new_position_before_they_hear_the_crash():
    w, T, pushed, to = _air_world()
    unit = 0x5E000333
    w.add_board(unit, 0.8, "volunteer 1")
    _run(w, T, 30)                    # your car drives on, away from where the unit was parked
    to.clear()
    assert w.hardware_hit()
    assert to[unit] and to[unit][0].startswith("gps ")
    lat, lon = map(float, to[unit][0].split()[1:3])
    v = w.vehicles[unit]
    assert abs(lat - v.lat) < 1e-5 and abs(lon - v.lon) < 1e-5
