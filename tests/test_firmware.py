"""Firmware checks that run on a laptop: the C++ crash detector the ESP32 runs
(firmware/wokwi/detector.h) must give the same verdict as resqbox/detection.py on
every recorded trace, and the Wokwi project must stay consistent."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from resqbox.detection import CrashDetector, DetectorConfig
from resqbox.sensors import load_csv, replay

ROOT = Path(__file__).resolve().parents[1]
FW = ROOT / "firmware"
TRACES = sorted((ROOT / "tests" / "data").glob("*.csv"))


@pytest.fixture(scope="module")
def detector_bin(tmp_path_factory):
    cxx = shutil.which("g++") or shutil.which("clang++")
    if not cxx:
        pytest.skip("no C++ compiler")
    out = tmp_path_factory.mktemp("fw") / "test_detector"
    subprocess.run([cxx, "-std=c++11", "-O2", "-Wall", "-Werror", "-o", str(out),
                    str(FW / "test" / "test_detector.cpp")], check=True)
    return out


@pytest.mark.parametrize("profile", ["vehicle", "bench"])
@pytest.mark.parametrize("trace", TRACES, ids=[t.stem for t in TRACES])
def test_cpp_detector_matches_python(detector_bin, trace, profile):
    args = [str(detector_bin), str(trace)] + (["bench"] if profile == "bench" else [])
    got = json.loads(subprocess.run(args, check=True, capture_output=True, text=True).stdout)
    evt = replay(load_csv(trace), CrashDetector(DetectorConfig.bench() if profile == "bench" else None))
    assert got["fired"] == (evt is not None)
    if evt:
        assert got["flags"] == int(evt.flags)
        assert got["t"] == pytest.approx(evt.t, abs=1e-6)
        assert got["peak_g"] == pytest.approx(evt.peak_g, abs=0.011)
        assert got["tilt_deg"] == pytest.approx(evt.tilt_deg, abs=0.11)
        assert got["speed_before_kmh"] == pytest.approx(evt.speed_before_kmh, abs=0.01)
        assert got["min_speed_after_kmh"] == pytest.approx(evt.min_speed_after_kmh, abs=0.01)
        assert abs(got["detect_ms"] - evt.detect_ms) <= 1


def test_wokwi_protocol_header_is_the_same_file():
    assert (FW / "wokwi" / "resqbox_protocol.h").read_bytes() == (FW / "include" / "resqbox_protocol.h").read_bytes(), \
        "copy firmware/include/resqbox_protocol.h into firmware/wokwi/ (Wokwi needs it next to sketch.ino)"


def test_wokwi_diagram_wiring_matches_config():
    d = json.loads((FW / "wokwi" / "diagram.json").read_text())
    ids = {p["id"] for p in d["parts"]}
    conns = {(a, b) for a, b, *_ in d["connections"]} | {(b, a) for a, b, *_ in d["connections"]}
    for a, b, *_ in d["connections"]:
        for ref in (a, b):
            assert ref.startswith("$") or ref.split(":")[0] in ids, ref
    cfg = (FW / "wokwi" / "config.h").read_text()
    pin = lambda name: cfg.split(f"#define {name}")[1].split()[0]
    expect = [("imu1:SDA", "PIN_I2C_SDA"), ("imu1:SCL", "PIN_I2C_SCL"), ("oled1:SDA", "PIN_I2C_SDA"),
              ("oled1:SCL", "PIN_I2C_SCL"), ("gps1:TX", "PIN_GPS_RX"), ("bz1:2", "PIN_BUZZER"),
              ("btn1:1.l", "PIN_BTN_CANCEL"), ("btn2:1.l", "PIN_BTN_SOS"), ("btn3:1.l", "PIN_BTN_RESET"),
              ("r1:2", "PIN_LED_RED"), ("r2:2", "PIN_LED_AMBER"), ("r3:2", "PIN_LED_GREEN")]
    for part_pin, define in expect:
        assert (part_pin, f"esp:{pin(define)}") in conns, f"{part_pin} should go to GPIO {pin(define)} ({define})"
    chip = json.loads((FW / "wokwi" / "gps-sim.chip.json").read_text())
    assert {"chip-gps-sim"} <= {p["type"] for p in d["parts"]}
    assert [c["id"] for c in chip["controls"]] == ["speed", "fix"]


def test_volunteer_unit_shares_the_box_radio_code():
    """The volunteer unit's Wokwi project needs its own copies; they must stay the same files."""
    for name in ("radio.h", "radio_mqtt.h", "radio_lora.h", "resqbox_protocol.h"):
        assert (FW / "wokwi-volunteer" / name).read_bytes() == (FW / "wokwi" / name).read_bytes(), \
            f"copy firmware/wokwi/{name} into firmware/wokwi-volunteer/"


