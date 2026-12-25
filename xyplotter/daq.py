"""
xyplotter/daq.py
----------------
Data acquisition building blocks for XY-plotter applications.

  • AnalogInput — a continuous NI-DAQmx voltage task on a few aliased
    channels; each read returns the mean of the newest samples per channel.
  • resolve_resource / load_xy_csv / replay_times — find and read the (x, y)
    CSV files an application replays when it simulates a sweep.

nidaqmx is imported here, so the package must be installed even when an
application runs fully simulated (no task is created then).
"""

from __future__ import annotations

import csv
import math
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import nidaqmx
import numpy as np
from nidaqmx.constants import AcquisitionType, OverwriteMode, ReadRelativeTo


class AnalogInput:
    """
    A continuous NI-DAQmx analog-input task (physical, or a simulated device
    set up in NI MAX) on *channels*: (physical line, alias) pairs such as
    ("ai0", "Position").  read_means() returns one mean voltage per channel,
    in that order.
    """

    def __init__(self, device: str, channels: Sequence[Tuple[str, str]], sample_rate: int,
                 samples_per_read: int, task_name: str = "XYPlotterDAQ",
                 v_range: Tuple[float, float] = (-10.0, 10.0)) -> None:
        self.device = device
        self.channels = tuple(channels)
        self.sample_rate = sample_rate
        self.samples_per_read = samples_per_read
        self.task_name = task_name
        self.v_range = v_range
        self.task: Optional[nidaqmx.Task] = None

    @property
    def connected(self) -> bool:
        return self.task is not None

    @property
    def lines(self) -> str:
        """The physical lines, e.g. "PXI_4300/ai0:2" (as text for messages)."""
        names = [line for line, _alias in self.channels]
        if len(names) > 1 and all(n.startswith("ai") for n in names):
            return f"{self.device}/{names[0]}:{names[-1][2:]}"
        return ", ".join(f"{self.device}/{n}" for n in names)

    def connect(self) -> bool:
        """Start the task.  Returns False (and prints why) if it can't."""
        self.disconnect(quiet=True)              # never leave an earlier task open
        try:
            # Keep the task on self from the moment it exists, so disconnect()
            # also releases a half-built task — otherwise nidaqmx keeps its
            # resources reserved and warns (DaqResourceWarning) when freed.
            self.task = task = nidaqmx.Task(self.task_name)
            for line, alias in self.channels:
                task.ai_channels.add_ai_voltage_chan(
                    f"{self.device}/{line}", name_to_assign_to_channel=alias,
                    min_val=self.v_range[0], max_val=self.v_range[1],
                )
            task.timing.cfg_samp_clk_timing(
                rate=self.sample_rate,
                sample_mode=AcquisitionType.CONTINUOUS,
                samps_per_chan=self.sample_rate * 30,      # buffer: 30 s of samples
            )
            # Every read returns the NEWEST samples_per_read samples, and the
            # buffer overwrites samples that were never read.  Reads are much
            # slower than the acquisition, so reading the oldest samples
            # instead would lag further and further behind and overflow the
            # buffer after ~30 s ("not able to keep up").
            task.in_stream.overwrite = OverwriteMode.OVERWRITE_UNREAD_SAMPLES
            task.in_stream.relative_to = ReadRelativeTo.MOST_RECENT_SAMPLE
            task.in_stream.offset = -self.samples_per_read
            task.start()
        except nidaqmx.errors.Error as e:     # DaqError, or DaqNotFoundError (no driver)
            print(f"[DAQ] task failed to start: {e}")
            self.disconnect(quiet=True)
            print(f"[DAQ] NOT connected — live readings unavailable "
                  f"(check daq_device = {self.device!r} against NI MAX).")
            return False
        aliases = ", ".join(alias for _line, alias in self.channels)
        print(f"[DAQ] task started — {aliases} ({self.lines}).")
        return True

    def disconnect(self, quiet: bool = False) -> None:
        """Stop and close the task.  Safe to call more than once; the task is
        always closed even if stopping it fails."""
        task, self.task = self.task, None
        if task is not None:
            try:
                task.stop()
            except nidaqmx.errors.Error:
                pass
            finally:
                try:
                    task.close()
                except nidaqmx.errors.Error as e:
                    print(f"[DAQ] task close failed: {e}")
        if not quiet:
            print("[DAQ] disconnected.")

    def read_means(self) -> np.ndarray:
        """
        Mean voltage per channel over the newest samples_per_read samples.

        Zeros if there is no task.  NaN for every channel when there is no
        reading yet (task just started) or the read failed — callers then
        keep their last value instead of showing zeros.  A failed read
        restarts the task so it recovers on the next poll.
        """
        n = len(self.channels)
        if self.task is None:
            return np.zeros(n)
        no_reading = np.full(n, np.nan)
        try:
            # Just after the task starts fewer than samples_per_read samples
            # exist, and the read would reach before sample 0 (error -200277).
            if self.task.in_stream.total_samp_per_chan_acquired < self.samples_per_read:
                return no_reading
            data = self.task.read(number_of_samples_per_channel=self.samples_per_read)
        except nidaqmx.DaqError as e:
            print(f"[DAQ] read failed, restarting task: {e}")
            try:
                self.task.stop()
                self.task.start()
            except nidaqmx.DaqError:
                pass
            return no_reading
        arr = np.array(data)                  # (channels, samples) for multi-channel tasks
        if arr.ndim == 1:                     # single-channel / single-sample edge cases
            arr = arr.reshape(n, -1)
        return arr.mean(axis=1)


# ---------------------------------------------------------------------------
# Simulation files
# ---------------------------------------------------------------------------
def resolve_resource(rel_path: str, base_dir: Path) -> Path:
    """*rel_path* (e.g. "sim/PG.csv") under *base_dir* (an application's
    folder; inside a PyInstaller bundle that folder is in sys._MEIPASS), or
    next to the exe, or in the current folder."""
    candidates: List[Path] = [Path(base_dir) / rel_path]
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / rel_path)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / rel_path)
    candidates.append(Path.cwd() / rel_path)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"Simulation CSV not found: {rel_path}")


def load_xy_csv(path: Path) -> List[Tuple[float, float]]:
    """Finite (x, y) pairs from the first two columns of a CSV with a header."""
    samples: List[Tuple[float, float]] = []
    with Path(path).open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        next(reader, None)  # skip header
        for row in reader:
            if len(row) < 2:
                continue
            try:
                x, y = float(row[0]), float(row[1])
            except ValueError:
                continue
            if math.isnan(x) or math.isnan(y):
                continue
            samples.append((x, y))
    return samples


def replay_times(count: int, step_s: float) -> np.ndarray:
    """Times (s) of *count* samples replayed one every *step_s*."""
    return np.arange(count) * step_s
