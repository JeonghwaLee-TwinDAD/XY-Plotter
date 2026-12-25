"""
xyplotter/config.py
-------------------
Strict YAML configuration for XY-plotter applications.

An application describes its config.yaml with dataclasses: one per section,
whose fields are the section's keys, and one that holds the sections.  Every
key is required: a missing file, a missing or unknown key or section, or a
value of the wrong kind is reported, all problems at once, so a typo can
never silently change a setting.  The loaded config has the YAML's own names
(section ``limits``, key ``leakage_max`` → ``config.limits.leakage_max``).

Field types:
  bool, int, float, str     any value of that type
  PosInt, PosFloat          > 0
  Band                      [low, high] with 0 <= low < high → (float, float)
  XYScale                   {X: number, Y: number} → {"X": float, "Y": float}
  TestIds                   non-empty list of distinct test IDs → tuple
  TestSequence              the test sequence → {test_id: TestStep}

An application adds its own cross-checks (e.g. known test modes) as
functions ``check(config) -> list of problems``.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, fields
from operator import attrgetter
from pathlib import Path
from typing import (
    Annotated, Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Type, TypeVar, get_type_hints,
)

C = TypeVar("C")                             # an application's config dataclass
Check = Callable[[Any], List[str]]           # config -> problems

CONFIG_FILE_NAME = "config.yaml"


@dataclass
class TestStep:
    """One test of an application's sequence (YAML ``tests.test_sequence``)."""
    test_id:  int
    mode:     str     # what the application runs; it validates the names it knows
    title:    str     # window title while the test runs
    sim_file: str     # CSV replayed when sweeps are simulated, relative to the app folder
    label:    str     # short name, e.g. on the indicator cards


# Field types with a check of their own; the note is check_value's kind.
PosInt = Annotated[int, "pos_int"]
PosFloat = Annotated[float, "pos_float"]
Band = Annotated[Tuple[float, float], "band"]
XYScale = Annotated[Dict[str, float], "xy_scale"]
TestIds = Annotated[Tuple[int, ...], "ids"]
TestSequence = Annotated[Dict[int, TestStep], "tests"]


@dataclass(frozen=True)
class Daq:
    """The ``daq`` section, which the framework's DAQ reader uses.  An
    application holds it in its config next to its own sections."""
    daq_device: str
    sample_rate: PosInt                 # Hz
    samples_per_read: PosInt


_TEST_KEYS = ("id", "mode", "title", "sim_file", "label")


def _kinds(section: type) -> Dict[str, str]:
    """{key: check_value kind} of a section dataclass, in field order."""
    hints = get_type_hints(section, include_extras=True)
    return {f.name: hints[f.name].__metadata__[0] if hasattr(hints[f.name], "__metadata__")
            else hints[f.name].__name__ for f in fields(section)}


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


def parse_config(text: str, config_type: Type[C], checks: Iterable[Check] = ()) -> Tuple[Optional[C], List[str]]:
    """Check config YAML *text* against the dataclass *config_type* without
    applying it.  Returns (config, errors): errors lists every problem, and
    config is None when there is one.  *checks* run only when every section
    and key is valid by itself."""
    import yaml

    sections = get_type_hints(config_type)
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        return None, [f"YAML syntax: {exc}"]
    if not isinstance(data, dict):
        return None, [f"expected sections ({', '.join(sections)}) at the top level"]

    errors: List[str] = [f"unknown section '{name}'" for name in data if name not in sections]
    values: Dict[str, Dict[str, object]] = {}
    for section, section_type in sections.items():
        entries = data.get(section)
        if not isinstance(entries, dict):
            errors.append(f"missing section '{section}'" if entries is None
                          else f"section '{section}' must hold key: value pairs")
            continue
        kinds = _kinds(section_type)
        errors.extend(f"unknown key '{section}.{key}'" for key in entries if str(key) not in kinds)
        values[section] = {}
        for key, kind in kinds.items():
            if key not in entries:
                errors.append(f"missing key '{section}.{key}'")
                continue
            try:
                values[section][key] = check_value(f"{section}.{key}", kind, entries[key])
            except ValueError as exc:
                errors.extend(str(exc).split("\n"))      # the test list reports several
    if errors:
        return None, errors
    config = config_type(**{name: cls(**values[name]) for name, cls in sections.items()})
    for check in checks:
        errors.extend(check(config))
    return (None if errors else config), errors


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


def load_config(config_type: Type[C], app_dir: Path, env_var: str,
                checks: Iterable[Check] = ()) -> Tuple[C, Path]:
    """Find, read and check an application's config.yaml.  Returns (config,
    path); raises ValueError listing every problem if it is invalid."""
    path = find_config(app_dir, env_var)
    config, errors = parse_config(path.read_text(encoding="utf-8"), config_type, checks)
    if config is None:
        raise ValueError(f"Invalid {path}:\n  " + "\n  ".join(errors))
    return config, path


def editable_path(loaded: Path, file_name: str = CONFIG_FILE_NAME) -> Path:
    """The file a settings editor should write: *loaded*, or — when that is
    the copy bundled in the exe, unpacked anew on every start — the file
    next to the exe."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass and Path(loaded).resolve().is_relative_to(Path(meipass).resolve()):
        return Path(sys.executable).resolve().parent / file_name
    return Path(loaded)


def dump_config(config) -> str:
    """Config YAML holding *config*'s values, in field order."""
    import yaml

    def plain(value):
        if isinstance(value, tuple):
            return list(value)
        if isinstance(value, dict) and value and isinstance(next(iter(value.values())), TestStep):
            return [{"id": t.test_id, "mode": t.mode, "title": t.title,
                     "sim_file": t.sim_file, "label": t.label} for t in value.values()]
        return value

    data = {section: {key: plain(value) for key, value in vars(getattr(config, section)).items()}
            for section in (f.name for f in fields(config))}
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def check_known(config, tests_key: str, known: Sequence[str]) -> List[str]:
    """Problems for tests in *tests_key* ("section.key") whose mode is not
    in *known*."""
    return [f"{tests_key}: test {t.test_id} mode {t.mode!r} is not one of {', '.join(known)}"
            for t in attrgetter(tests_key)(config).values() if t.mode not in known]


def check_ids_exist(config, tests_key: str, id_keys: Sequence[str]) -> List[str]:
    """Problems for test IDs in the *id_keys* settings that are not in the
    test sequence *tests_key* (all named "section.key")."""
    tests = attrgetter(tests_key)(config)
    errors = []
    for key in id_keys:
        unknown = [tid for tid in attrgetter(key)(config) if tid not in tests]
        if unknown:
            errors.append(f"{key}: test IDs {unknown} are not in {tests_key}")
    return errors
