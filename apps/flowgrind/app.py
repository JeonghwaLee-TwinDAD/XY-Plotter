"""
apps/flowgrind/app.py
---------------------
Entry point for the Flow Grind test system (``python main.py`` or
``python -m apps.flowgrind``).

Runs the full test sequence (3-way lap, 4-way lap, No Load, Pressure Gain,
Leakage) in a single window. The cycle menu picks which group of test IDs
"Start" runs: 3-Way Lap, All Sequence, 4-Way Lap, No Load Drift, Pressure
Gain, or Leakage.
"""

import matplotlib.pyplot as plt

from .config import CONFIG_PATH
from .flowgrind import FlowGrind


def main() -> None:
    print(f"[Config] {CONFIG_PATH}")
    flow_grind = FlowGrind()

    try:
        flow_grind.startup()
        flow_grind.preUUT()

        # Tests will be triggered when the operator clicks Start.
        plt.show()
    finally:
        # flow_grind.postUUT() normally runs when the operator closes the window
        # and closes the DAQ task.  This also closes it on any other exit —
        # e.g. Ctrl+C at the serial-number prompt or an error — so NI-DAQmx
        # resources are never left reserved.
        flow_grind.release(quiet=True)


if __name__ == "__main__":
    main()
