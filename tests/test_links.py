import random

from resqbox.lora_air import time_on_air, unwrap, wrap
from resqbox.satsim import SatChannel


def test_sat_loss_rate_close_to_setting():
    ch = SatChannel(loss=0.3, rng=random.Random(1))
    lost = sum(ch.transmit(30) is None for _ in range(10000))
    assert 2800 < lost < 3200


def test_sat_blocked_and_size_limit():
    assert SatChannel(blocked=True).transmit(30) is None
    assert SatChannel(max_bytes=20).transmit(30) is None
    d = SatChannel(delay_min=10, delay_max=60, rng=random.Random(2)).transmit(30)
    assert 10 <= d <= 60


def test_lora_time_on_air_matches_semtech_calculator():
    # Semtech calculator, 125 kHz, CR 4/5, 8-symbol preamble, explicit header, CRC on
    assert abs(time_on_air(30, 7) - 0.0719) < 0.002
    assert abs(time_on_air(30, 9) - 0.2263) < 0.002
    assert time_on_air(30, 12) > 1.5


def test_envelope_roundtrip():
    nid, lat, lon, p = unwrap(wrap(0x56000101, 11.25, 78.31, b"abc"))
    assert (nid, lat, lon, p) == (0x56000101, 11.25, 78.31, b"abc")
