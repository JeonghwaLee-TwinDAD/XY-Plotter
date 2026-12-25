"""Flow Grind backfill (same as ``python -m apps.flowgrind.backfill``); see
apps/flowgrind/backfill.py for the options."""

import sys

from apps.flowgrind.backfill import main

if __name__ == "__main__":
    sys.exit(main())
