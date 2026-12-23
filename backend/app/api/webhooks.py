"""TMS webhook receiver: a fast path only. The poller still catches anything it drops.

Mounted only when WEBHOOK_SECRET is configured (`webhook_enabled`, R-00 F16, B-08). The TMS
registers a webhook by URL only (`POST /v1/webhooks {"url"}`, no signing), so the secret travels
in the URL path; a header form is accepted too for callers that can set one (CONTRACTS C6.0):

- `POST /api/webhooks/tms/{secret}/ndr`
- `POST /api/webhooks/tms/ndr` with `X-Webhook-Secret: <secret>`

A missing or wrong secret is a plain 404 `{"detail":"Not Found"}` (nothing reveals the route).
Secrets are compared in constant time, never logged, and redacted from access-log lines
(`WebhookSecretRedactor`). The body is never logged.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.db import session_scope
from app.errlog import describe, new_error_id
from app.ingest.service import upsert_ndr
from app.tms import adapter
from app.tms.client import key_fingerprint

log = logging.getLogger("app.webhooks")

WEBHOOK_SECRET_MIN = 16
router = APIRouter(prefix="/api/webhooks/tms", tags=["webhooks"])


def webhook_enabled(cfg) -> bool:
    """The router is mounted only with a secret of at least WEBHOOK_SECRET_MIN characters; a
    shorter one counts as unset (fail closed: a guessable URL is never opened)."""
    return len(cfg.webhook_secret or "") >= WEBHOOK_SECRET_MIN


def _digest(s: str) -> bytes:
    return hashlib.sha256(s.encode("utf-8")).digest()


def secret_matches(cfg, given: str | None) -> bool:
    if not given or not webhook_enabled(cfg):
        return False
    return secrets.compare_digest(_digest(given), _digest(cfg.webhook_secret))


def _not_found() -> JSONResponse:
    return JSONResponse({"detail": "Not Found"}, status_code=404)


MAX_BODY = 256 * 1024  # bytes; a larger webhook body is rejected


def _is_ndr(raw: dict) -> bool:
    """Enough of an NDR to store: ids, a readable attempt time, and fields of the right shape."""
    try:
        data = adapter.normalize_ndr(raw)
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    return (all(isinstance(data[k], str) and data[k].strip() for k in ("awb", "ndr_id"))
            and isinstance(data["attempted_at"], datetime))


def _store(tenant: str, raw: dict) -> dict:
    with session_scope() as session:
        shipment, is_new = upsert_ndr(session, tenant, raw, source="webhook")
        return {"ok": True, "awb": shipment.awb, "new": is_new}


def _ingest_sync(cfg, raw: dict):
    if not _is_ndr(raw):
        return JSONResponse({"detail": "invalid_payload"}, status_code=422)
    tenant = key_fingerprint(cfg.tms_api_key or "default")
    try:
        try:
            return _store(tenant, raw)
        except IntegrityError:  # the demo or a second delivery stored the same AWB first
            return _store(tenant, raw)
    except Exception as e:  # noqa: BLE001  type and frames only: the payload carries PII
        eid = new_error_id()
        log.error("webhook ndr failed error_id=%s %s", eid, describe(e))
        return JSONResponse({"detail": "internal_error", "error_id": eid}, status_code=500)


async def _handle(request: Request, given: str | None):
    """The secret is checked before the body is read, so a caller without it learns nothing
    (no 422 that would reveal the route, no body parsed). The input is never echoed."""
    cfg = request.app.state.settings
    if not secret_matches(cfg, given):
        return _not_found()
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            return JSONResponse({"detail": "payload_too_large"}, status_code=413)
    try:
        event = json.loads(body)
    except ValueError:
        return JSONResponse({"detail": "invalid_payload"}, status_code=422)
    raw = event.get("data", event) if isinstance(event, dict) else None
    if not isinstance(raw, dict):
        return JSONResponse({"detail": "invalid_payload"}, status_code=422)
    return await run_in_threadpool(_ingest_sync, cfg, raw)


@router.post("/ndr")
async def tms_ndr_webhook_header(request: Request):
    return await _handle(request, request.headers.get("x-webhook-secret"))


@router.post("/{secret}/ndr")
async def tms_ndr_webhook(secret: str, request: Request):
    return await _handle(request, secret)


_SECRET_PATH = re.compile(r"(/api/webhooks/tms/)(?!ndr(?:[/?\s\"]|$))[^/?\s\"]+")


def redact_webhook_path(text: str) -> str:
    return _SECRET_PATH.sub(r"\1[REDACTED]", text)


class WebhookSecretRedactor(logging.Filter):
    """Replaces the secret path segment of `/api/webhooks/tms/<secret>/...` in a log record (the
    uvicorn access line carries the full path as an argument). Never drops a record."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str):
                record.msg = redact_webhook_path(record.msg)
            if isinstance(record.args, tuple):
                record.args = tuple(redact_webhook_path(a) if isinstance(a, str) else a for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {k: redact_webhook_path(v) if isinstance(v, str) else v for k, v in record.args.items()}
        except Exception:  # noqa: BLE001
            pass
        return True


_REDACTOR = WebhookSecretRedactor()


def install_secret_redaction(logger_names=("", "uvicorn", "uvicorn.error", "uvicorn.access")) -> int:
    """Attach the redactor to every handler of `logger_names` (idempotent), like the PII filter."""
    added = 0
    for name in logger_names:
        lg = logging.getLogger(name) if name else logging.getLogger()
        for h in lg.handlers:
            if not any(isinstance(f, WebhookSecretRedactor) for f in h.filters):
                h.addFilter(_REDACTOR)
                added += 1
    return added
