"""Prepare a fresh clone to run the web app on the demo data.

Copies demo/viet_equity_demo.db to data/financial_data.db and creates an empty foundation store
(data/foundation/pilot.db). Never overwrites: an existing file is left alone and reported.

    python scripts/setup_demo.py
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def setup(root: Path = ROOT) -> list:
    done = []
    target = root / "data" / "financial_data.db"
    if target.exists():
        done.append(f"kept existing {target} (not overwritten)")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / "demo" / "viet_equity_demo.db", target)
        done.append(f"copied the demo database to {target}")
    store = root / "data" / "foundation" / "pilot.db"
    if store.exists():
        done.append(f"kept existing {store} (not overwritten)")
    else:
        store.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, str(ROOT / "src" / "foundation_update.py"), "init", "--db", str(store)],
                       check=True, cwd=ROOT)
        done.append(f"created an empty foundation store {store}")
    return done


if __name__ == "__main__":
    print("\n".join(setup()))
