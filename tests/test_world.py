"""Interactive world engine: deterministic runs with a fake clock (no real waiting)."""
import pytest

from resqbox.geo import distance_km
from resqbox.satsim import SatChannel
from resqbox.world.engine import World
from resqbox.world.roads import Pos, Route, RoadNetwork, convex_hull, point_in_polygon, zone_along

USER = 0xB0C5A001
T0 = 1_797_300_000.0


class Clock:
    t = T0

    def __call__(self):
        return self.t


def make_world(seed=1):
    c = Clock()
    w = World(seed=seed, clock=c, use_cache=False)
    w.lora_loss = 0.0
    return w


def run(w, seconds, dt=0.1, on_step=None):
    t = w.t
    for i in range(1, int(seconds / dt) + 1):
        w.step(t + i * dt)
        if on_step:
            on_step(w)


def park(w, vid, route, frac):
    v = w.vehicles[vid]
    v.pos = Pos(route, w.net.routes[route].length * frac)
    w._update_vehicle_geo()
    return v


# ---------------------------------------------------------------- roads
def test_route_geometry():
    r = Route("X", "x", [(11.0, 78.0), (11.0, 78.1), (11.1, 78.1)])
    assert r.length == pytest.approx(distance_km(11, 78, 11, 78.1) + distance_km(11, 78.1, 11.1, 78.1), rel=1e-6)
    assert r.point_at(0) == (11.0, 78.0) and r.point_at(r.length) == (11.1, 78.1)
    s, off = r.nearest_s(11.0, 78.05)
    assert off < 0.05 and abs(s - r.length / 2 * 0 - distance_km(11, 78, 11, 78.05)) < 0.1


def test_path_across_junction():
    a = Route("A", "a", [(11.0, 78.0), (11.0, 78.1)])
    b = Route("B", "b", [(11.0, 78.1), (11.1, 78.1)])
    net = RoadNetwork([a, b])
    km, segs = net.path(Pos("A", 1.0), Pos("B", 2.0))
    assert km == pytest.approx(a.length - 1.0 + 2.0, rel=1e-6)
    assert [s[0] for s in segs] == ["A", "B"]


def test_zone_polygon_contains_its_road():
    r = Route("A", "a", [(11.0, 78.0), (11.0, 78.2)])
    z = zone_along(r, "z", 0.4, 0.6)
    assert z.contains(*r.point_at(r.length * 0.5))
    assert not z.contains(*r.point_at(0.0))
    assert point_in_polygon(0.5, 0.5, convex_hull([(0, 0), (1, 0), (1, 1), (0, 1), (0.5, 0.5)]))


# ---------------------------------------------------------------- satellite passes
def test_satellite_pass_model_waits_for_next_pass():
    ch = SatChannel(satellites=2, pass_window_s=40, orbit_gap_s=240)   # pass every 120 s
    assert ch.wait_for_pass(1200.0) == 0.0          # phase 0: in view
    assert ch.wait_for_pass(1250.0) == pytest.approx(70.0)
    assert SatChannel(satellites=0).wait_for_pass(1250.0) == 0.0
    d = SatChannel(satellites=2, delay_min=3, delay_max=3).transmit(30, now=1250.0)
    assert d == pytest.approx(73.0)


# ---------------------------------------------------------------- crashes
def test_regions_have_dead_zones_and_user_starts_with_signal():
    w = make_world()
    assert len(w.zones) == 2 and w.vehicles[USER].in_network
    assert not w.in_network(*w.net.routes["R1"].point_at(w.net.routes["R1"].length * 0.7))


def test_crash_with_signal_goes_over_mobile_network():
    w = make_world()
    s = w.crash(USER, "impact")
    assert s.state == "countdown" and w.vehicles[USER].state == "crashed"
    run(w, 25)
    assert s.state == "confirmed" and s.confirmed_via == "mobile network"
    assert s.t_station - s.t_crash == pytest.approx(16.0, abs=0.3)   # 15 s window + 1 s
    assert len(w.ambulances) == 1


def test_cancel_and_send_now():
    w = make_world()
    s = w.crash(USER, "impact")
    w.cancel(s.id)
    run(w, 20)
    assert s.state == "cancelled" and s.t_station is None and w.vehicles[USER].state == "driving"
    s2 = w.crash(USER, "impact")
    w.send_now(s2.id)
    run(w, 3)
    assert s2.state == "confirmed" and s2.t_station - s2.t_crash < 2.5
    with pytest.raises(ValueError):
        w.cancel(s2.id)


def test_pothole_is_not_a_crash():
    w = make_world()
    s = w.crash(USER, "pothole")
    assert s.state == "not_detected" and w.vehicles[USER].state != "crashed"


