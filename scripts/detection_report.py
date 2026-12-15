"""Run every simulated scenario 20 times (different noise seeds) through the detector.

These are SIMULATED traces, so this checks the logic, not real-world accuracy.
Replace with recorded traces in tests/data/ once the board exists.

    python scripts/detection_report.py
"""
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from resqbox.detection import CrashDetector  # noqa: E402
from resqbox.sensors import SCENARIOS, replay  # noqa: E402

RUNS = 20
print("| Scenario | Is a crash? | Flagged by detector | Median decision time after event | What the box does |")
print("|---|---|---|---|---|")
for name, make in SCENARIOS.items():
    hits, lat = 0, []
    crash = make().is_crash
    for seed in range(RUNS):
        tr = make(seed=seed)
        evt = replay(tr, CrashDetector())
        if evt:
            hits += 1
            lat.append(evt.t - tr.event_t)
    action = ("alert after 15 s window" if crash else
              ("FALSE FLAG: driver must press Cancel" if hits else "nothing"))
    print(f"| {name} | {'yes' if crash else 'no'} | {hits}/{RUNS} | "
          f"{statistics.median(lat):.1f} s | {action} |" if lat else
          f"| {name} | {'yes' if crash else 'no'} | {hits}/{RUNS} | – | {action} |")
