import pytest

from resqbox.detection import CancelState, CancelWindow, CrashDetector, DetectorConfig
from resqbox.protocol import CrashFlags
from resqbox.sensors import SCENARIOS, replay


@pytest.mark.parametrize("name", ["frontal_crash", "rollover", "two_wheeler_fall", "parked_car_hit"])
@pytest.mark.parametrize("seed", range(5))
def test_crashes_are_detected(name, seed):
    tr = SCENARIOS[name](seed=seed)
    evt = replay(tr, CrashDetector())
    assert evt is not None, name
    assert evt.t - tr.event_t < 4.0, "decision within 4 s of the event"
    assert CrashFlags.IMPACT in evt.flags


@pytest.mark.parametrize("name", ["pothole", "hard_brake", "speed_breaker", "door_slam", "dropped_on_seat"])
@pytest.mark.parametrize("seed", range(5))
def test_non_crashes_are_ignored(name, seed):
    assert replay(SCENARIOS[name](seed=seed), CrashDetector()) is None


def test_box_tipped_over_while_parked_is_ignored():
    """v0.1 flagged this every time (impact + tilt). Rollover now needs recent motion."""
    for seed in range(10):
        assert replay(SCENARIOS["dropped_on_seat"](seed=seed), CrashDetector()) is None


def test_rollover_still_counts_without_gps():
    """No GPS fix at all (antenna destroyed): motion unknown, so rollover is allowed."""
    tr = SCENARIOS["rollover"]()
    tr.gps = []
    evt = replay(tr, CrashDetector())
    assert evt is not None and CrashFlags.ROLLOVER in evt.flags


def test_parked_car_hit_hard_is_still_detected():
    evt = replay(SCENARIOS["parked_car_hit"](), CrashDetector())
    assert evt is not None and CrashFlags.IMPACT in evt.flags


def test_one_check_alone_is_not_enough():
    # hard braking: sudden stop fires, impact does not
    d = CrashDetector()
    assert replay(SCENARIOS["hard_brake"](), d) is None
    assert d.last_stop_t is not None and d.last_impact_t is None


def test_severe_impact_alone_triggers():
    tr = SCENARIOS["frontal_crash"](peak_g=15.0)
    tr.gps = [(t, 60.0) for t, _ in tr.gps]   # GPS never shows the stop (e.g. antenna destroyed)
    evt = replay(tr, CrashDetector())
    assert evt is not None and evt.flags == CrashFlags.IMPACT


def test_pre_crash_buffer_is_five_seconds():
    evt = replay(SCENARIOS["frontal_crash"](), CrashDetector())
    assert len(evt.pre_crash) == 500


def test_bench_profile_is_more_sensitive():
    tr = SCENARIOS["frontal_crash"](peak_g=2.5, speed=8)
    assert replay(tr, CrashDetector()) is None
    assert replay(tr, CrashDetector(DetectorConfig.bench())) is not None


def test_cancel_window():
    w = CancelWindow(100.0, 15)
    assert w.tick(110) is CancelState.COUNTING
    assert w.cancel(110) and w.state is CancelState.CANCELLED
    w2 = CancelWindow(100.0, 15)
    assert w2.tick(115.0) is CancelState.EXPIRED
    assert not w2.cancel(116)   # too late to cancel once sent


def test_csv_roundtrip_gives_same_decision(tmp_path):
    from resqbox.sensors import load_csv, save_csv
    for name in ("frontal_crash", "pothole"):
        tr = SCENARIOS[name]()
        save_csv(tr, tmp_path / f"{name}.csv")
        again = load_csv(tmp_path / f"{name}.csv")
        assert (replay(again, CrashDetector()) is None) == (replay(tr, CrashDetector()) is None)
