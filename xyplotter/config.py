"""
xyplotter/config.py
-------------------
Strict YAML configuration for XY-plotter applications.

An application describes its settings with a schema — YAML section →
{constant name: kind} — and loads one config.yaml with it.  Every key is
required: a missing file, a missing or unknown key or section, or a value
of the wrong kind is reported, all problems at once, so a typo can never
silently change a setting.  The YAML key is the constant's name in lower
case (section ``limits``, key ``leakage_max`` → ``LEAKAGE_MAX``).

Kinds:
  bool, int, float, str     any value of that type
  pos_int, pos_float        > 0
  band                      [low, high] with 0 <= low < high → (float, float)
  xy_scale                  {X: number, Y: number} → {"X": float, "Y": float}
  ids                       non-empty list of distinct test IDs → tuple
  tests                     the test sequence → {test_id: TestStep}

An application adds its own cross-checks (e.g. known test modes) as
functions ``check(values) -> list of problems``.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Sequence, Tuple

Schema = Dict[str, Dict[str, str]]           # section -> {CONSTANT_NAME: kind}
Check = Callable[[Dict[str, object]], List[str]]

CONFIG_FILE_NAME = "config.yaml"


@dataclass
class TestStep:
    """One test of an application's sequence (YAML ``tests.test_sequence``)."""
    test_id:  int
    mode:     str     # what the application runs; it validates the names it knows
    title:    str     # window title while the test runs
    sim_file: str     # CSV replayed when sweeps are simulated, relative to the app folder
    label:    str     # short name, e.g. on the indicator cards


# Sections the framework's own parts read (the DAQ).  An application puts
# them in its schema next to its own sections.
DAQ_SECTION: Schema = {
    "daq": {"DAQ_DEVICE": "str", "SAMPLE_RATE": "pos_int", "SAMPLES_PER_READ": "pos_int"},
}

_TEST_KEYS = ("id", "mode", "title", "sim_file", "label")


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def check_value(key: str, kind: str, value):
    """*value* checked and converted for *kind*; raises ValueError naming *key*
    (several problems, for the test list, separated by newlines)."""
    def fail(expected: str):
        raise ValueError(f"{key}: expected {expected}, got {value!r}")

    if kind == "bool":
        return value if isinstance(value, bool) else fail("true or false")
    if kind in ("int", "pos_int"):
        if not _is_int(value):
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
    if kind == "xy_scale":
        if isinstance(value, dict) and set(value) == {"X", "Y"} and all(map(_is_number, value.values())):
            return {"X": float(value["X"]), "Y": float(value["Y"])}
        fail("{X: number, Y: number}")
    if kind == "ids":
        if isinstance(value, list) and value and all(map(_is_int, value)):
            if len(set(value)) != len(value):
                fail("test IDs without repeats")
            return tuple(value)
        fail("a list of test IDs")
    if kind == "tests":
        return _check_tests(key, value)
    raise AssertionError(f"unknown kind {kind!r}")


def _check_tests(key: str, value) -> Dict[int, TestStep]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{key}: expected a list of tests ({', '.join(_TEST_KEYS)})")
    tests: Dict[int, TestStep] = {}
    problems: List[str] = []
    for i, entry in enumerate(value):
        where = f"{key}[{i}]"
        if not isinstance(entry, dict) or set(entry) != set(_TEST_KEYS):
            problems.append(f"{where}: expected exactly the keys {', '.join(_TEST_KEYS)}")
            continue
        tid = entry["id"]
        if not _is_int(tid) or tid < 0:
            problems.append(f"{where}.id: expected a whole number >= 0, got {tid!r}")
            continue
        if tid in tests:
            problems.append(f"{where}.id: {tid} is used twice")
            continue
        texts = [entry[k] for k in ("mode", "title", "sim_file", "label")]
        if not all(isinstance(t, str) and t for t in texts):
            problems.append(f"{where}: mode, title, sim_file and label must be non-empty text")
            continue
        tests[tid] = TestStep(tid, *texts)
    if problems:
        raise ValueError("\n".join(problems))
    return tests


