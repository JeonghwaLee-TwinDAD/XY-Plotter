"""
main.py
-------
Entry point for the Flow Grind test system.

Runs the full test sequence (3-way lap, 4-way lap, No Load, Pressure Gain,
Leakage) in a single window. The cycle menu picks which group of test IDs
"Start" runs: 3-Way Lap, All Sequence, 4-Way Lap, No Load Drift, Pressure
Gain, or Leakage.
"""

#import matplotlib
#matplotlib.use('WebAgg')
import matplotlib.pyplot as plt

import config
from tpi import TPI


def main() -> None:
    print(f"[Config] {config.CONFIG_PATH}")
    tpi = TPI()

    try:
        tpi.startup()
        tpi.preUUT()

        # Tests will be triggered when the operator clicks Start.
        plt.show()
    finally:
        # -----------------------------------------------------------
        # Teardown
        # -----------------------------------------------------------
        # tpi.postUUT() normally runs when the operator closes the window
        # (TPI._on_window_close) and closes the DAQ task.  This also closes
        # it on any other exit — e.g. Ctrl+C at the serial-number prompt or
        # an error — so NI-DAQmx resources are never left reserved.
        tpi.release(quiet=True)


if __name__ == "__main__":
    main()
