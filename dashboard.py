"""Flow Grind dashboard (same as ``python -m apps.flowgrind.dashboard``); see
apps/flowgrind/dashboard.py for the options."""

import sys

from apps.flowgrind.dashboard import main

if __name__ == "__main__":
    sys.exit(main())
