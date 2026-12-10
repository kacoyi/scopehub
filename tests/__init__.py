"""Make the repository root and the Python workers importable for every test entry point."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_PATHS = [str(ROOT), str(ROOT / 'python')]
for _path in reversed(_PATHS):
    if _path not in sys.path:
        sys.path.insert(0, _path)
_inherited = [p for p in os.environ.get('PYTHONPATH', '').split(os.pathsep) if p and p not in _PATHS]
os.environ['PYTHONPATH'] = os.pathsep.join(_PATHS + _inherited)
