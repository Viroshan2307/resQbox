"""One-command demo: starts every piece on this laptop and runs a crash story.

    python -m resqbox.demo                      # main story: crash, alert over satellite + LoRa, volunteer accepts
    python -m resqbox.demo --story sat-blocked  # no sky view: the alert reaches the station through a volunteer
    python -m resqbox.demo --story lossy        # 50 % satellite loss: retries until confirmed
    python -m resqbox.demo --story no-volunteer # nobody accepts: next volunteer, then dispatcher flag
    python -m resqbox.demo --story false-alarm  # pothole ignored; box knocked off its mount is cancelled

Open http://127.0.0.1:8000 for the dashboard. Ctrl+C stops everything.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
import webbrowser
from pathlib import Path

from . import config

V = {v[0]: v for v in config.VOLUNTEERS}
BUS, VAN, CAB, AMB = (f"{v[0]:08X}" for v in config.VOLUNTEERS)

STORIES = {
    "main": dict(
        about="Car crash on the ghat road. Alert goes out on satellite (10% loss) and LoRa. The bus accepts, "
              "the milk van declines, the cab is told to stand by. The station confirms back to the car.",
        sat=["--loss", "0.1", "--delay", "3", "8"],
        volunteers=[[BUS, "--policy", "accept", "--react", "5", "--network-after", "20"],
                    [VAN, "--policy", "decline", "--react", "3"],
                    [CAB, "--policy", "accept", "--react", "9", "--network-after", "0"]],
        box=["--scenario", "frontal_crash"]),
    "sat-blocked": dict(
        about="Satellite blocked (deep cutting / tree cover). The bus accepts over LoRa, carries the alert "
              "and uploads it when it reaches coverage 25 s after accepting, then broadcasts the station's signed "
              "confirmation back over LoRa, so the car stops resending without any satellite.",
        sat=["--blocked", "--delay", "3", "8"],
        volunteers=[[BUS, "--policy", "accept", "--react", "4", "--network-after", "25"]],
        box=["--scenario", "rollover", "--max-retries", "12"]),
    "lossy": dict(
        about="50% satellite loss each way. The box resends every 5 s until a confirmation gets through; "
              "the station merges every duplicate into one alert.",
        sat=["--loss", "0.5", "--delay", "2", "6"],
        volunteers=[[BUS, "--policy", "accept", "--react", "6", "--network-after", "40"]],
        box=["--scenario", "two_wheeler_fall", "--vehicle", "two_wheeler", "--occupants", "1",
             "--device", f"{config.DEVICES[1][0]:08X}"]),
    "no-volunteer": dict(
        about="Every nearby driver declines. The station moves down the volunteer list, then flags the "
              "alert to a human dispatcher.",
        sat=["--loss", "0", "--delay", "3", "6"],
        volunteers=[[BUS, "--policy", "decline", "--react", "4"], [VAN, "--policy", "decline", "--react", "6"]],
        box=["--scenario", "frontal_crash", "--hazmat"]),
    "false-alarm": dict(
        about="A pothole at 50 km/h, then the box knocked onto its side while parked (ignored: rollover needs "
              "recent motion), then a real crash that the driver cancels in the 15 s window. Nothing is sent.",
        sat=["--delay", "3", "6"],
        volunteers=[[BUS, "--policy", "accept"]],
        box=["--scenario", "pothole"],
        box2=["--scenario", "dropped_on_seat"],
        box3=["--scenario", "frontal_crash", "--cancel-after", "6"]),
}


def wait_http(url: str, timeout=15.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            urllib.request.urlopen(url, timeout=1)
            return True
        except Exception:
            time.sleep(0.3)
    return False


def main(argv=None):
    p = argparse.ArgumentParser(description="resQbox all-in-one demo")
    p.add_argument("--story", choices=list(STORIES), default="main")
    p.add_argument("--wait", type=float, default=6.0, help="seconds before the crash, to get the dashboard ready")
    p.add_argument("--open", action="store_true", help="open the dashboard in the browser")
    p.add_argument("--exit-when-done", action="store_true", help="stop everything once the black box finishes")
    p.add_argument("--after", type=float, default=45.0, help="with --exit-when-done: seconds to keep running after")
    p.add_argument("--summary", help="write the black box timing summary (JSON) here")
    a = p.parse_args(argv)
    story = STORIES[a.story]

    env = dict(os.environ, PYTHONUNBUFFERED="1", FORCE_COLOR=os.environ.get("FORCE_COLOR", "1"))
    py = [sys.executable, "-m"]
    procs: list[subprocess.Popen] = []

    def spawn(*args):
        procs.append(subprocess.Popen([*py, *args], env=env))
        return procs[-1]

    def stop(*_):
        for pr in reversed(procs):
            if pr.poll() is None:
                pr.send_signal(signal.SIGINT)
        for pr in procs:
            try:
                pr.wait(3)
            except subprocess.TimeoutExpired:
                pr.kill()

    print(f"\n=== resQbox demo: {a.story} ===\n{story['about']}\n"
          f"(The satellite link and the 112/108/1033 hand-off are SIMULATED.)\n")
    try:
        spawn("resqbox.lora_air", "--range-km", "6", "--seed", "7")
        spawn("resqbox.satsim", *story["sat"], "--seed", "11")
        spawn("resqbox.ground_station", "--profile", "demo", "--db", ":memory:")
        url = f"http://{config.HOST}:{config.GS_HTTP_PORT}"
        if not wait_http(url + "/api/state"):
            print("ground station did not start (is port 8000 in use?)")
            return 1
        print(f"\n>>> Dashboard: {url}\n")
        if a.open:
            webbrowser.open(url)
        for v in story["volunteers"]:
            spawn("resqbox.volunteer", "--id", *v)
        time.sleep(a.wait)
        summary = a.summary or str(Path(tempfile.gettempdir()) / "resqbox_summary.json")
        box = spawn("resqbox.blackbox", *story["box"], "--summary", summary)
        box.wait()
        for extra in ("box2", "box3"):
            if extra in story:
                time.sleep(2)
                spawn("resqbox.blackbox", *story[extra]).wait()
        if a.exit_when_done:
            time.sleep(a.after)
        else:
            print(f"\n>>> Black box finished. Dashboard still live at {url}. Ctrl+C to stop.\n")
            while True:
                time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
