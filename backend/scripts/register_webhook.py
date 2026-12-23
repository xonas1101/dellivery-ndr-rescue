"""Register our webhook with the TMS sandbox (task B-15): one POST /v1/webhooks, nothing else.

Usage:
    python register_webhook.py --live --base-url https://<our deployed host> [--env PATH]

- Without --live it exits 2: no configuration is read and nothing is sent.
- Needs TMS_API_KEY, WEBHOOK_SECRET and TMS_BASE_URL, from the environment or, for a variable not
  set there, from backend/.env (absolute path; --env names another file). Nothing else in that
  file is used. WEBHOOK_SECRET must be the value the deployed service runs with, else its
  receiver answers 404 to every event.
- The TMS takes only a URL and does not sign events, so the secret is part of the URL
  (CONTRACTS C6.0.1): https://<host>/api/webhooks/tms/<secret>/ndr
- The request is never retried. Its Idempotency-Key is derived from the URL, so running the script
  again after an unknown outcome sends the same key.
- Output never holds the key or the secret; exceptions are reported by type only.

Exit codes: 0 registered (2xx), 1 the TMS refused it, 2 bad usage or configuration (nothing
sent), 3 outcome unknown (no answer, 408 or 5xx: this TMS can store a write and still answer 500).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
SECRET_MIN = 16  # app.api.webhooks.WEBHOOK_SECRET_MIN: the receiver is not mounted with a shorter one
TIMEOUT_S = 20.0
BODY_MAX = 1000  # characters of a non-JSON answer to print
REDACTED = "[REDACTED]"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_URL_SAFE = re.compile(r"[A-Za-z0-9_-]+")
_SECRET_PATH = re.compile(r"(/api/webhooks/tms/)[^/?\s\"'\\]+")
_SECRET_FIELD = re.compile(r"secret|token|key|signature|password|authorization", re.IGNORECASE)


class ConfigError(Exception):
    """The message is printed, so it never holds a value."""


def _origin(url: str, name: str, *, local_ok: bool) -> str:
    """`scheme://host[:port]` of a URL that has nothing else. https only (the key and the secret
    travel to it), except a local TMS mock."""
    bad = ConfigError(f"{name} must be https://<host>, with no path, query or credentials")
    try:
        u = urlsplit(url.strip())
        host, port = u.hostname, u.port
    except ValueError:
        raise bad from None
    local = host in LOCAL_HOSTS
    if not host or u.username is not None or u.password is not None or u.path not in ("", "/") or u.query or u.fragment:
        raise bad
    if local and not local_ok:
        raise ConfigError(f"{name} must be a public host: the TMS cannot reach this machine")
    if u.scheme != "https" and not (local and u.scheme == "http"):
        raise bad
    shown = f"[{host}]" if ":" in host else host
    return f"{u.scheme}://{shown}" + (f":{port}" if port else "")


def load_config(env_file: Path, environ: Mapping[str, str]) -> dict[str, str]:
    names = ("TMS_API_KEY", "WEBHOOK_SECRET", "TMS_BASE_URL")
    from_file = dotenv_values(env_file, interpolate=False) if env_file.is_file() else {}
    cfg = {n: (environ.get(n) or from_file.get(n) or "").strip() for n in names}
    missing = [n for n in names if not cfg[n]]
    if missing:
        raise ConfigError(f"not set: {', '.join(missing)}")
    if len(cfg["WEBHOOK_SECRET"]) < SECRET_MIN or not _URL_SAFE.fullmatch(cfg["WEBHOOK_SECRET"]):
        raise ConfigError(f"WEBHOOK_SECRET must be at least {SECRET_MIN} characters of A-Z a-z 0-9 _ -")
    cfg["TMS_BASE_URL"] = _origin(cfg["TMS_BASE_URL"], "TMS_BASE_URL", local_ok=True)
    return cfg


def webhook_url(base_url: str, secret: str) -> str:
    """The form app.api.webhooks accepts (CONTRACTS C6.0.1)."""
    return f"{base_url}/api/webhooks/tms/{secret}/ndr"


def redact(text: str, *secrets: str) -> str:
    for s in secrets:
        text = re.sub(re.escape(s), REDACTED, text, flags=re.IGNORECASE)
    return _SECRET_PATH.sub(lambda m: m.group(1) + REDACTED, text)  # also a cut-off echo of the URL


def _hide_fields(value: Any) -> Any:
    """Values the TMS itself labels as secret (e.g. a signing secret) are not printed either."""
    if isinstance(value, dict):
        return {k: REDACTED if _SECRET_FIELD.search(str(k)) and v is not None else _hide_fields(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_hide_fields(v) for v in value]
    return value


def describe_body(resp: httpx.Response, *secrets: str) -> str:
    try:
        return redact(json.dumps(_hide_fields(resp.json()), indent=2), *secrets)
    except ValueError:
        return ascii(redact(resp.text, *secrets)[:BODY_MAX])  # redact first: a cut secret would not match


def main(argv: list[str] | None = None, *, transport: httpx.BaseTransport | None = None,
         environ: Mapping[str, str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Register our webhook with the TMS sandbox.", allow_abbrev=False)
    ap.add_argument("--live", action="store_true", help="really send the request (without it nothing happens)")
    ap.add_argument("--base-url", required=True, help="our deployed service, e.g. https://example.onrender.com")
    ap.add_argument("--env", type=Path, default=ENV_FILE, help="env file (default: backend/.env)")
    args = ap.parse_args(argv)
    if not args.live:
        print("nothing sent: this registers a webhook with the TMS, pass --live to do it", file=sys.stderr)
        return 2
    try:
        base = _origin(args.base_url, "--base-url", local_ok=False)
        cfg = load_config(args.env, os.environ if environ is None else environ)
    except ConfigError as e:
        print(f"nothing sent: {e}", file=sys.stderr)
        return 2

    key, secret = cfg["TMS_API_KEY"], cfg["WEBHOOK_SECRET"]
    url = webhook_url(base, secret)
    print(f"POST {cfg['TMS_BASE_URL']}/v1/webhooks  url={redact(url, key, secret)}")
    try:
        with httpx.Client(transport=transport, timeout=TIMEOUT_S, follow_redirects=False) as http:
            resp = http.post(f"{cfg['TMS_BASE_URL']}/v1/webhooks", json={"url": url},
                             headers={"Authorization": f"Bearer {key}",
                                      "Idempotency-Key": "webhook-" + hashlib.sha256(url.encode()).hexdigest()[:32]})
    except Exception as e:  # noqa: BLE001  type only: a message or traceback could hold the URL
        print(f"no answer ({type(e).__name__}): outcome unknown, the webhook may or may not be registered", file=sys.stderr)
        return 3
    print(f"HTTP {resp.status_code}")
    print(describe_body(resp, key, secret))
    if resp.is_success:
        print("registered")
        return 0
    if resp.status_code == 408 or resp.status_code >= 500:
        print("outcome unknown, the webhook may or may not be registered; run it again (same Idempotency-Key)", file=sys.stderr)
        return 3
    print("not registered", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
