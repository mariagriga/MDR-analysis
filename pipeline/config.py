import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
TAG = os.environ.get("MDR_TAG", "")


def latest_snapshot() -> Path:
    name = os.environ.get("MDR_SNAPSHOT")
    if name:
        return DATA / name
    snaps = sorted(DATA.glob("snapshot_*"))
    if not snaps:
        raise FileNotFoundError(f"No snapshot_* folder in {DATA}. Run 01_eudamed_actors.py first.")
    return snaps[-1]
