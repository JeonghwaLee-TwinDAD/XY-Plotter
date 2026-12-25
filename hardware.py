"""
hardware.py
-----------
Hardware abstraction layer for the Flow Grind test system.

Responsible for setting up test stand valves, sweeping the spool, and
reading back live sensors (Encoder, Flow Meter, Pressure Transducers).

DAQ channel mapping — named aliases on DAQ_DEVICE (config.yaml daq.daq_device, set up in NI MAX)
-----------------------------------------------------------------------------------
  Position — PXI_4300/ai0  (linear pot / encoder voltage → X axis)
  Flow     — PXI_4300/ai1  (flow transducer voltage     → Y axis, flow tests)
  Pressure — PXI_4300/ai2  (pressure transducer voltage → Y axis, PG/NoLoad tests)
"""

import csv
import math
import queue
import sys
import threading
import time
from pathlib import Path
from typing import List, Optional, Tuple
import numpy as np
import nidaqmx
from nidaqmx.constants import AcquisitionType, OverwriteMode, ReadRelativeTo

from config import (
    DAQ_DEVICE,            # NI MAX device name; DAQ timing and sweep settings come from config.yaml
    FLOW_LIMIT,
    LAP_NULL_BAND,
    LAP_PROFILE_DT,
    LAP_RATE_CLOSE,
    LAP_RATE_FAR,
    SAMPLE_RATE,
    SAMPLES_PER_READ,
    SIM_CSV_STEP_DELAY,
    SIMULATE_SWEEPS,
    SIMULATION,
    STROKE,
    SUPPLY_PRESSURE,
    SWEEP_STEP_DELAY,
    SWEEP_STEPS,
    TEST_SEQUENCE,
)

NUM_AI_CHANNELS  = 3

# Channel aliases (name_to_assign_to_channel), added to the task in this
# order — index in the averaged read matches the add order below.
_CH_POSITION = 0   # "Position" — <DAQ_DEVICE>/ai0
_CH_FLOW     = 1   # "Flow"     — <DAQ_DEVICE>/ai1
_CH_PRESSURE = 2   # "Pressure" — <DAQ_DEVICE>/ai2


def _resolve_sim_path(rel_path: str) -> Path:
    """Resolve a simulation CSV path for source runs and PyInstaller bundles."""
    candidates: List[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass))
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent)
    candidates.append(Path(__file__).resolve().parent)
    candidates.append(Path.cwd())

    for base in candidates:
        candidate = base / rel_path
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"Simulation CSV not found: {rel_path}")


def _load_sim_csv(rel_path: str) -> List[Tuple[float, float]]:
    """Load finite (x, y) sample pairs from a simulation CSV file."""
    path = _resolve_sim_path(rel_path)
    samples: List[Tuple[float, float]] = []
    with path.open(newline="", encoding="utf-8") as fh:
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


def sim_replay_profile(rel_path: str) -> Tuple[np.ndarray, np.ndarray]:
    """(time s, spool position) of a simulation CSV as sweep_spool replays
    it: one sample every SIM_CSV_STEP_DELAY."""
    samples = _load_sim_csv(rel_path)
    xs = np.array([x for x, _y in samples], dtype=float)
    return np.arange(len(xs)) * SIM_CSV_STEP_DELAY, xs


