"""`uv run python -m locate ...` from `host/`: see `locate_cli.py`."""

import os
import sys
from pathlib import Path

# At most 4 threads for the numerical libraries (project rule). Set before
# numpy is imported; a smaller value from the environment is kept.
for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    try:
        _keep = 0 < int(os.environ.get(_name, "")) <= 4
    except ValueError:
        _keep = False
    if not _keep:
        os.environ[_name] = "4"

# The host tools are flat modules in bench/, live/, collect/ and locate/ (see
# `pythonpath` in pyproject.toml); make them importable here as well.
_HOST = Path(__file__).resolve().parent.parent
for _dir in ("locate", "collect", "live", "bench"):
    sys.path.insert(0, str(_HOST / _dir))

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import locate_cli  # noqa: E402

if __name__ == "__main__":
    sys.exit(locate_cli.main())
