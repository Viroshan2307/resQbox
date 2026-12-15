"""Delivery under satellite loss (test plan row "Delivery under loss").

Discrete-event simulation of the black box retry loop against the SatChannel
model (same code the live simulator uses), with the REAL timers from the
design doc: resend every 30 s, satellite delay 10-60 s each way.

For each loss level: N crashes. A crash is "delivered" when the ground station
gets any copy; "confirmed" when a confirmation gets back to the box. The box
gives up after --horizon seconds (stands in for the battery floor).

    python scripts/loss_experiment.py --runs 1000
"""
import argparse
import heapq
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from resqbox.protocol import ACK_LEN, ALERT_LEN  # noqa: E402
from resqbox.satsim import SatChannel  # noqa: E402


def one_crash(loss, retry_s, dmin, dmax, horizon, rng):
    ch = SatChannel(loss=loss, delay_min=dmin, delay_max=dmax, rng=rng)
    q = [(0.0, "tx")]
    first_rx = confirmed = None
    sends = 0
    while q:
        t, ev = heapq.heappop(q)
        if t > horizon:
            break
        if ev == "tx":
            if confirmed is not None:
                continue
            sends += 1
            d = ch.transmit(ALERT_LEN)
            if d is not None:
                heapq.heappush(q, (t + d, "rx"))
            heapq.heappush(q, (t + retry_s, "tx"))
        elif ev == "rx":                      # ground station got a copy, sends a confirmation
            first_rx = t if first_rx is None else first_rx
            d = ch.transmit(ACK_LEN)
            if d is not None:
                heapq.heappush(q, (t + d, "ack"))
        elif ev == "ack" and confirmed is None:
            confirmed = t
    return first_rx, confirmed, sends


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--runs", type=int, default=1000)
    p.add_argument("--retry", type=float, default=30)
    p.add_argument("--delay", type=float, nargs=2, default=(10, 60))
    p.add_argument("--horizon", type=float, default=600, help="seconds before the box gives up")
    p.add_argument("--seed", type=int, default=2027)
    a = p.parse_args()
    rng = random.Random(a.seed)
    print(f"Satellite loss experiment: {a.runs} crashes per row, resend every {a.retry:g}s, "
          f"delay {a.delay[0]:g}-{a.delay[1]:g}s each way, box gives up after {a.horizon:g}s. SIMULATED link.\n")
    print("| Loss each way | Reached ground station | Median time to station | Confirmed back at box | "
          "Median time to confirmation | 95th pct to confirmation | Avg transmissions |")
    print("|---|---|---|---|---|---|---|")
    for loss in (0.0, 0.1, 0.3, 0.5):
        res = [one_crash(loss, a.retry, *a.delay, a.horizon, rng) for _ in range(a.runs)]
        rx = [r[0] for r in res if r[0] is not None]
        ok = [r[1] for r in res if r[1] is not None]
        q95 = statistics.quantiles(ok, n=20)[-1] if len(ok) > 20 else float("nan")
        print(f"| {loss:.0%} | {len(rx) / a.runs:.1%} | {statistics.median(rx):.0f} s | {len(ok) / a.runs:.1%} | "
              f"{statistics.median(ok):.0f} s | {q95:.0f} s | {statistics.mean(r[2] for r in res):.1f} |")


if __name__ == "__main__":
    main()
