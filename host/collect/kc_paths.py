"""Makes `host/live` and `host/bench` importable, so that the collection
tools use their code (serial reader, log format, plate layout, onset rule)
instead of copies. Under pytest the three directories are already on the
path (`pythonpath` in pyproject.toml); this is for `uv run collect/...`.

Also here: where the datasets go.
"""

from __future__ import annotations

import sys
from pathlib import Path

HOST_DIR = Path(__file__).resolve().parents[1]

for _name in ("live", "bench"):
    _path = str(HOST_DIR / _name)
    if _path not in sys.path:
        sys.path.append(_path)

#: data/collect at the top of the repository, whatever the current directory
#: is. `data/` is git-ignored.
DATA_DIR = HOST_DIR.parent / "data" / "collect"