def parse_config(text: str, schema: Schema, checks: Iterable[Check] = ()) -> Tuple[Dict[str, object], List[str]]:
    """Check config YAML *text* against *schema* without applying it.
    Returns (values, errors): values maps constant name → checked value;
    errors lists every problem (empty when the text is a complete, valid
    config).  *checks* run only when the schema itself found no problem."""
    import yaml

    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        return {}, [f"YAML syntax: {exc}"]
    if not isinstance(data, dict):
        return {}, [f"expected sections ({', '.join(schema)}) at the top level"]

    values: Dict[str, object] = {}
    errors: List[str] = []
    for section in data:
        if section not in schema:
            errors.append(f"unknown section '{section}'")
    for section, names in schema.items():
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
                values[name] = check_value(f"{section}.{key}", names[name], entries[key])
            except ValueError as exc:
                errors.extend(str(exc).split("\n"))      # the test list reports several
    if not errors:
        for check in checks:
            errors.extend(check(values))
    return values, errors


def find_config(app_dir: Path, env_var: str, file_name: str = CONFIG_FILE_NAME) -> Path:
    """The config file to load: the file named by *env_var*, else *file_name*
    next to the exe (PyInstaller build), in *app_dir*, or bundled in the exe."""
    env = os.environ.get(env_var)
    if env:
        path = Path(env)
        if not path.is_file():
            raise FileNotFoundError(f"{env_var} names a missing file: {env}")
        return path
    bases: List[Path] = []
    if getattr(sys, "frozen", False):
        bases.append(Path(sys.executable).resolve().parent)
    bases.append(Path(app_dir).resolve())
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bases.append(Path(meipass))
    for base in bases:
        if (base / file_name).is_file():
            return base / file_name
    raise FileNotFoundError(f"{file_name} not found; looked in: " + ", ".join(str(b) for b in bases))


def load_config(schema: Schema, app_dir: Path, env_var: str,
                checks: Iterable[Check] = ()) -> Tuple[Dict[str, object], Path]:
    """Find, read and check an application's config.yaml.  Returns (values,
    path); raises ValueError listing every problem if it is invalid."""
    path = find_config(app_dir, env_var)
    values, errors = parse_config(path.read_text(encoding="utf-8"), schema, checks)
    if errors:
        raise ValueError(f"Invalid {path}:\n  " + "\n  ".join(errors))
    return values, path


def editable_path(loaded: Path, file_name: str = CONFIG_FILE_NAME) -> Path:
    """The file a settings editor should write: *loaded*, or — when that is
    the copy bundled in the exe, unpacked anew on every start — the file
    next to the exe."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass and Path(loaded).resolve().is_relative_to(Path(meipass).resolve()):
        return Path(sys.executable).resolve().parent / file_name
    return Path(loaded)


def dump_config(values: Dict[str, object], schema: Schema) -> str:
    """Config YAML holding *values* (e.g. the loaded ones), in schema order."""
    import yaml

    def plain(value):
        if isinstance(value, tuple):
            return list(value)
        if isinstance(value, dict) and value and isinstance(next(iter(value.values())), TestStep):
            return [{"id": t.test_id, "mode": t.mode, "title": t.title,
                     "sim_file": t.sim_file, "label": t.label} for t in value.values()]
        return value

    data = {section: {name.lower(): plain(values[name]) for name in names}
            for section, names in schema.items()}
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def check_known(values: Dict[str, object], name: str, section: str, known: Sequence[str]) -> List[str]:
    """Problems for tests in *values[name]* whose mode is not in *known*."""
    tests = values.get(name) or {}
    return [f"{section}.{name.lower()}: test {t.test_id} mode {t.mode!r} is not one of {', '.join(known)}"
            for t in tests.values() if t.mode not in known]


def check_ids_exist(values: Dict[str, object], tests_name: str,
                    refs: Sequence[Tuple[str, str]]) -> List[str]:
    """Problems for test IDs in *refs* ((section, NAME), ...) that are not
    in the test sequence *values[tests_name]*."""
    tests = values.get(tests_name) or {}
    errors = []
    for section, name in refs:
        unknown = [tid for tid in values.get(name, ()) if tid not in tests]
        if unknown:
            errors.append(f"{section}.{name.lower()}: test IDs {unknown} are not in tests.{tests_name.lower()}")
    return errors
