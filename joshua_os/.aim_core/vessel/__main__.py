"""Allow `python3 -m vessel <command>` execution (#209)."""
from __future__ import annotations

import sys

from aim_vessel import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
