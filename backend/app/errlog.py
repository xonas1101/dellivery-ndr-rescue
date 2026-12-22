"""Error log helpers (silent-failure M1).

An unexpected exception is logged with an error id, its type name and frame summaries
(file name, line number, function), never its message, arguments or locals: exception text
near DB writes or HTTP calls can carry keys, bodies or PII (R-02b, CONTRACTS C4.2).
"""
from __future__ import annotations

import os
import traceback
import uuid

MAX_FRAMES = 8


def new_error_id() -> str:
    return uuid.uuid4().hex[:12]


def frames(e: BaseException, limit: int = MAX_FRAMES) -> str:
    """The innermost `limit` frames as "file.py:line:function", outermost first, joined by " > "."""
    tb = traceback.extract_tb(e.__traceback__)[-limit:]
    return " > ".join(f"{os.path.basename(f.filename)}:{f.lineno}:{f.name}" for f in tb) or "-"


def describe(e: BaseException) -> str:
    """`type=<name> frames=<...>`: safe to log (no message, no values)."""
    return f"type={type(e).__name__} frames={frames(e)}"
