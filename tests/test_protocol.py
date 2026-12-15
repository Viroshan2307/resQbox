import json
from pathlib import Path

import pytest

from resqbox.protocol import (ALERT_LEN, ACK_LEN, REPORT_LEN, Ack, AckStatus, CrashFlags, FlashAlert, FullReport,
                              IntegrityError, VehicleType, decode, demo_key)

KEY = demo_key(0xB0C5A001)


def test_sizes_match_spec():
    assert ALERT_LEN == 30     # the design doc's 30-byte flash alert
    assert REPORT_LEN < 100    # full report "under 100 bytes"
    assert ACK_LEN == 25


def test_alert_roundtrip():
    a = FlashAlert(0xB0C5A001, 513, 1797300000, 11.2612345, 78.3221987, CrashFlags.IMPACT | CrashFlags.ROLLOVER, 3, 3)
    raw = a.encode(KEY)
    assert len(raw) == 30
    b = decode(raw, KEY)
    assert b.device_id == a.device_id and b.msg_id == 513 and b.flags == a.flags and b.retry == 3
    assert abs(b.lat - a.lat) < 1e-7 and abs(b.lon - a.lon) < 1e-7   # ~1 cm


def test_negative_coordinates():
    a = FlashAlert(1, 1, 0, -33.8688, -151.2093, CrashFlags.IMPACT)
    b = decode(a.encode(KEY), KEY)
    assert abs(b.lat + 33.8688) < 1e-7 and abs(b.lon + 151.2093) < 1e-7


def test_report_and_ack_roundtrip():
    r = FullReport(0xB0C5A001, 9, 100, 9.18, 61.5, 170, VehicleType.TRUCK, 3, True, 87, 0, 1200)
    r2 = decode(r.encode(KEY), KEY)
    assert r2.peak_g == 9.18 and r2.speed_before_kmh == 61.5 and r2.hazardous_cargo and r2.vehicle_type == VehicleType.TRUCK
    k = Ack(0xB0C5A001, 9, 200, AckStatus.DISPATCHED, 14, 0)
    k2 = decode(k.encode(KEY), KEY)
    assert k2.status == AckStatus.DISPATCHED and k2.eta_min == 14


def test_every_single_bit_flip_is_rejected():
    raw = FlashAlert(0xB0C5A001, 7, 1797300000, 11.26, 78.32, CrashFlags.IMPACT).encode(KEY)
    for i in range(len(raw)):
        for bit in range(8):
            bad = bytearray(raw)
            bad[i] ^= 1 << bit
            with pytest.raises((IntegrityError, ValueError)):
                decode(bytes(bad), KEY)


def test_wrong_key_rejected():
    raw = FlashAlert(0xB0C5A001, 7, 0, 11.26, 78.32, CrashFlags.IMPACT).encode(demo_key(0x12345678))
    with pytest.raises(IntegrityError):
        decode(raw, KEY)


def test_wrong_length_rejected():
    raw = FlashAlert(0xB0C5A001, 7, 0, 11.26, 78.32, CrashFlags.IMPACT).encode(KEY)
    with pytest.raises(ValueError):
        decode(raw + b"\x00", KEY)


def test_python_matches_committed_test_vectors():
    """The same vectors the C firmware test checks (firmware/test)."""
    tv = json.loads((Path(__file__).parents[1] / "firmware/test/test_vectors.json").read_text())
    key = bytes.fromhex(tv["key_hex"])
    for v in tv["vectors"]:
        raw = bytes.fromhex(v["hex"])
        pkt = decode(raw, key)
        assert pkt.encode(key) == raw, v["name"]
        assert type(pkt).__name__ == v["type"]
