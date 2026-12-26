"""
apps/flowgrind/hardware.py
--------------------------
Flow Grind test-stand hardware: valve modes, the spool sweep, and the three
sensors, read through the framework's AnalogInput.

DAQ channel mapping — named aliases on daq.daq_device (config.yaml; set up in NI MAX)
-----------------------------------------------------------------------------------------------
  Position — ai0  (linear pot / encoder voltage → X axis)
  Flow     — ai1  (flow transducer voltage     → Y axis, flow tests)
  Pressure — ai2  (pressure transducer voltage → Y axis, PG/NoLoad tests)

Implements the xyplotter.plotter.Hardware protocol.  Sweep samples go on the
plot window's queue as (test_id, x, y, pressure, flow): pressure is the plot's
left-axis reading, flow its right-axis reading.
"""

import queue
import threading
import time
from typing import List, Optional, Tuple

import numpy as np

from xyplotter.daq import AnalogInput, load_xy_csv, resolve_resource

from .config import APP_DIR, config

# Channel aliases (name_to_assign_to_channel), added to the task in this
# order — index in the averaged read matches the add order below.
_CHANNELS = (("ai0", "Position"), ("ai1", "Flow"), ("ai2", "Pressure"))
_CH_POSITION, _CH_FLOW, _CH_PRESSURE = 0, 1, 2

_PRESSURE_MODES = ("PG", "NoLoad")              # their Y is pressure; the rest plot flow
_LAP_MODES = ("3way-C1", "3way-C2", "4wayLap")  # swept with the slow-through-null profile


def load_sim_csv(rel_path: str) -> List[Tuple[float, float]]:
    """(x, y) samples of a sim CSV named relative to apps/flowgrind/."""
    return load_xy_csv(resolve_resource(rel_path, APP_DIR))


def _build_profile(ramp_start: float, null_upper: float, null_lower: float, ramp_end: float,
                   rate_far: float, rate_close: float, mode: str = "increasing",
                   dt: float = 0.015) -> np.ndarray:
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


def sweep_profile(mode: str) -> Tuple[np.ndarray, np.ndarray]:
    """(time s, target spool position) of the live sweep for *mode*: the lap
    tests ramp at sweep.lap_rate_far to the null band (±sweep.lap_null_band),
    cross it at sweep.lap_rate_close and ramp at sweep.lap_rate_far to the end;
    the others are a linear hardware.stroke → −hardware.stroke sweep of
    sweep.sweep_steps steps, one per sweep.sweep_step_delay.  This is the
    one clock of a test: the live sweep keeps to it, and replayed sweeps and
    the measured progress are timed from it."""
    if mode in _LAP_MODES:
        targets = _build_profile(
            config.hardware.stroke, config.sweep.lap_null_band,
            -config.sweep.lap_null_band, -config.hardware.stroke,
            config.sweep.lap_rate_far, config.sweep.lap_rate_close, "decreasing", config.sweep.lap_profile_dt
        )
        step = config.sweep.lap_profile_dt
    else:
        targets = np.linspace(config.hardware.stroke, -config.hardware.stroke, config.sweep.sweep_steps + 1)
        step = config.sweep.sweep_step_delay
    return np.arange(len(targets)) * step, targets


def profile_times(xs: np.ndarray, mode: str) -> np.ndarray:
    """The time at which *mode*'s live sweep reaches each spool position in
    *xs*.  Positions past the profile's ends continue at its end speeds (so
    times before the start are negative), and the times never go back, so a
    noisy recording replays in order."""
    t, x = sweep_profile(mode)          # x falls from +stroke to −stroke
    xs = np.asarray(xs, dtype=float)
    times = np.interp(xs, x[::-1], t[::-1])
    if len(t) > 1:
        rate_start = (x[0] - x[1]) / (t[1] - t[0])
        rate_end = (x[-2] - x[-1]) / (t[-1] - t[-2])
        times = np.where(xs > x[0], t[0] - (xs - x[0]) / rate_start, times)
        times = np.where(xs < x[-1], t[-1] + (x[-1] - xs) / rate_end, times)
    return np.maximum.accumulate(times) if len(times) else times


def sim_replay_profile(rel_path: str, mode: str) -> Tuple[np.ndarray, np.ndarray]:
    """(time s, spool position) of a simulation CSV as start_sweep replays
    it: each sample at the time the live sweep for *mode* reaches its
    position (profile_times).  These are the live sweep's times; the replay
    runs sweep.sim_replay_speed times faster than them."""
    xs = np.array([x for x, _y in load_sim_csv(rel_path)], dtype=float)
    return profile_times(xs, mode), xs


def _keep_to(clock_start: float, t: float, abort_event: threading.Event) -> bool:
    """Wait until *t* s after *clock_start* (perf_counter).  False if the
    sweep was stopped meanwhile."""
    wait = t - (time.perf_counter() - clock_start)
    return not (abort_event.wait(wait) if wait > 0 else abort_event.is_set())


