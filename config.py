"""
config.py
---------
Configuration for the Flow Grind test system, loaded from config.yaml.

Every setting lives in config.yaml (hardware, DAQ, sweep, part identity,
display, logging, limits, lap fits and the test sequence); this module has
no values of its own.  It declares each setting's name and type (_SCHEMA),
finds config.yaml, checks it and sets the module constants the rest of the
app imports (``from config import STROKE``).  config.yaml is required: a
missing file, a missing or unknown key, or a value of the wrong type stops
the app at import with a list of every problem.
"""

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple


@dataclass
class TestConfig:
    """One test of the sequence (config.yaml tests.test_sequence)."""
    test_id:  int
    mode:     str     # must be one of KNOWN_MODES: the code dispatches on it
    title:    str     # window title while the test runs
    sim_file: str     # CSV replayed when sweeps are simulated
    label:    str     # short name, e.g. on the indicator cards


# ---------------------------------------------------------------------------
# The settings (set from config.yaml by _load_yaml_config; see config.yaml
# for what each one means).  Annotations only: the values come from YAML.
# ---------------------------------------------------------------------------
# hardware
SIMULATION: bool
SIMULATE_SWEEPS: bool
SUPPLY_PRESSURE: float              # psi
STROKE: float                       # sweep half-range; x half-range of the plot
FLOW_LIMIT: float                   # gpm
SCALE_FACTOR: Dict[str, float]      # {"X": counts → in, "Y": Hz → gpm}
# daq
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
TEST_SEQUENCE: Dict[int, TestConfig]
WINDOW_1_IDS: Tuple[int, ...]       # "3-Way Lap" selector group
WINDOW_2_IDS: Tuple[int, ...]       # "All Sequence" selector group
# derived
DATALOG_ID_NAMES: Dict[int, str]    # test_id -> mode, in DATALOG_IDS order

# Test modes the code knows how to run and analyse (TPI._analyse_and_annotate).
KNOWN_MODES: Tuple[str, ...] = ("3way-C1", "3way-C2", "4wayLap", "NoLoad", "PG", "Leak")

CONFIG_FILE_NAME = "config.yaml"
CONFIG_PATH: str                    # the config.yaml that was loaded