def test_volunteer_diagram_wiring_matches_config():
    d = json.loads((FW / "wokwi-volunteer" / "diagram.json").read_text())
    ids = {p["id"] for p in d["parts"]}
    conns = {(a, b) for a, b, *_ in d["connections"]} | {(b, a) for a, b, *_ in d["connections"]}
    for a, b, *_ in d["connections"]:
        for ref in (a, b):
            assert ref.startswith("$") or ref.split(":")[0] in ids, ref
    cfg = (FW / "wokwi-volunteer" / "config.h").read_text()
    pin = lambda name: cfg.split(f"#define {name}")[1].split()[0]
    for part_pin, define in [("oled1:SDA", "PIN_I2C_SDA"), ("oled1:SCL", "PIN_I2C_SCL"), ("bz1:2", "PIN_BUZZER"),
                             ("btn1:1.l", "PIN_BTN_ACCEPT"), ("btn2:1.l", "PIN_BTN_RESET"), ("r1:2", "PIN_LED_ALERT"), ("r2:2", "PIN_LED_GATEWAY")]:
        assert (part_pin, f"esp:{pin(define)}") in conns, f"{part_pin} should go to GPIO {pin(define)} ({define})"


def test_volunteer_unit_timings_match_the_map_simulation():
    from resqbox.world import engine
    cfg = (FW / "wokwi-volunteer" / "config.h").read_text()
    val = lambda name: float(cfg.split(f"#define {name}")[1].split()[0])
    assert val("RQ_RELAY_HOLDOFF_S") == engine.RELAY_HOLDOFF_S
    assert val("RQ_CONFIRM_REPEAT_S") == engine.CONFIRM_REPEAT_S
    assert val("RQ_CONFIRM_FOR_S") == engine.CONFIRM_REPEAT_FOR_S


@pytest.mark.parametrize("sketch", ["wokwi", "wokwi-volunteer"])
def test_sketch_types_declared_before_first_function(sketch):
    """The Arduino IDE / Wokwi puts a prototype of every .ino function just above
    the first function in the file. A struct used in a function signature but
    declared below that point breaks the build ("'X' does not name a type")."""
    import re
    lines = (FW / sketch / "sketch.ino").read_text().splitlines()
    func = re.compile(r"^(?:static\s+)?[A-Za-z_][\w\s\*&:<>]*?\b(\w+)\s*\(([^;]*)\)\s*\{")
    first = next(i for i, l in enumerate(lines) if func.match(l))
    types = {m.group(1): i for i, l in enumerate(lines)
             if (m := re.match(r"^(?:struct|class|enum)\s+(\w+)", l))}
    for i, l in enumerate(lines):
        m = func.match(l)
        if not m:
            continue
        sig = l[: l.index("{")]
        for name, at in types.items():
            if re.search(rf"\b{name}\b", sig):
                assert at < first, f"{sketch}: {name} (line {at+1}) is used by line {i+1} but declared after the first function (line {first+1})"


def test_mqtt_link_reads_every_waiting_message_and_notices_a_lost_map():
    # PubSubClient reads one message per loop(): drain the socket so the map's alerts and
    # Accepts don't queue up behind GPS updates in a slow Wokwi simulation.
    src = (FW / "wokwi" / "radio_mqtt.h").read_text()
    assert "net.available() > 0; k++) mqtt.loop();" in src
    assert "bool map_quiet()" in src and "MAP LINK LOST" in src
    vol = (FW / "wokwi-volunteer" / "sketch.ino").read_text()
    assert vol.count("mqtt_link.map_quiet()") >= 2       # shown on the OLED


def test_volunteer_unit_answers_a_resend_with_the_confirmation_it_carries():
    vol = (FW / "wokwi-volunteer" / "sketch.ino").read_text()
    assert "i->has_ack" in vol and "still resending" in vol
