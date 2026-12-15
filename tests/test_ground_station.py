import json

import pytest

from resqbox import config
from resqbox.ground_station.core import GroundStation
from resqbox.ground_station.store import Store
from resqbox.protocol import (Ack, AckStatus, CrashFlags, FlashAlert, FullReport, VehicleType, decode, demo_key)

DEV = config.DEVICES[0][0]
KEY = demo_key(DEV)
BUS = config.VOLUNTEERS[0][0]
T0 = 1_797_300_000.0


class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t


@pytest.fixture
def gs():
    clock = Clock()
    down = []
    g = GroundStation(Store(), config.TIMERS["demo"], send_downlink=down.append, clock=clock)
    g.clock_obj, g.down = clock, down
    return g


def alert(msg=1, retry=0, lat=11.2612, lon=78.3221, ts=int(T0)):
    return FlashAlert(DEV, msg, ts, lat, lon, CrashFlags.IMPACT | CrashFlags.SUDDEN_STOP, retry, retry).encode(KEY)


def test_new_alert_dispatches_and_confirms(gs):
    r = gs.ingest(alert(), "satellite")
    assert r["ok"] and not r["duplicate"]
    a = gs.db.alert(r["alert_id"])
    assert a["eta_min"] > 0 and a["dispatched_at"]
    services = [h["service"] for h in gs.db.all("SELECT service FROM handoffs")]
    assert services == ["112", "108", "1033"]
    ack = decode(gs.down[0], KEY)
    assert ack.status == AckStatus.DISPATCHED and ack.msg_id == 1 and ack.eta_min == a["eta_min"]
    assert json.loads(a["notified"]) == [BUS]      # nearest volunteer notified first


def test_duplicates_across_paths_are_one_alert(gs):
    gs.ingest(alert(retry=0), "satellite")
    gs.ingest(alert(retry=1), "relay:bus")
    gs.ingest(alert(retry=2), "gateway")
    gs.ingest(alert(retry=3), "satellite")
    assert len(gs.db.all("SELECT * FROM alerts")) == 1
    assert len(gs.db.all("SELECT * FROM receptions")) == 4
    assert len(gs.db.all("SELECT * FROM handoffs")) == 3        # dispatched once
    assert len(gs.down) == 2   # initial confirmation + re-confirm for the later satellite copy


def test_different_crash_same_device_is_new_alert(gs):
    gs.ingest(alert(msg=1), "satellite")
    gs.ingest(alert(msg=2), "satellite")
    assert len(gs.db.all("SELECT * FROM alerts")) == 2


def test_forged_alert_rejected(gs):
    raw = bytearray(alert())
    raw[15] ^= 0xFF     # move the latitude
    r = gs.ingest(bytes(raw), "satellite")
    assert not r["ok"] and "integrity" in r["reason"]
    assert gs.db.all("SELECT * FROM alerts") == []
    assert len(gs.db.all("SELECT * FROM rejected")) == 1
    assert gs.down == []


def test_unknown_device_rejected(gs):
    raw = FlashAlert(0x0BADBEEF, 1, int(T0), 11, 78, CrashFlags.IMPACT).encode(demo_key(0x0BADBEEF))
    assert "unknown device" in gs.ingest(raw, "satellite")["reason"]


def test_future_and_stale_timestamps_rejected(gs):
    assert "future" in gs.ingest(alert(ts=int(T0) + 3600), "satellite")["reason"]
    assert "stale" in gs.ingest(alert(ts=int(T0) - 2 * 86400), "relay")["reason"]


def test_report_before_alert_is_held_then_attached(gs):
    rep = FullReport(DEV, 1, int(T0), 9.2, 60, 3, VehicleType.CAR, 2, False, 99, 0, 900).encode(KEY)
    assert gs.ingest(rep, "satellite")["held"]
    aid = gs.ingest(alert(), "satellite")["alert_id"]
    a = gs.db.alert(aid)
    assert json.loads(a["report"])["peak_g"] == 9.2
    assert a["severity"] == "high"


def test_report_after_alert_updates_severity_and_108(gs):
    aid = gs.ingest(alert(), "satellite")["alert_id"]
    assert gs.db.alert(aid)["severity"] == "medium"
    rep = FullReport(DEV, 1, int(T0), 14, 80, 170, VehicleType.TRUCK, 1, True, 90, 0, 900).encode(KEY)
    gs.ingest(rep, "satellite")
    assert gs.db.alert(aid)["severity"] == "high"
    assert [h["service"] for h in gs.db.all("SELECT service FROM handoffs")][-1] == "108"


def test_volunteer_accept_via_relay(gs):
    aid = gs.ingest(alert(), "satellite")["alert_id"]
    acc = Ack(BUS, 1, int(T0) + 5, AckStatus.VOLUNTEER_ACCEPTED, 0, responder_id=DEV).encode(demo_key(BUS))
    gs.ingest(acc, "relay:bus")
    assert gs.db.alert(aid)["volunteer_id"] == BUS


def test_volunteer_accept_with_wrong_key_rejected(gs):
    aid = gs.ingest(alert(), "satellite")["alert_id"]
    acc = Ack(BUS, 1, int(T0), AckStatus.VOLUNTEER_ACCEPTED, 0, responder_id=DEV).encode(demo_key(0x99))
    assert not gs.ingest(acc, "relay")["ok"]
    assert gs.db.alert(aid)["volunteer_id"] is None


def test_escalation_next_volunteer_then_dispatcher(gs):
    t = config.TIMERS["demo"]
    aid = gs.ingest(alert(), "satellite")["alert_id"]
    gs.clock_obj.t += t.next_volunteer_s + 0.1
    gs.tick()
    assert len(json.loads(gs.db.alert(aid)["notified"])) == 2
    assert gs.db.alert(aid)["escalated_at"] is None
    gs.clock_obj.t = gs.db.alert(aid)["first_seen"] + t.dispatcher_flag_s + 0.1
    gs.tick()
    assert gs.db.alert(aid)["escalated_at"] is not None


def test_no_escalation_once_volunteer_accepted(gs):
    aid = gs.ingest(alert(), "satellite")["alert_id"]
    gs.volunteer_accepted(aid, BUS, "test")
    gs.clock_obj.t += 1000
    gs.tick()
    a = gs.db.alert(aid)
    assert a["escalated_at"] is None and len(json.loads(a["notified"])) == 1


def test_snapshot_is_json_serialisable(gs):
    gs.ingest(alert(), "satellite")
    json.dumps(gs.snapshot())


def test_relay_and_gateway_copies_get_a_confirmation_to_carry_back(gs):
    r = gs.ingest(alert(), "relay:bus")
    ack = decode(bytes.fromhex(r["ack_hex"]), KEY)          # signed with the BOX key
    assert ack.status == AckStatus.DISPATCHED and ack.msg_id == 1 and ack.device_id == DEV
    r2 = gs.ingest(alert(retry=1), "gateway")
    assert "ack_hex" in r2
    assert "ack_hex" not in gs.ingest(alert(retry=2), "satellite")   # satellite uses the downlink


def test_carried_confirmation_cannot_be_forged_by_the_carrier(gs):
    r = gs.ingest(alert(), "relay:bus")
    bad = bytearray(bytes.fromhex(r["ack_hex"]))
    bad[12] = 1     # carrier tries to change the ETA
    with pytest.raises(Exception):
        decode(bytes(bad), KEY)