# ---------------------------------------------------------------------------
# Schema: YAML section → {constant name: kind}.  The YAML key is the name in
# lower case.  Kinds: bool, int, float, str (any value of that type);
# pos_int, pos_float (> 0); band (two numbers 0 ≤ low < high); scale ({X, Y}
# numbers); ids (list of test IDs); tests (the test sequence).
# ---------------------------------------------------------------------------
_SCHEMA: Dict[str, Dict[str, str]] = {
    "hardware": {"SIMULATION": "bool", "SIMULATE_SWEEPS": "bool",
                 "SUPPLY_PRESSURE": "pos_float", "STROKE": "pos_float",
                 "FLOW_LIMIT": "pos_float", "SCALE_FACTOR": "scale"},
    "daq":      {"DAQ_DEVICE": "str", "SAMPLE_RATE": "pos_int", "SAMPLES_PER_READ": "pos_int"},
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

_TEST_KEYS = ("id", "mode", "title", "sim_file", "label")


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_value(key: str, kind: str, value):
    """*value* checked and converted for *kind*; raises ValueError naming *key*."""
    def fail(expected: str):
        raise ValueError(f"{key}: expected {expected}, got {value!r}")

    if kind == "bool":
        return value if isinstance(value, bool) else fail("true or false")
    if kind in ("int", "pos_int"):
        if not (isinstance(value, int) and not isinstance(value, bool)):
            fail("a whole number")
        if kind == "pos_int" and value <= 0:
            fail("a whole number > 0")
        return value
    if kind in ("float", "pos_float"):
        if not _is_number(value):
            fail("a number")
        if kind == "pos_float" and value <= 0:
            fail("a number > 0")
        return float(value)
    if kind == "str":
        return value if isinstance(value, str) else fail("text")
    if kind == "band":
        if (isinstance(value, list) and len(value) == 2 and all(map(_is_number, value))
                and 0 <= value[0] < value[1]):
            return (float(value[0]), float(value[1]))
        fail("[low, high] with 0 <= low < high")
    if kind == "scale":
        if isinstance(value, dict) and set(value) == {"X", "Y"} and all(map(_is_number, value.values())):
            return {"X": float(value["X"]), "Y": float(value["Y"])}
        fail("{X: number, Y: number}")
    if kind == "ids":
        if isinstance(value, list) and value and all(
                isinstance(v, int) and not isinstance(v, bool) for v in value):
            if len(set(value)) != len(value):
                fail("test IDs without repeats")
            return tuple(value)
        fail("a list of test IDs")
    if kind == "tests":
        return _check_tests(key, value)
    raise AssertionError(f"unknown kind {kind!r}")


def _check_tests(key: str, value) -> Dict[int, TestConfig]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{key}: expected a list of tests ({', '.join(_TEST_KEYS)})")
    tests: Dict[int, TestConfig] = {}
    problems: List[str] = []
    for i, entry in enumerate(value):
        where = f"{key}[{i}]"
        if not isinstance(entry, dict) or set(entry) != set(_TEST_KEYS):
            problems.append(f"{where}: expected exactly the keys {', '.join(_TEST_KEYS)}")
            continue
        tid = entry["id"]
        if not (isinstance(tid, int) and not isinstance(tid, bool)) or tid < 0:
            problems.append(f"{where}.id: expected a whole number >= 0, got {tid!r}")
            continue
        if tid in tests:
            problems.append(f"{where}.id: {tid} is used twice")
            continue
        texts = [entry[k] for k in ("mode", "title", "sim_file", "label")]
        if not all(isinstance(t, str) and t for t in texts):
            problems.append(f"{where}: mode, title, sim_file and label must be non-empty text")
            continue
        if entry["mode"] not in KNOWN_MODES:
            problems.append(f"{where}.mode: {entry['mode']!r} is not one of {', '.join(KNOWN_MODES)}")
            continue
        tests[tid] = TestConfig(tid, *texts)
    if problems:
        raise ValueError("\n  ".join(problems))
    return tests


def parse_yaml_config(text: str) -> Tuple[Dict[str, object], List[str]]:
    """Check config YAML *text* without applying it.  Returns (values,
    errors): values maps constant name → checked value; errors lists every
    problem (empty when the text is a complete, valid config).  Also used
    by the settings dialog before it saves."""
    import yaml

    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        return {}, [f"YAML syntax: {exc}"]
    if not isinstance(data, dict):
        return {}, ["expected sections (hardware:, daq:, ...) at the top level"]

    values: Dict[str, object] = {}
    errors: List[str] = []
    for section in data:
        if section not in _SCHEMA:
            errors.append(f"unknown section '{section}'")
    for section, names in _SCHEMA.items():
        entries = data.get(section)
        if not isinstance(entries, dict):
            errors.append(f"missing section '{section}'" if entries is None
                          else f"section '{section}' must hold key: value pairs")
            continue
        wanted = {name.lower(): name for name in names}
        for key in entries:
            if str(key) not in wanted:
                errors.append(f"unknown key '{section}.{key}'")
        for key, name in wanted.items():
            if key not in entries:
                errors.append(f"missing key '{section}.{key}'")
                continue
            try:
                values[name] = _check_value(f"{section}.{key}", names[name], entries[key])
            except ValueError as exc:
                errors.extend(str(exc).split("\n  "))    # the test list reports several

    # Test IDs used elsewhere must exist in the sequence.
    tests = values.get("TEST_SEQUENCE")
    if isinstance(tests, dict):
        for section, name in (("logging", "DATALOG_IDS"), ("tests", "WINDOW_1_IDS"),
                              ("tests", "WINDOW_2_IDS")):
            unknown = [tid for tid in values.get(name, ()) if tid not in tests]
            if unknown:
                errors.append(f"{section}.{name.lower()}: test IDs {unknown} are not in tests.test_sequence")
    return values, errors


def _find_yaml_config() -> Path:
    """The config file to load: FLOW_GRIND_CONFIG, else config.yaml next to
    the exe, next to this file, or bundled in the exe."""
    env = os.environ.get("FLOW_GRIND_CONFIG")
    if env:
        path = Path(env)
        if not path.is_file():
            raise FileNotFoundError(f"FLOW_GRIND_CONFIG names a missing file: {env}")
        return path
    bases = []
    if getattr(sys, "frozen", False):
        bases.append(Path(sys.executable).resolve().parent)
    bases.append(Path(__file__).resolve().parent)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bases.append(Path(meipass))
    for base in bases:
        if (base / CONFIG_FILE_NAME).is_file():
            return base / CONFIG_FILE_NAME
    raise FileNotFoundError(
        f"{CONFIG_FILE_NAME} not found; looked in: " + ", ".join(str(b) for b in bases))


def editable_config_path() -> Path:
    """The YAML file the settings dialog edits: the one loaded at startup,
    or, if that is the copy bundled in the exe (unpacked anew on every
    start), config.yaml next to the exe."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass and Path(CONFIG_PATH).resolve().is_relative_to(Path(meipass).resolve()):
        return Path(sys.executable).resolve().parent / CONFIG_FILE_NAME
    return Path(CONFIG_PATH)


def default_yaml_text() -> str:
    """Config YAML holding the loaded values, for a new config.yaml."""
    import yaml

    def plain(value):
        if isinstance(value, tuple):
            return list(value)
        if isinstance(value, dict) and value and isinstance(next(iter(value.values())), TestConfig):
            return [{"id": t.test_id, "mode": t.mode, "title": t.title,
                     "sim_file": t.sim_file, "label": t.label} for t in value.values()]
        return value

    data = {section: {name.lower(): plain(globals()[name]) for name in names}
            for section, names in _SCHEMA.items()}
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def _load_yaml_config() -> None:
    """Load config.yaml into this module's constants; see config.yaml's header."""
    global CONFIG_PATH, DATALOG_PATH, DATALOG_ID_NAMES
    path = _find_yaml_config()
    values, errors = parse_yaml_config(path.read_text(encoding="utf-8"))
    if errors:
        raise ValueError(f"Invalid {path}:\n  " + "\n  ".join(errors))
    globals().update(values)
    CONFIG_PATH = str(path)
    DATALOG_PATH = os.environ.get("FLOW_GRIND_DATALOG_PATH", DATALOG_PATH)
    DATALOG_ID_NAMES = {k: TEST_SEQUENCE[k].mode for k in DATALOG_IDS}


_load_yaml_config()
