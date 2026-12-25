"""
apps/flowgrind/config.py
------------------------
Flow Grind's settings, loaded from config.yaml in this folder.

This module holds no values: it declares each setting's name and kind
(SCHEMA, the framework's DAQ section plus Flow Grind's own), loads
config.yaml with xyplotter.config and sets the module constants the rest of
the app imports (``from apps.flowgrind.config import STROKE``).  config.yaml
is required: a missing file, a missing or unknown key, or a value of the
wrong kind stops the app at import with a list of every problem.

FLOW_GRIND_CONFIG names another file to load (e.g. a copy while developing);
FLOW_GRIND_DATALOG_PATH overrides logging.datalog_path.
"""

import os
from pathlib import Path
from typing import Dict, List, Tuple

from xyplotter.config import (
    DAQ_SECTION,
    Schema,
    TestStep,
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

TestConfig = TestStep               # one test of TEST_SEQUENCE

# ---------------------------------------------------------------------------
# The settings (set from config.yaml at import; see config.yaml for what each
# one means).  Annotations only: the values come from YAML.
# ---------------------------------------------------------------------------
# hardware
SIMULATION: bool
SIMULATE_SWEEPS: bool
SUPPLY_PRESSURE: float              # psi
STROKE: float                       # sweep half-range; x half-range of the plot
FLOW_LIMIT: float                   # gpm
SCALE_FACTOR: Dict[str, float]      # {"X": counts → in, "Y": Hz → gpm}
# daq (framework section)
DAQ_DEVICE: str
SAMPLE_RATE: int                    # Hz
SAMPLES_PER_READ: int
# sweep
SWEEP_STEPS: int
SWEEP_STEP_DELAY: float             # s
LAP_PROFILE_DT: float               # s
LAP_NULL_BAND: float
LAP_RATE_FAR: float
LAP_RATE_CLOSE: float
SIM_CSV_STEP_DELAY: float           # s
# part
PART_NUMBER: str
TEST_STAND_NUMBER: str
AUTO_SERIAL_NUMBER: bool
# display
AUTOSCALE: bool
LEAK_DISPLAY_ZERO: bool
LAP_DISPLAY_SHIFT: bool
# logging
DATALOG_PATH: str                   # FLOW_GRIND_DATALOG_PATH overrides it
RESULTS_FILE_NAME: str
DATALOG_IDS: Tuple[int, ...]
# limits
LAP_CONDITION: float
OVERLAP_CONDITION: float
LAB_DISPLACEMENT_MAX: float
LAB_DISPLACEMENT_MIN: float
NO_LOAD_DRIFT_MAX: float
NO_LOAD_DRIFT_MIN: float
LEAKAGE_MAX: float
PRESSURE_GAIN_MIN: float
PRESSURE_GAIN_X_SCALE: float
NEUTRAL_PRESSURE_MAX: float
NEUTRAL_PRESSURE_MIN: float
SUPPLY_PRESSURE_TOLERANCE: float
# lap (see CLAUDE.md "Domain reference" for the chart method)
LAP_FIT_BAND: Tuple[float, float]
LAP_STEP_WINDOW: float
LAP_STEP_MIN_POINTS: int
# tests
TEST_SEQUENCE: Dict[int, TestStep]
WINDOW_1_IDS: Tuple[int, ...]       # "3-Way Lap" selector group
WINDOW_2_IDS: Tuple[int, ...]       # "All Sequence" selector group
# derived
DATALOG_ID_NAMES: Dict[int, str]    # test_id -> mode, in DATALOG_IDS order
CONFIG_PATH: str                    # the config.yaml that was loaded

# Test modes the code knows how to run and analyse (FlowGrindProgram.analyse).
KNOWN_MODES: Tuple[str, ...] = ("3way-C1", "3way-C2", "4wayLap", "NoLoad", "PG", "Leak")

SCHEMA: Schema = {
    "hardware": {"SIMULATION": "bool", "SIMULATE_SWEEPS": "bool",
                 "SUPPLY_PRESSURE": "pos_float", "STROKE": "pos_float",
                 "FLOW_LIMIT": "pos_float", "SCALE_FACTOR": "xy_scale"},
    **DAQ_SECTION,
    "sweep":    {"SWEEP_STEPS": "pos_int", "SWEEP_STEP_DELAY": "pos_float",
                 "LAP_PROFILE_DT": "pos_float", "LAP_NULL_BAND": "pos_float",
                 "LAP_RATE_FAR": "pos_float", "LAP_RATE_CLOSE": "pos_float",
                 "SIM_CSV_STEP_DELAY": "pos_float"},
    "part":     {"PART_NUMBER": "str", "TEST_STAND_NUMBER": "str", "AUTO_SERIAL_NUMBER": "bool"},
    "display":  {"AUTOSCALE": "bool", "LEAK_DISPLAY_ZERO": "bool", "LAP_DISPLAY_SHIFT": "bool"},
    "logging":  {"DATALOG_PATH": "str", "RESULTS_FILE_NAME": "str", "DATALOG_IDS": "ids"},
    "limits":   {"LAP_CONDITION": "float", "OVERLAP_CONDITION": "float",
                 "LAB_DISPLACEMENT_MAX": "float", "LAB_DISPLACEMENT_MIN": "float",
                 "NO_LOAD_DRIFT_MAX": "float", "NO_LOAD_DRIFT_MIN": "float",
                 "LEAKAGE_MAX": "float", "PRESSURE_GAIN_MIN": "float",
                 "PRESSURE_GAIN_X_SCALE": "float", "NEUTRAL_PRESSURE_MAX": "float",
                 "NEUTRAL_PRESSURE_MIN": "float", "SUPPLY_PRESSURE_TOLERANCE": "float"},
    "lap":      {"LAP_FIT_BAND": "band", "LAP_STEP_WINDOW": "pos_float",
                 "LAP_STEP_MIN_POINTS": "pos_int"},
    "tests":    {"TEST_SEQUENCE": "tests", "WINDOW_1_IDS": "ids", "WINDOW_2_IDS": "ids"},
}


def _check_tests(values: Dict[str, object]) -> List[str]:
    """Modes the code knows; groups and datalog order name existing tests."""
    return (check_known(values, "TEST_SEQUENCE", "tests", KNOWN_MODES)
            + check_ids_exist(values, "TEST_SEQUENCE", (("logging", "DATALOG_IDS"),
                                                        ("tests", "WINDOW_1_IDS"),
                                                        ("tests", "WINDOW_2_IDS"))))


def parse_yaml_config(text: str):
    """(values, errors) for config YAML *text*, without applying it; used by
    the settings editor before it saves."""
    return parse_config(text, SCHEMA, (_check_tests,))


def editable_config_path() -> Path:
    """The config.yaml the settings editor writes."""
    return editable_path(Path(CONFIG_PATH))


def default_yaml_text() -> str:
    """Config YAML holding the loaded values, for a new config.yaml."""
    return dump_config(globals(), SCHEMA)


def _load() -> None:
    global CONFIG_PATH, DATALOG_PATH, DATALOG_ID_NAMES
    values, path = load_config(SCHEMA, APP_DIR, CONFIG_ENV, (_check_tests,))
    globals().update(values)
    CONFIG_PATH = str(path)
    DATALOG_PATH = os.environ.get(DATALOG_ENV, DATALOG_PATH)
    DATALOG_ID_NAMES = {k: TEST_SEQUENCE[k].mode for k in DATALOG_IDS}


_load()
