"""Shared paths for the pipeline.

Data lives in ../data/snapshot_YYYY-MM-DD/ (not committed to git).
By default every step works on the newest snapshot; set MDR_SNAPSHOT=snapshot_2026-11-16
to pin another one. MDR_TAG selects a parallel run of the same chain:
  ""        manufacturers (default)
  "_roles"  PR / AR / IM actors      (actors_dk_roles.csv -> master_dk_roles.csv)
  "_large"  large groups block      (master_dk_large.csv)
"""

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
