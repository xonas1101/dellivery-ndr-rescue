"""Error log helpers (silent-failure M1).

An unexpected exception is logged with an error id, its type name and frame summaries
(file name, line number, function), never its message, arguments or locals: exception text
near DB writes or HTTP calls can carry keys, bodies or PII (R-02b, CONTRACTS C4.2).
"""
from __future__ import annotations

import os
import secrets
import traceback

MAX_FRAMES = 8
_FIRST = "abcdef"


def new_error_id() -> str:
    """12 lower-case hex characters whose first one is a letter (a-f), e.g. `e3b0c44298fc`.

    The leading letter keeps the id readable through the PII log filter, which masks a run of
    5+ digits that is not glued to a letter: a plain hex id such as `52817b92a4b0` used to come
    out as `[NUM]b92a4b0`. 6 * 16**11 (about 1e14) values: unique enough for log correlation.
    """
    return secrets.choice(_FIRST) + secrets.token_hex(6)[:11]


def frames(e: BaseException, limit: int = MAX_FRAMES) -> str:
    """The innermost `limit` frames as "file.py:line:function", outermost first, joined by " > "."""
    tb = traceback.extract_tb(e.__traceback__)[-limit:]
    return " > ".join(f"{os.path.basename(f.filename)}:{f.lineno}:{f.name}" for f in tb) or "-"


def describe(e: BaseException) -> str:
    """`type=<name> frames=<...>`: safe to log (no message, no values)."""
    return f"type={type(e).__name__} frames={frames(e)}"
