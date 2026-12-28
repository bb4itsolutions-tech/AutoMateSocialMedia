"""Learned techniques: a JSON card plus a small effect file, run only after a person approves it."""

from __future__ import annotations

import ast
import glob
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from typing import Any, Callable

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_STORE = os.path.normpath(os.path.join(HERE, "..", "..", "..", "data", "edit_engine_techniques"))
STORE = os.environ.get("EDIT_ENGINE_STORE") or _DEFAULT_STORE

BANNED = {
    "open", "exec", "eval", "compile", "__import__", "getattr", "setattr", "delattr",
    "globals", "locals", "vars", "input", "breakpoint", "os", "sys",
    "imread", "imwrite", "imshow", "VideoCapture", "VideoWriter", "FileStorage", "dnn", "utils",
    "load", "save", "savez", "savez_compressed", "loadtxt", "savetxt", "genfromtxt",
    "fromfile", "tofile", "memmap", "DataSource",
    "ctypes", "ctypeslib", "lib", "f2py", "testing", "distutils", "io",
}


def check(code: str) -> None:
    """Reject anything beyond image maths. A filter, not a sandbox: still read the file before approving."""
    for n in ast.walk(ast.parse(code)):
        if isinstance(n, ast.Import) and any(a.name not in ("cv2", "numpy", "math") for a in n.names):
            raise ValueError("only cv2, numpy and math may be imported")
        if isinstance(n, ast.ImportFrom):
            raise ValueError("'from' imports are not allowed")
        name = n.id if isinstance(n, ast.Name) else n.attr if isinstance(n, ast.Attribute) else None
        if name and (name in BANNED or name.startswith("__")):
            raise ValueError(f"'{name}' is not allowed")


def paths(card_id: str) -> tuple[str, str]:
    if not card_id or not card_id.replace("_", "").isalnum():
        raise ValueError("bad technique id")
    return os.path.join(STORE, card_id + ".json"), os.path.join(STORE, card_id + ".py")


def digest(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def load_render(card_id: str, require_approval: bool = True) -> Callable[[np.ndarray, float, dict[str, Any]], np.ndarray]:
    card_path, code_path = paths(card_id)
    with open(card_path, "r", encoding="utf-8") as f:
        card = json.load(f)
    with open(code_path, "r", encoding="utf-8") as f:
        code = f.read()
    if require_approval and card.get("approved_sha") != digest(code):
        raise PermissionError(f"{card_id} is not approved, or its code changed after approval")
    check(code)
    scope: dict[str, Any] = {}
    exec(compile(code, code_path, "exec"), scope)
    fn = scope.get("render")
    if not callable(fn):
        raise ValueError(f"{card_id} must define a callable render(frame, u, ctx)")
    return fn


def approved() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not os.path.isdir(STORE):
        return out
    for p in sorted(glob.glob(os.path.join(STORE, "*.json"))):
        try:
            with open(p, "r", encoding="utf-8") as f:
                card = json.load(f)
            load_render(card["id"])
            out.append(card)
        except (OSError, ValueError, KeyError, PermissionError, SyntaxError):
            continue
    return out


def apply(
    render: Callable[[np.ndarray, float, dict[str, Any]], np.ndarray],
    frame: np.ndarray,
    u: float,
    ctx: dict[str, Any],
) -> np.ndarray:
    out = render(frame.copy(), float(u), ctx)
    if not isinstance(out, np.ndarray) or out.shape != frame.shape or out.dtype != np.uint8:
        raise ValueError("render must return a uint8 image of the same size")
    return out


SMOKE = """import sys, numpy as np
sys.path.insert(0, sys.argv[1])
import plugins
plugins.STORE = sys.argv[2]
r = plugins.load_render(sys.argv[3], require_approval=False)
rng = np.random.default_rng(1)
f = rng.integers(0, 255, (960, 540, 3), np.uint8)
mask = np.zeros((960, 540, 1), np.float32)
mask[200:900, 150:390] = 1
for ctx in ({"mask": mask, "face": [.4, .2, .6, .35]}, {"mask": mask * 0, "face": None}):
    for u in (0, .25, .5, .99):
        plugins.apply(r, f, u, {**ctx, "t": u * 2, "dur": 2.0, "past": [f, f], "beat": .5, "params": {}})
"""


def smoke_test(card_id: str) -> None:
    """Run new code in a separate process with no environment secrets and a time limit."""
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP")}
    extra: dict[str, Any] = {}
    if sys.platform == "win32":
        extra["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run(
            [sys.executable, "-c", SMOKE, HERE, STORE, card_id],
            cwd=tmp,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=90,
            **extra,
        )
    if r.returncode:
        raise ValueError(r.stderr.strip().splitlines()[-1] if r.stderr else "test failed")
