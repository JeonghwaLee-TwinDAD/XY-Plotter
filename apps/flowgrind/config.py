"""
apps/flowgrind/config.py
------------------------
Flow Grind's settings, loaded from config.yaml in this folder.

Each class below is one section of config.yaml, with the same setting names,
so ``limits.leakage_max`` in the YAML is ``config.limits.leakage_max`` here:

    from .config import config
    config.limits.leakage_max

This module holds no values, only each setting's name and type.  config.yaml
is required: a missing file, a missing or unknown key, or a value of the
wrong kind stops the app at import with a list of every problem.  See
config.yaml for what each setting means.

To add a setting, add its key to config.yaml and one line to its class.

FLOW_GRIND_CONFIG names another file to load (e.g. a copy while developing);
FLOW_GRIND_DATALOG_PATH overrides logging.datalog_path.
"""

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Dict, List, Tuple

from xyplotter.config import (
    Band,
    Daq,
    PosFloat,
    PosInt,
    TestIds,
    TestSequence,
    XYScale,
    check_ids_exist,
    check_known,
    dump_config,
    editable_path,
    load_config,
    parse_config,
)

APP_DIR = Path(__file__).resolve().parent
CONFIG_ENV = "FLOW_GRIND_CONFIG"
DATALOG_ENV = "FLOW_GRIND_DATALOG_PATH"

# Test modes the code knows how to run and analyse (FlowGrind.analyse).
KNOWN_MODES: Tuple[str, ...] = ("3way-C1", "3way-C2", "4wayLap", "NoLoad", "PG", "Leak")


# ---------------------------------------------------------------------------
# The sections of config.yaml
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Hardware:
    simulation: bool
    simulate_sweeps: bool
    supply_pressure: PosFloat           # psi
    stroke: PosFloat                    # sweep half-range; x half-range of the plot
    flow_limit: PosFloat                # gpm
    scale_factor: XYScale               # {"X": counts → in, "Y": Hz → gpm}


@dataclass(frozen=True)
class Sweep:
    sweep_steps: PosInt
    sweep_step_delay: PosFloat          # s
    lap_profile_dt: PosFloat            # s
    lap_null_band: PosFloat
    lap_rate_far: PosFloat
    lap_rate_close: PosFloat
    sim_replay_speed: PosFloat          # × the live sweep's clock


@dataclass(frozen=True)
class Part:
    part_number: str
    test_stand_number: str
    auto_serial_number: bool


@dataclass(frozen=True)
class Display:
    autoscale: bool
    leak_display_zero: bool
    lap_display_shift: bool


@dataclass(frozen=True)
class Logging:
    datalog_path: str                   # FLOW_GRIND_DATALOG_PATH overrides it
    results_file_name: str
    datalog_ids: TestIds                # raw log column order


@dataclass(frozen=True)
class Limits:
    lap_condition: float
    overlap_condition: float
    lab_displacement_max: float
    lab_displacement_min: float
    no_load_drift_max: float
    no_load_drift_min: float
    leakage_max: float
    pressure_gain_min: float
    pressure_gain_x_scale: float
    neutral_pressure_max: float
    neutral_pressure_min: float
    supply_pressure_tolerance: float


@dataclass(frozen=True)
class Lap:                              # see CLAUDE.md "Domain reference" for the chart method
    lap_fit_band: Band
    lap_step_window: PosFloat
    lap_step_min_points: PosInt


@dataclass(frozen=True)
class Tests:
    test_sequence: TestSequence         # test_id -> TestStep
    window_1_ids: TestIds               # "3-Way Lap" selector group
    window_2_ids: TestIds               # "All Sequence" selector group


@dataclass(frozen=True)
class Config:
    """config.yaml: one field per section, in file order."""
    hardware: Hardware
    daq: Daq                            # the framework's DAQ section
    sweep: Sweep
    part: Part
    display: Display
    logging: Logging
    limits: Limits
    lap: Lap
    tests: Tests

    @property
    def datalog_id_names(self) -> Dict[int, str]:
        """test_id -> mode, in logging.datalog_ids order (the raw log's columns)."""
        return {tid: self.tests.test_sequence[tid].mode for tid in self.logging.datalog_ids}


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def _check_tests(cfg: Config) -> List[str]:
    """Modes the code knows; groups and datalog order name existing tests."""
    return (check_known(cfg, "tests.test_sequence", KNOWN_MODES)
            + check_ids_exist(cfg, "tests.test_sequence",
                              ("logging.datalog_ids", "tests.window_1_ids", "tests.window_2_ids")))


def parse_yaml_config(text: str):
    """(Config or None, errors) for config YAML *text*, without applying it;
    used by the settings editor before it saves."""
    return parse_config(text, Config, (_check_tests,))


def editable_config_path() -> Path:
    """The config.yaml the settings editor writes."""
    return editable_path(Path(CONFIG_PATH))


def default_yaml_text() -> str:
    """Config YAML holding the loaded values, for a new config.yaml."""
    return dump_config(config)


def _load() -> Tuple[Config, str]:
    cfg, path = load_config(Config, APP_DIR, CONFIG_ENV, (_check_tests,))
    log_dir = os.environ.get(DATALOG_ENV, cfg.logging.datalog_path)
    return replace(cfg, logging=replace(cfg.logging, datalog_path=log_dir)), str(path)


config, CONFIG_PATH = _load()           # the settings, and the config.yaml they came from
