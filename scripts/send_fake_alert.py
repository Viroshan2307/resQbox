"""Test plan row "Fake alert": send forged packets and check the ground station rejects them.

With the demo running:   python scripts/send_fake_alert.py
Each case should appear under "Rejected packets" on the dashboard and no new alert should appear.
"""
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from resqbox import config  # noqa: E402
from resqbox.protocol import CrashFlags, FlashAlert, demo_key  # noqa: E402

dev = config.DEFAULT_DEVICE
now = int(time.time())
good = FlashAlert(dev, 4242, now, 11.30, 78.40, CrashFlags.IMPACT | CrashFlags.ROLLOVER).encode(demo_key(dev))
cases = {
    "wrong key (attacker guesses the device id)": FlashAlert(dev, 4243, now, 11.3, 78.4, CrashFlags.IMPACT).encode(b"attacker" * 4),
    "real packet with the location changed": good[:11] + (113500000).to_bytes(4, "big") + good[15:],
    "unregistered device": FlashAlert(0x0BADF00D, 1, now, 11.3, 78.4, CrashFlags.IMPACT).encode(demo_key(0x0BADF00D)),
    "truncated packet": good[:20],
}
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
for name, raw in cases.items():
    s.sendto(raw, (config.HOST, config.SAT_UPLINK_PORT))
    print(f"sent over the simulated satellite: {name} ({len(raw)} B)")
print("Now check 'Rejected packets' on the dashboard (arrives after the satellite delay, unless lost).")
