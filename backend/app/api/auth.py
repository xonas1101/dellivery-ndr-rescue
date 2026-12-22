"""Console identity (CONTRACTS C6.0).

B-08 adds `ConsoleAuthMiddleware` here: one deny-by-default ASGI middleware that checks HTTP
Basic credentials and puts the user name in `request.state.console_user`.

`console_user` is the routes' reader of that state (B-10). Routes never check credentials
themselves. Without the state it answers 401: until the middleware lands, the console routes
are reachable only in tests that set the state, so nothing is ever left open by accident.
"""
from __future__ import annotations

from fastapi import HTTPException, Request

WWW_AUTHENTICATE = 'Basic realm="dellivery-console", charset="UTF-8"'


def console_user(request: Request) -> str:
    """The authenticated ops user name (an ops label, never customer PII). 401 if missing."""
    user = getattr(request.state, "console_user", None)
    if not isinstance(user, str) or not user:
        raise HTTPException(status_code=401, detail="unauthorized", headers={"WWW-Authenticate": WWW_AUTHENTICATE})
    return user
