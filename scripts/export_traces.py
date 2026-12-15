"""Write every simulated scenario to tests/data/sim_<name>.csv (same format the real board will log)."""
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from resqbox.sensors import SCENARIOS, save_csv  # noqa: E402

for name, make in SCENARIOS.items():
    save_csv(make(), root / "tests/data" / f"sim_{name}.csv")
    print("wrote", f"tests/data/sim_{name}.csv")
