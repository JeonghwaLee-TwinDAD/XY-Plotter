"""
analysis.py
-----------
Pure analysis functions for each Flow Grind test mode.

All functions operate on raw numpy arrays and return structured result
dataclasses.  No matplotlib, no hardware, no global state — these are
straightforward to unit-test in isolation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional

import numpy as np
from matplotlib.path import Path
from scipy.interpolate import interp1d

from .config import config


# ---------------------------------------------------------------------------
# Shared result base
# ---------------------------------------------------------------------------

@dataclass
class AnalysisResult:
    """Common fields every analysis result carries."""
    summary_text: str = ""          # human-readable one-liner for the info box
    passed: Optional[bool] = None   # True / False / None (no single judgement)


# ---------------------------------------------------------------------------
# Lap analysis (3-way and 4-way)
# ---------------------------------------------------------------------------

@dataclass
class LapRegression:
    """Linear-regression fit and x-intercept for one flow direction."""
    masked_xy:  np.ndarray          # points inside the ROI polygon, shape (N, 2)
    slope:      float
    intercept:  float
    x_intercept_raw:   float        # where the line meets the reference flow level (unscaled)
    x_intercept_inch:  float        # scaled to inches


@dataclass
class LapResult(AnalysisResult):
    up:   Optional[LapRegression] = None
    down: Optional[LapRegression] = None


def _lap_roi_polygon(sign: float, level: float = 0.0) -> Path:
    """Return the flow-axis ROI polygon for the lap.lap_fit_band fraction of
    hardware.flow_limit above (sign=+1) or below (sign=-1) the flow *level*."""
    near, far = config.lap.lap_fit_band
    lo = level + sign * config.hardware.flow_limit * near
    hi = level + sign * config.hardware.flow_limit * far
    if sign < 0:
        lo, hi = hi, lo       # ensure lo < hi regardless of sign
    verts = np.array([
        [-config.hardware.stroke, lo],
        [ config.hardware.stroke, lo],
        [ config.hardware.stroke, hi],
        [-config.hardware.stroke, hi],
    ])
    return Path(verts)


def _fit_regression(pts: np.ndarray, level: float = 0.0) -> Optional[LapRegression]:
    """Fit a line to pts[:,0] vs pts[:,1] and find where it meets flow *level*."""
    if len(pts) < 2:
        return None
    m, b = np.polyfit(pts[:, 0], pts[:, 1], 1)
    if m == 0:
        return None
    x_int_raw  = (level - b) / m
    x_int_inch = x_int_raw * config.hardware.scale_factor["X"]
    return LapRegression(
        masked_xy=pts,
        slope=m,
        intercept=b,
        x_intercept_raw=x_int_raw,
        x_intercept_inch=x_int_inch,
    )


def _fit_band(data_xy: np.ndarray, sign: float, level: float = 0.0) -> Optional[LapRegression]:
    """Fit the points in the band above (sign=+1) / below (sign=-1) flow
    *level* and find where the line meets that level."""
    return _fit_regression(data_xy[_lap_roi_polygon(sign, level).contains_points(data_xy)], level)


def analyse_lap(data_xy: np.ndarray) -> LapResult:
    """
    Compute lap regression for upper and lower flow bands.

    Args:
        data_xy: (N, 2) array of (x_encoder, y_flow) measurements.

    Returns:
        LapResult with optional ``up`` and ``down`` LapRegression objects.
    """
    return LapResult(up=_fit_band(data_xy, +1), down=_fit_band(data_xy, -1))


def lap_step_flow(
    data_xy: np.ndarray,
    window: float = config.lap.lap_step_window,
    min_points: int = config.lap.lap_step_min_points,
) -> Optional[float]:
    """
    Flow of a lap sweep's flat (lapped) step.

    Returns the median flow of samples with ``|x| <= window``, or None when
    fewer than *min_points* samples fall inside the window.
    """
    near_null = np.abs(data_xy[:, 0]) <= window
    if np.count_nonzero(near_null) < min_points:
        return None
    return float(np.median(data_xy[near_null, 1]))


# ---------------------------------------------------------------------------
# 3-way lap, read the chart way (one result per control port)
# ---------------------------------------------------------------------------
# As on the flow-grind X&Y recorder / DAQ charts (FG report HR70600008,
# Appendix A): draw a reference line through the curve's flat lapped step,
# a tangent along the sloped side above and below the step, and read the lap
# as the distance between the two tangents along the step line.  Signed as
# in US 5,333,112: positive-side edge minus negative-side edge, so > 0 is
# overlap and < 0 is underlap.

@dataclass
class StepLapResult(AnalysisResult):
    step_flow: Optional[float] = None       # flow of the flat step, gpm (the reference line)
    up:   Optional[LapRegression] = None    # tangent above the step; x_intercept_* = its edge on the step line
    down: Optional[LapRegression] = None    # tangent below the step
    x_pos_edge: float = 0.0                 # edge on the positive-displacement side (x units)
    x_neg_edge: float = 0.0                 # edge on the negative-displacement side (x units)
    lap_raw:  float = 0.0                   # x_pos_edge - x_neg_edge (x units); > 0 overlap

    @property
    def measured(self) -> bool:
        return self.up is not None and self.down is not None and self.step_flow is not None

    @property
    def lap_inch(self) -> float:
        return self.lap_raw * config.hardware.scale_factor["X"]

    @property
    def lap_text(self) -> str:
        """E.g. "0.0061 in O/L" (O/L = overlap, U/L = underlap)."""
        return f"{abs(self.lap_inch):.3g} in {'O/L' if self.lap_raw >= 0 else 'U/L'}"


def analyse_lap_at_step(
    data_xy: np.ndarray,
    window: float = config.lap.lap_step_window,
    min_points: int = config.lap.lap_step_min_points,
) -> StepLapResult:
    """
    Lap of one 3-way control port, read along the flat step (chart method).

    The step flow is the median flow within ``|x| <= window``.  Each tangent
    is a linear fit to the points in lap.lap_fit_band above / below the step,
    and its edge is where it meets the step line.
    """
    step = lap_step_flow(data_xy, window, min_points)
    if step is None:
        return StepLapResult(
            summary_text=f"no flat step within ±{window:g} of x = 0", passed=False,
        )

    up, down = _fit_band(data_xy, +1, step), _fit_band(data_xy, -1, step)
    if up is None or down is None:
        return StepLapResult(
            step_flow=step, up=up, down=down,
            summary_text="not enough points on a sloped side", passed=False,
        )

    # Rising curve (flow increases with x): the tangent above the step is the
    # positive-displacement edge.  Falling curve: the tangent below it is.
    rising = (up.slope + down.slope) > 0
    pos, neg = (up, down) if rising else (down, up)
    return StepLapResult(
        step_flow=step, up=up, down=down,
        x_pos_edge=pos.x_intercept_raw, x_neg_edge=neg.x_intercept_raw,
        lap_raw=pos.x_intercept_raw - neg.x_intercept_raw,
    )


def describe_step_lap(port: str, r: StepLapResult) -> str:
    """One results-box line, e.g. "C1 (AB) Lap: 0.0061 in O/L @ step -0.50 gpm"."""
    if not r.measured:
        return f"{port} Lap: not measured ({r.summary_text})"
    return f"{port} Lap: {r.lap_text} @ step {r.step_flow:+.2f} gpm"


def summarise_3way(results: Dict[str, Optional[StepLapResult]]) -> str:
    """Results-box text for all 3-way ports, in order: {port name: result,
    or None if that port's sweep has not run}."""
    lines = [
        f"Lap Condition: {config.limits.lap_condition:g} Overlap",
        f"X Scale: {config.hardware.scale_factor['X']:g} in/rev, Y Scale: {config.hardware.scale_factor['Y']:g} gpm/Hz",
    ]
    for port, r in results.items():
        lines.append(describe_step_lap(port, r) if r is not None else f"{port} Lap: not run")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 4-way lap summary
# ---------------------------------------------------------------------------

@dataclass
class FourWaySummary(AnalysisResult):
    distance: float = 0.0
    mid_x_raw: float = 0.0     # unscaled x for annotation placement


def summarise_4way(intercepts: Dict[str, float]) -> FourWaySummary:
    dist = abs(intercepts["2_up"] - intercepts["2_down"])
    passed = config.limits.lab_displacement_min <= dist <= config.limits.lab_displacement_max
    mid_x_raw = (
        (intercepts["2_up"] + intercepts["2_down"]) / 2
    ) / config.hardware.scale_factor["X"]

    text = f"Lap Distance: {config.limits.lap_condition} O/L @ {dist:.3g} in, {'PASS' if passed else 'FAIL'}"
    return FourWaySummary(
        summary_text=text, passed=passed,
        distance=dist, mid_x_raw=mid_x_raw,
    )


# ---------------------------------------------------------------------------
# No-Load Drift
# ---------------------------------------------------------------------------

@dataclass
class NoLoadResult(AnalysisResult):
    max_pressure: float = 0.0
    min_pressure: float = 0.0
    x_max: float = 0.0
    x_min: float = 0.0
    max_passed: bool = False
    min_passed: bool = False


def analyse_no_load(data_xy: np.ndarray, supply_pressure: float = config.hardware.supply_pressure) -> NoLoadResult:
    """
    Compute maximum and minimum no-load drift pressures over the stroke range.
    """
    valid = (data_xy[:, 0] >= -config.hardware.stroke) & (data_xy[:, 0] <= config.hardware.stroke)
    pts   = data_xy[valid] if valid.any() else data_xy

    if len(pts) == 0:
        return NoLoadResult(
            summary_text="No Load: FAIL (No valid data)", passed=False,
            max_passed=False, min_passed=False,
        )

    x, y = pts[:, 0], pts[:, 1]
    max_y = float(np.max(y))
    min_y = float(np.min(y))
    x_max = float(x[np.argmax(y)])
    x_min = float(x[np.argmin(y)])

    max_psi    = supply_pressure * 0.5 + max_y
    min_psi    = supply_pressure * 0.5 + min_y
    max_passed = max_psi <= config.limits.no_load_drift_max
    min_passed = min_psi >= config.limits.no_load_drift_min

    text = (
        f"Max. No Load: {int(max_psi)} psi, {'PASS' if max_passed else 'FAIL'}\n"
        f"Min. No Load: {int(min_psi)} psi, {'PASS' if min_passed else 'FAIL'}"
    )
    return NoLoadResult(
        summary_text=text, passed=max_passed and min_passed,
        max_pressure=max_psi, min_pressure=min_psi,
        x_max=x_max, x_min=x_min,
        max_passed=max_passed, min_passed=min_passed,
    )


# ---------------------------------------------------------------------------
# Pressure Gain
# ---------------------------------------------------------------------------

@dataclass
class PressureGainResult(AnalysisResult):
    slope_psi_per_thou: float = 0.0
    x_raw_lo: float = 0.0      # unscaled x for plot line start
    x_raw_hi: float = 0.0      # unscaled x for plot line end
    y_lo: float = 0.0
    y_hi: float = 0.0
    mid_x_raw: float = 0.0
    mid_y: float = 0.0


def analyse_pressure_gain(
    data_xy: np.ndarray,
    supply_pressure: float = config.hardware.supply_pressure,
) -> PressureGainResult:
    """
    Compute pressure gain slope between ±40 % of supply pressure.
    """
    if len(data_xy) < 2:
        return PressureGainResult(summary_text="PG Slope: FAIL (Not enough data)", passed=False)

    x, y = data_xy[:, 0], data_xy[:, 1]
    y_lo = -0.4 * supply_pressure
    y_hi =  0.4 * supply_pressure

    order       = np.argsort(y)
    x_s, y_s   = x[order], y[order]

    # Remove duplicate Y values to prevent interp1d ValueError
    y_s, unique_idx = np.unique(y_s, return_index=True)
    x_s = x_s[unique_idx]
    if len(y_s) < 2:
        return PressureGainResult(summary_text="PG Slope: FAIL (Not enough unique data)", passed=False)

    x_s_scaled  = x_s * config.limits.pressure_gain_x_scale

    interp_raw    = interp1d(y_s, x_s,        kind="linear", fill_value="extrapolate")
    interp_scaled = interp1d(y_s, x_s_scaled, kind="linear", fill_value="extrapolate")

    x_raw_lo = float(interp_raw(y_lo))
    x_raw_hi = float(interp_raw(y_hi))
    x_sc_lo  = float(interp_scaled(y_lo))
    x_sc_hi  = float(interp_scaled(y_hi))

    dx = x_sc_hi - x_sc_lo
    slope = (y_hi - y_lo) / dx if dx != 0 else 0.0
    passed = abs(slope) >= config.limits.pressure_gain_min

    text = (
        f"PG Slope: {abs(slope / 1000):.2g} psi/thou, "
        f"{'PASS' if passed else 'FAIL'}"
    )
    return PressureGainResult(
        summary_text=text, passed=passed,
        slope_psi_per_thou=slope / 1000,
        x_raw_lo=x_raw_lo, x_raw_hi=x_raw_hi,
        y_lo=y_lo, y_hi=y_hi,
        mid_x_raw=(x_raw_lo + x_raw_hi) / 2,
        mid_y=(y_lo + y_hi) / 2,
    )


# ---------------------------------------------------------------------------
# Leakage
# ---------------------------------------------------------------------------

@dataclass
class LeakageResult(AnalysisResult):
    max_leak: float = 0.0
    x_peak: float = 0.0
    y_peak: float = 0.0
    y_min:  float = 0.0        # lowest flow: the leakage reference level (see leak_baseline)


def _leak_points(data_xy: np.ndarray) -> np.ndarray:
    """Samples within the spool stroke, or all samples if none are."""
    in_stroke = (data_xy[:, 0] >= -config.hardware.stroke) & (data_xy[:, 0] <= config.hardware.stroke)
    return data_xy[in_stroke] if in_stroke.any() else data_xy


def leak_baseline(data_xy: Optional[np.ndarray]) -> Optional[float]:
    """Lowest flow of a leakage sweep within the stroke — the level the
    leakage (peak − lowest) is measured from.  None without data."""
    if data_xy is None or len(data_xy) == 0:
        return None
    return float(np.min(_leak_points(data_xy)[:, 1]))


def analyse_leakage(data_xy: np.ndarray) -> LeakageResult:
    """Compute peak-to-peak leakage flow over the spool stroke range."""
    pts = _leak_points(data_xy)

    if len(pts) == 0:
        return LeakageResult(summary_text="Max Leakage: FAIL (No valid data)", passed=False)

    x, y   = pts[:, 0], pts[:, 1]
    max_y  = float(np.max(y))
    min_y  = float(np.min(y))
    x_peak = float(x[np.argmax(y)])

    leak   = abs(max_y - min_y)
    passed = leak <= config.limits.leakage_max
    text   = f"Max Leakage: {leak:.2g} gpm, {'PASS' if passed else 'FAIL'}"

    return LeakageResult(
        summary_text=text, passed=passed,
        max_leak=leak, x_peak=x_peak, y_peak=max_y, y_min=min_y,
    )