class HardwareInterface:
    """The Flow Grind stand: DAQ (Position, Flow, Pressure), valves, sweep."""

    def __init__(self) -> None:
        self.daq = AnalogInput(config.daq.daq_device, _CHANNELS, config.daq.sample_rate, config.daq.samples_per_read,
                               task_name="FlowGrindDAQ")

    # ------------------------------------------------------------------
    # Connection lifecycle (Hardware protocol)
    # ------------------------------------------------------------------

    def connect(self) -> None:
        """Start the DAQ task, unless hardware.simulation is on."""
        if config.hardware.simulation:
            print("[Hardware] Running in SIMULATION mode.")
            return
        if self.daq.connect():
            print("[Hardware] Connected to Test Stand DAQ/PLC.")

    def disconnect(self, quiet: bool = False) -> None:
        """Stop and close the DAQ task.  Safe to call more than once."""
        self.daq.disconnect(quiet=True)
        if not quiet:
            print("[Hardware] Disconnected from Test Stand.")

    @property
    def is_connected(self) -> bool:
        """True when the DAQ task runs (live idle readings are available)."""
        return self.daq.connected

    @property
    def replays_sweeps(self) -> bool:
        """True when test sweeps replay the sim CSVs instead of reading the
        DAQ: hardware.simulate_sweeps is on, or no DAQ task is connected."""
        return config.hardware.simulate_sweeps or not self.daq.connected

    def status_detail(self) -> str:
        """One line for the status lamp: DAQ state and where sweep data comes from."""
        if config.hardware.simulation:
            daq = "simulation mode, no DAQ"
        elif self.daq.connected:
            daq = f"{self.daq.lines} at {config.daq.sample_rate} Hz"
        else:
            daq = f"{config.daq.daq_device} not connected"
        return f"{daq} · sweeps {'replay simulation files' if self.replays_sweeps else 'read the DAQ'}"

    # ------------------------------------------------------------------
    # Sensor reads
    # ------------------------------------------------------------------

    def read_all_channels(self) -> Tuple[float, float, float]:
        """Mean voltages (position, flow, pressure); see AnalogInput.read_means
        for zeros (no task) and NaN (no reading yet)."""
        v = self.daq.read_means()
        return float(v[_CH_POSITION]), float(v[_CH_FLOW]), float(v[_CH_PRESSURE])

    def read_idle(self) -> Tuple[float, float, float]:
        """(x, left, right) for the window's idle readouts: position,
        pressure, flow (Hardware protocol)."""
        x, flow, pressure = self.read_all_channels()
        return x, pressure, flow

    # ------------------------------------------------------------------
    # Valve / actuator control
    # ------------------------------------------------------------------

    def sweep_profile(self, mode: str) -> Tuple[np.ndarray, np.ndarray]:
        """(time s, target spool position) of the live sweep; see the
        module's sweep_profile."""
        return sweep_profile(mode)

    def set_valve_mode(self, mode: str) -> None:
        """Configure test stand valves/solenoids for the requested test mode."""
        print(f"[Hardware] Setting valve configuration to: {mode}")
        # Replace with actual I/O writes (e.g., NI-DAQ digital output, PLC register)
        time.sleep(0.05)

    # ------------------------------------------------------------------
    # Sweep (Hardware protocol)
    # ------------------------------------------------------------------

    def start_sweep(
        self,
        test_id: int,
        mode: str,
        data_queue: queue.Queue,
        abort_event: threading.Event,
        sim_file: Optional[str] = None,
    ) -> threading.Thread:
        """
        Perform a full stroke sweep on a background thread.

        When the sweeps are replayed (replays_sweeps), the test's sim CSV is
        replayed, each sample at its live-sweep time (sim_replay_profile)
        divided by sweep.sim_replay_speed; otherwise the live channels are
        read at each profile step, at that step's time.  Either way the
        sweep keeps to the live sweep's clock, and (test_id, x, y, pressure,
        flow) tuples go to data_queue.
        """
        def _sweep_task() -> None:
            self.set_valve_mode(mode)

            if self.replays_sweeps:
                step = config.tests.test_sequence.get(test_id)
                csv_rel = sim_file or (step.sim_file if step else None)
                if csv_rel is None:
                    print(f"[Hardware] No simulation CSV configured for test_id={test_id} ({mode}).")
                    return
                try:
                    samples = load_sim_csv(csv_rel)
                except OSError as exc:
                    print(f"[Hardware] Failed to load simulation CSV ({csv_rel}): {exc}")
                    return

                times = profile_times([x for x, _y in samples], mode)
                speed = config.sweep.sim_replay_speed
                print(f"[Hardware] Replaying simulation CSV ({csv_rel}) for {mode} "
                      f"({len(samples)} pts, {(times[-1] - times[0]) / speed:.1f} s)...")
                clock = time.perf_counter()
                for (x, y), t in zip(samples, times):
                    if not _keep_to(clock, (t - times[0]) / speed, abort_event):
                        break
                    # The CSV holds only the plotted channel; the other is
                    # unknown (NaN), so the readouts keep its last value.
                    if mode in _PRESSURE_MODES:
                        pressure, flow = y, float("nan")
                    else:
                        flow, pressure = y, float("nan")
                    data_queue.put((test_id, float(x), float(y), float(pressure), float(flow)))
                print(f"[Hardware] Sweep for {mode} complete.")
                return

            print(f"[Hardware] Starting sweep for {mode}...")
            times, targets = sweep_profile(mode)
            clock = time.perf_counter()

            for t, target_x in zip(times, targets):
                if not _keep_to(clock, t, abort_event):     # each step at its profile time
                    break

                # --- REPLACE BELOW: command motion controller to target position ---
                # motion_controller.move_to(target_x)

                x, flow, pressure = self.read_all_channels()
                y = pressure if mode in _PRESSURE_MODES else flow   # ai2 pressure / ai1 flow
                data_queue.put((test_id, float(x), float(y), float(pressure), float(flow)))

            print(f"[Hardware] Sweep for {mode} complete.")

        thread = threading.Thread(target=_sweep_task, daemon=True)
        thread.start()
        return thread