class HardwareInterface:

    def __init__(self) -> None:
        self.is_connected = False
        self.daq_task: nidaqmx.Task | None = None

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    def connect_daq(self) -> None:
        """Open a 3-channel continuous acquisition task (real NI-DAQmx —
        physical or simulated/virtual device, as configured in NI MAX),
        with each physical channel given a friendly alias name."""
        if SIMULATION:
            print("[Hardware] Running in SIMULATION mode.")
            self.is_connected = True
            self.daq_task = None
            return

        self.disconnect_daq(quiet=True)          # never leave an earlier task open

        try:
            # Keep the task on self from the moment it exists, so the one
            # close routine (disconnect_daq) also releases a half-built task —
            # otherwise nidaqmx keeps its resources reserved and warns
            # (DaqResourceWarning) when the object is freed.
            self.daq_task = task = nidaqmx.Task("FlowGrindDAQ")

            # ai0 = Position | ai1 = Flow | ai2 = Pressure — aliased so the
            # task's channels read back by name, matching NI MAX.
            for ai_line, alias in (("ai0", "Position"), ("ai1", "Flow"), ("ai2", "Pressure")):
                task.ai_channels.add_ai_voltage_chan(
                    f"{DAQ_DEVICE}/{ai_line}", name_to_assign_to_channel=alias,
                    min_val=-10.0, max_val=10.0,
                )
            task.timing.cfg_samp_clk_timing(
                rate=SAMPLE_RATE,
                sample_mode=AcquisitionType.CONTINUOUS,
                samps_per_chan=SAMPLE_RATE * 30,       # buffer: 30 s of samples
            )
            # Every read returns the NEWEST SAMPLES_PER_READ samples, and the
            # buffer overwrites samples that were never read.  Reads are much
            # slower than the 1 kHz acquisition, so reading the oldest samples
            # instead would show readings that lag further and further behind
            # and overflow the buffer after ~30 s ("not able to keep up").
            task.in_stream.overwrite = OverwriteMode.OVERWRITE_UNREAD_SAMPLES
            task.in_stream.relative_to = ReadRelativeTo.MOST_RECENT_SAMPLE
            task.in_stream.offset = -SAMPLES_PER_READ
            task.start()
        except nidaqmx.errors.Error as e:     # DaqError, or DaqNotFoundError (no driver)
            print(f"[Hardware] DAQmx task failed to start: {e}")
            self.disconnect_daq(quiet=True)
            print("[Hardware] DAQ NOT connected — live readings unavailable "
                  f"(check DAQ_DEVICE = {DAQ_DEVICE!r} against NI MAX).")
            return

        self.is_connected = True
        print(f"[Hardware] DAQ task started — Position, Flow, Pressure ({DAQ_DEVICE}/ai0:2).")
        print("[Hardware] Connected to Test Stand DAQ/PLC.")

    @property
    def replays_sweeps(self) -> bool:
        """True when test sweeps replay the FG Sim Files CSVs instead of
        reading the DAQ: SIMULATE_SWEEPS is on, or no DAQ task is connected."""
        return SIMULATE_SWEEPS or self.daq_task is None

    def status_detail(self) -> str:
        """One line for the status lamp: DAQ state and where sweep data comes from."""
        if SIMULATION:
            daq = "simulation mode, no DAQ"
        elif self.daq_task is not None:
            daq = f"{DAQ_DEVICE}/ai0:2 at {SAMPLE_RATE} Hz"
        else:
            daq = f"{DAQ_DEVICE} not connected"
        return f"{daq} · sweeps {'replay simulation files' if self.replays_sweeps else 'read the DAQ'}"

    def disconnect_daq(self, quiet: bool = False) -> None:
        """Stop and close the DAQ task.  Safe to call more than once; the
        task is always closed even if stopping it fails."""
        self.is_connected = False
        task, self.daq_task = self.daq_task, None
        if task is not None:
            try:
                task.stop()
            except nidaqmx.errors.Error:
                pass
            finally:
                try:
                    task.close()
                except nidaqmx.errors.Error as e:
                    print(f"[Hardware] DAQ task close failed: {e}")
        if not quiet:
            print("[Hardware] Disconnected from Test Stand.")

    # ------------------------------------------------------------------
    # Sensor reads
    # ------------------------------------------------------------------

    def read_voltages(self) -> np.ndarray:
        """
        Read the most recent SAMPLES_PER_READ samples (see connect_daq) from
        all three aliased channels (Position, Flow, Pressure) and return
        per-channel mean voltages.

        Returns:
            np.ndarray shape (3,): [position_V, flow_V, pressure_V]
            Zeros if the DAQ task is unavailable.  NaN for every channel when
            there is no reading yet (task just started) or the read failed —
            callers then keep their last value instead of showing zeros.

          • task.read() returns a list-of-lists for multi-channel tasks.
          • Reshape to (channels, samples) when ndim == 1 (single-sample edge case).
          • Average across the sample dimension for noise reduction.
        """
        if self.daq_task is None:
            return np.zeros(NUM_AI_CHANNELS)

        no_reading = np.full(NUM_AI_CHANNELS, np.nan)
        try:
            # A read takes the newest SAMPLES_PER_READ samples (see connect_daq).
            # Just after the task starts or restarts fewer than that exist, and
            # the read would reach before sample 0 (DAQmx error -200277).
            if self.daq_task.in_stream.total_samp_per_chan_acquired < SAMPLES_PER_READ:
                return no_reading
            data = self.daq_task.read(number_of_samples_per_channel=SAMPLES_PER_READ)
        except nidaqmx.DaqError as e:
            # Restart so a task left unable to read recovers on the next poll
            # instead of staying broken for the rest of the run.
            print(f"[Hardware] DAQ read failed, restarting task: {e}")
            try:
                self.daq_task.stop()
                self.daq_task.start()
            except nidaqmx.DaqError:
                pass
            return no_reading

        arr = np.array(data)                  # shape: (3, SAMPLES_PER_READ)

        if arr.ndim == 1:                     # safety: single-sample edge case
            arr = arr.reshape(NUM_AI_CHANNELS, SAMPLES_PER_READ)

        return arr.mean(axis=1)               # (3,)  one mean voltage per channel

    def read_all_channels(self) -> Tuple[float, float, float]:
        """Return the mean voltages for all channels: (position, flow, pressure)."""
        v = self.read_voltages()
        return float(v[_CH_POSITION]), float(v[_CH_FLOW]), float(v[_CH_PRESSURE])

    # ------------------------------------------------------------------
    # Valve / actuator control
    # ------------------------------------------------------------------

    def _build_profile(
        self,
        ramp_start: float,
        null_upper: float,
        null_lower: float,
        ramp_end: float,
        rate_far: float,
        rate_close: float,
        mode: str = "increasing",
        dt: float = 0.015,
    ) -> np.ndarray:
        """Generate a position profile with varying sweep rates for the actuator."""
        values = [ramp_start]
        current = ramp_start

        def step(target: float, rate: float):
            nonlocal current
            diff = target - current
            if abs(diff) < 1e-6:
                return
            direction = np.sign(diff)
            num_steps = int(np.ceil(abs(diff) / (rate * dt)))
            if num_steps > 0:
                step_vals = current + direction * rate * dt * np.arange(1, num_steps + 1)
                step_vals[-1] = target
                values.extend(step_vals.tolist())
                current = target

        if mode.lower() == "increasing":
            step(null_lower, rate_far)
            step(null_upper, rate_close)
            step(ramp_end, rate_far)
        elif mode.lower() == "decreasing":
            step(null_upper, rate_far)
            step(null_lower, rate_close)
            step(ramp_end, rate_far)

        return np.array(values)

    def sweep_profile(self, mode: str) -> Tuple[np.ndarray, np.ndarray]:
        """(time s, target spool position) of the live sweep for *mode*:
        the lap tests ramp at LAP_RATE_FAR to the null band (±LAP_NULL_BAND),
        cross it at LAP_RATE_CLOSE and ramp at LAP_RATE_FAR to the end; the
        others are a linear STROKE → −STROKE sweep of SWEEP_STEPS steps.
        Times are nominal (one step per LAP_PROFILE_DT or SWEEP_STEP_DELAY):
        the live loop does not pace itself yet."""
        if mode in ("3way-C1", "3way-C2", "4wayLap"):
            targets = self._build_profile(
                STROKE, LAP_NULL_BAND, -LAP_NULL_BAND, -STROKE,
                LAP_RATE_FAR, LAP_RATE_CLOSE, "decreasing", LAP_PROFILE_DT
            )
            step = LAP_PROFILE_DT
        else:
            targets = np.linspace(STROKE, -STROKE, SWEEP_STEPS + 1)
            step = SWEEP_STEP_DELAY
        return np.arange(len(targets)) * step, targets

    def set_valve_mode(self, mode: str) -> None:
        """Configure test stand valves/solenoids for the requested test mode."""
        print(f"[Hardware] Setting valve configuration to: {mode}")
        # Replace with actual I/O writes (e.g., NI-DAQ digital output, PLC register)
        time.sleep(0.05)

    # ------------------------------------------------------------------
    # Sweep
    # ------------------------------------------------------------------

    def sweep_spool(
        self,
        test_id: int,
        mode: str,
        data_queue: queue.Queue,
        abort_event: threading.Event,
        sim_file: Optional[str] = None,
    ) -> threading.Thread:
        """
        Perform a full stroke sweep on a background thread.

        When SIMULATE_SWEEPS is True (or no DAQ task is connected), replays
        (X, Y) samples from the corresponding CSV in FG Sim Files/.
        Otherwise reads live channels via read_all_channels() and pushes
        (test_id, x, y, flow, pressure) tuples to data_queue.
        """
        def _sweep_task() -> None:
            self.set_valve_mode(mode)

            if self.replays_sweeps:
                csv_rel = sim_file or (TEST_SEQUENCE[test_id].sim_file if test_id in TEST_SEQUENCE else None)
                if csv_rel is None:
                    print(f"[Hardware] No simulation CSV configured for test_id={test_id} ({mode}).")
                    return
                try:
                    samples = _load_sim_csv(csv_rel)
                except OSError as exc:
                    print(f"[Hardware] Failed to load simulation CSV ({csv_rel}): {exc}")
                    return

                print(f"[Hardware] Replaying simulation CSV ({csv_rel}) for {mode} ({len(samples)} pts)...")
                for x, y in samples:
                    if abort_event.is_set():
                        break
                    # The CSV holds only the plotted channel; the other is
                    # unknown (NaN), so the readouts keep its last value.
                    if mode in ("PG", "NoLoad"):
                        pressure, flow = y, float("nan")
                    else:
                        flow, pressure = y, float("nan")
                    data_queue.put((test_id, float(x), float(y), float(flow), float(pressure)))
                    time.sleep(SIM_CSV_STEP_DELAY)
                print(f"[Hardware] Sweep for {mode} complete.")
                return

            print(f"[Hardware] Starting sweep for {mode}...")

            _times, targets = self.sweep_profile(mode)

            for target_x in targets:
                if abort_event.is_set():
                    break

                # --- REPLACE BELOW: command motion controller to target position ---
                # motion_controller.move_to(target_x)
                # time.sleep(SWEEP_STEP_DELAY)   # wait for settle

                x, flow, pressure = self.read_all_channels()
                if mode in ("PG", "NoLoad"):
                    y = pressure                        # ai2 — pressure transducer
                else:
                    y = flow                            # ai1 — flow meter

                data_queue.put((test_id, float(x), float(y), float(flow), float(pressure)))

            print(f"[Hardware] Sweep for {mode} complete.")

        thread = threading.Thread(target=_sweep_task, daemon=True)
        thread.start()
        return thread