def test_dead_zone_blocked_sky_confirmed_through_volunteer_relay():
    w = make_world(seed=4)
    park(w, USER, "R1", 0.72)
    w.sat.blocked = True
    w.speedup = 30
    s = w.crash(USER, "rollover")
    w.send_now(s.id)
    accepted = []

    def accept_first(w):
        if not accepted:
            for p in w.popups.values():
                if p.state == "pending":
                    w.answer_popup(p.vehicle_id, p.session_id, True)
                    accepted.append(p.vehicle_id)
                    break

    run(w, 240, on_step=accept_first)
    assert accepted, "a nearby vehicle should have been asked"
    assert s.state == "confirmed" and s.confirmed_via.startswith("LoRa relay")
    names = {v.name for v in w.vehicles.values()}
    assert s.uploaded_by in names and s.uploaded_by in s.confirmed_via
    assert any(f"uploaded by {s.uploaded_by}" in text for _, _, text in w.feed)
    assert any(s.uploaded_by in text for _, text in s.log)
    assert w.sat_stats["up_sent"] > 0 and w.sat_stats["up_lost"] == w.sat_stats["up_sent"]
    others = [p for p in w.popups.values() if p.vehicle_id not in accepted]
    assert all(p.state in ("standby", "pending", "no_answer") for p in others)
    a = w.gs.db.alert(s.alert_id)
    assert a["volunteer_id"] == accepted[0]      # the Accept was carried out of the dead zone


def test_only_vehicles_within_lora_range_are_asked():
    w = make_world()
    park(w, USER, "R1", 0.72)
    s = w.crash(USER, "impact")
    w.send_now(s.id)
    run(w, 1)
    crash = (s.lat, s.lon)
    for v in w.vehicles.values():
        asked = (v.id, s.id) in w.popups
        if v.id != USER:
            assert asked == (distance_km(*crash, v.lat, v.lon) <= w.lora_range_km + 0.3), v.name


def test_satellite_path_with_passes_eventually_confirms():
    w = make_world(seed=7)
    for vid in list(w.vehicles):          # nobody around: satellite only
        if vid != USER:
            w.remove_vehicle(vid)
    park(w, USER, "R1", 0.72)
    w.sat.loss, w.sat.satellites = 0.0, 1
    s = w.crash(USER, "impact")
    w.send_now(s.id)
    run(w, 600, dt=0.5)
    assert s.state == "confirmed" and s.confirmed_via == "satellite"
    assert w.sat_stats["waited_for_pass"] >= 0


def test_two_crashes_at_once_and_ambulance_reaches_hospital():
    w = make_world()
    w.speedup = 120
    s1 = w.crash(USER, "impact")
    s2 = w.crash(0x56000103, "manual_sos")
    w.send_now(s1.id)
    w.send_now(s2.id)
    run(w, 400, dt=0.5)
    assert s1.state == s2.state == "confirmed"
    assert len(w.gs.db.all("SELECT * FROM alerts")) == 2
    assert all(a.state == "at_hospital" for a in w.ambulances.values())
    assert len({a.base for a in w.ambulances.values()}) == 2   # second crash gets the other base


def test_minutes_saved_and_results_export():
    w = make_world()
    park(w, USER, "R1", 0.72)
    s = w.crash(USER, "impact")
    w.send_now(s.id)
    run(w, 120, dt=0.5)
    o = w.outcome(s)
    assert s.baseline["to_signal_km"] > 0 and o["minutes_saved"] > 10
    assert o["golden_hour"]["with_resqbox_min"] < o["golden_hour"]["without_min"]
    md = __import__("resqbox.world.results", fromlist=["x"]).results_markdown(w)
    assert "simulated" in md and "Your car" in md


def test_add_remove_reset():
    w = make_world()
    n = len(w.vehicles)
    v = w.add_random_vehicle()
    assert len(w.vehicles) == n + 1
    w.remove_vehicle(v.id)
    with pytest.raises(ValueError):
        w.remove_vehicle(USER)
    w.crash(USER, "impact")
    w.reset()
    assert not w.sessions and w.vehicles[USER].state == "driving"


def test_snapshot_is_json():
    import json
    w = make_world()
    w.crash(USER, "rollover")
    run(w, 20)
    json.dumps(w.snapshot())
    json.dumps(w.static_snapshot())


# ---------------------------------------------------------------- v0.4
def _place(w, vid, lat_lon_pred):
    """Put a vehicle at the first route position satisfying a predicate on (lat, lon)."""
    for rid, r in w.net.routes.items():
        n = int(r.length / 0.05)
        for i in range(n):
            p = r.point_at(r.length * i / n)
            if lat_lon_pred(*p):
                w.vehicles[vid].pos = Pos(rid, r.length * i / n)
                w._update_vehicle_geo()
                return True
    return False


