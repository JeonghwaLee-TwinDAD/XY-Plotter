"""List every difference between two snapshot.py outputs.

    python compare.py BEFORE.json AFTER.json

Exits 0 when they are identical, 1 otherwise.
"""
import json
import sys


def diff(a, b, path, out):
    if type(a) is not type(b):
        out.append(f"type   {path}: {type(a).__name__} -> {type(b).__name__}")
    elif isinstance(a, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a:
                out.append(f"added  {path}.{k}")
            elif k not in b:
                out.append(f"gone   {path}.{k}")
            else:
                diff(a[k], b[k], f"{path}.{k}", out)
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append(f"length {path}: {len(a)} -> {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f"{path}[{i}]", out)
    elif a != b:
        out.append(f"value  {path}: {str(a)[:200]!r} -> {str(b)[:200]!r}")


before, after = (json.load(open(f, encoding="utf-8")) for f in sys.argv[1:3])
found = []
diff(before, after, "", found)
print("\n".join(found) if found else "identical")
sys.exit(1 if found else 0)
