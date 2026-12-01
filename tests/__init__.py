"""Test bootstrap: the modules live in src/, test helpers in tests/.
Run from the repository root:  python -m unittest discover -s tests -t ."""
import sys
from pathlib import Path

for _folder in (Path(__file__).resolve().parent.parent / "src", Path(__file__).resolve().parent):
    if str(_folder) not in sys.path:
        sys.path.insert(0, str(_folder))