def _chain_world(max_hops):
    w = make_world()
    keep = [0x56000101, 0x56000102]
    for vid in list(w.vehicles):
        if vid != USER and vid not in keep:
            w.remove_vehicle(vid)
    for v in w.vehicles.values():
        v.speed_kmh = 0.0          # hold positions still for the test
    park(w, USER, "R1", 0.72)
    w.vehicles[USER].speed_kmh = 0.0
    c = (w.vehicles[USER].lat, w.vehicles[USER].lon)
    R = w.lora_range_km
    assert _place(w, keep[0], lambda la, lo: 3.5 < distance_km(*c, la, lo) < R - 0.3)
    a = (w.vehicles[keep[0]].lat, w.vehicles[keep[0]].lon)
    assert _place(w, keep[1], lambda la, lo: distance_km(*c, la, lo) > R + 0.5 and distance_km(*a, la, lo) < R - 0.3)
    w.max_hops = max_hops
    s = w.crash(USER, "manual_sos")       # parked, so use the SOS button
    w.send_now(s.id)
    run(w, 4)
    return w, s, keep


def test_multi_hop_relay_reaches_beyond_one_radio_range():
    w, s, (near, far) = _chain_world(max_hops=3)
    assert w.popups[(near, s.id)].hops == 0
    assert w.popups[(far, s.id)].hops == 1
    assert any(h == 1 for (_, _, _, h) in w.links)


def test_direct_only_does_not_reach_far_vehicle():
    w, s, (near, far) = _chain_world(max_hops=1)
    assert (near, s.id) in w.popups and (far, s.id) not in w.popups


def test_terrain_sets_lora_range():
    w = make_world()
    w.set_terrain("hilly")
    assert w.lora_range_km == 2.0
    w.set_terrain("open")
    assert w.lora_range_km == 10.0
    with pytest.raises(ValueError):
        w.set_terrain("space")


def test_vehicle_count_minimum_two():
    w = make_world()
    assert w.set_vehicle_count(0) == 2
    assert len([v for v in w.vehicles.values() if not v.is_user]) == 2
    assert w.set_vehicle_count(9) == 9


def test_zone_size_changes_coverage():
    from resqbox.world.roads import point_in_polygon
    w = make_world()
    r = w.net.routes["R1"]
    pts = [r.point_at(r.length * i / 200) for i in range(201)]
    covered = lambda: sum(not w.in_network(*p) for p in pts)
    w.set_zone_size("small")
    small = covered()
    w.set_zone_size("very_large")
    big = covered()
    assert 0 < small < big
    with pytest.raises(ValueError):
        w.set_zone_size("huge")


def test_lora_off_and_sky_blocked_nothing_gets_out():
    w = make_world()
    park(w, USER, "R1", 0.72)
    w.sat.blocked = True
    s = w.crash(USER, "impact")
    w.set_lora_off(s.id, True)
    w.send_now(s.id)
    run(w, 60)
    assert s.state == "sending" and s.retries >= 10
    assert s.t_station is None and w.gs.db.all("SELECT * FROM alerts") == []
    assert not any(p.session_id == s.id for p in w.popups.values())


def test_box_eta_matches_station_eta():
    w = make_world()
    s = w.crash(USER, "impact")
    w.send_now(s.id)
    w.speedup = 30
    run(w, 20)
    snap = w.snapshot()
    sess = next(x for x in snap["sessions"] if x["id"] == s.id)
    amb = next(a for a in snap["ambulances"] if a["session_id"] == s.id)
    assert sess["eta_live"] == amb["eta_min"] and sess["eta_live"] < s.eta_min


def test_vehicle_carrying_the_confirmation_answers_the_box_resend():
    """The gateway that got the station's confirmation is far away: a vehicle near the crash that
    carries it passes it back when it hears the box resend, so the box stops resending."""
    w = make_world(seed=4)
    park(w, USER, "R1", 0.72)
    w.sat.blocked = True
    s = w.crash(USER, "impact")
    w.send_now(s.id)
    run(w, 1)
    near = [v for v in w.vehicles.values() if v.id != USER and not v.board
            and distance_km(s.lat, s.lon, v.lat, v.lon) <= w.lora_range_km * 0.8]
    assert near, "need a vehicle in LoRa reach for this test"
    for v in w.vehicles.values():          # nobody uploads: only the carried confirmation can stop it
        v.in_network = False
    for v in near:
        v.speed_kmh, v.held = 0, True
    alert, _ = w._packets(s)
    res = w.gs.ingest(alert, "relay:far gateway")
    ack = bytes.fromhex(res["ack_hex"])
    near[0].acks[(s.device, s.msg_id)] = [ack, -1e9]
    assert s.state == "sending"
    run(w, w.timers.retry_s + 3)
    assert s.state == "confirmed"
    assert any("still resending" in text for _, _, text in w.feed)
