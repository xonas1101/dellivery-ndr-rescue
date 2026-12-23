"""B-15: scripts/register_webhook.py. Never a live call: every request goes to httpx.MockTransport."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import httpx
import pytest

BACKEND = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("register_webhook", BACKEND / "scripts" / "register_webhook.py")
rw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rw)

KEY = "sk_test_KEYKEY_" + "k" * 20
SECRET = "Wh-secret_" + "s" * 30
HOST = "https://ndr.example.com"
TMS = "https://tms.example.com"
ENV = {"TMS_API_KEY": KEY, "WEBHOOK_SECRET": SECRET, "TMS_BASE_URL": TMS}
URL = f"{HOST}/api/webhooks/tms/{SECRET}/ndr"


@pytest.fixture
def run(tmp_path, capsys):
    """run(answer, *args, env=...) -> (exit code, output, requests). No real env file or environment."""
    def _run(answer=None, *args, env=ENV, live=True, base=HOST, env_file=None):
        seen: list[httpx.Request] = []

        def handler(request):
            seen.append(request)
            if isinstance(answer, Exception):
                raise answer
            return answer

        argv = [*(["--live"] if live else []), "--base-url", base, "--env", str(env_file or tmp_path / "none.env"), *args]
        try:
            code = rw.main(argv, transport=httpx.MockTransport(handler), environ=env)
        except SystemExit as e:
            code = e.code
        cap = capsys.readouterr()
        out = cap.out + cap.err
        assert SECRET.lower() not in out.lower() and KEY.lower() not in out.lower()
        return code, out, seen

    return _run


def created(**extra):
    return httpx.Response(201, json={"url": URL, "events": ["ndr.created"], **extra})


def test_without_live_nothing_is_read_or_sent(run, monkeypatch):
    monkeypatch.setattr(rw, "load_config", lambda *a, **k: pytest.fail("config read without --live"))
    code, out, seen = run(created(), live=False)
    assert code == 2 and seen == [] and "--live" in out


def test_live_is_never_abbreviated(run):
    code, _, seen = run(created(), "--liv", live=False)
    assert code == 2 and seen == []


def test_sends_one_post_and_prints_the_redacted_response(run):
    code, out, seen = run(created(id="wh_1"))
    assert code == 0
    [req] = seen
    assert (req.method, str(req.url)) == ("POST", f"{TMS}/v1/webhooks")
    assert req.headers["authorization"] == f"Bearer {KEY}" and req.headers["idempotency-key"]
    assert json.loads(req.content) == {"url": URL}
    assert "201" in out and "ndr.created" in out and "wh_1" in out
    assert f"{HOST}/api/webhooks/tms/[REDACTED]/ndr" in out


def test_a_repeat_run_reuses_the_idempotency_key(run):
    keys = [run(created())[2][0].headers["idempotency-key"] for _ in range(2)]
    assert keys[0] == keys[1]
    other = run(httpx.Response(201, json={}), env={**ENV, "WEBHOOK_SECRET": "t" * 40})[2][0].headers["idempotency-key"]
    assert other != keys[0]


def test_the_url_is_the_one_the_receiver_accepts(run):
    """The path the script registers reaches the real route: past the secret check, to the body check."""
    from fastapi.testclient import TestClient

    from app.api import webhooks
    from app.config import get_settings
    from app.main import create_app

    [req] = run(created())[2]
    path = httpx.URL(json.loads(req.content)["url"]).path
    app = create_app(get_settings().model_copy(update={"webhook_secret": SECRET}))
    client = TestClient(app)
    assert client.post(path, content=b"not json").status_code == 422
    assert client.post(path.replace(SECRET, "x" * 40), content=b"not json").status_code == 404
    assert rw.SECRET_MIN == webhooks.WEBHOOK_SECRET_MIN


def test_a_trailing_slash_in_the_urls_is_harmless(run):
    [req] = run(created(), base=HOST + "/", env={**ENV, "TMS_BASE_URL": TMS + "/"})[2]
    assert json.loads(req.content)["url"] == URL and str(req.url) == f"{TMS}/v1/webhooks"


def test_env_file_is_used_and_the_environment_wins(run, tmp_path):
    f = tmp_path / "x.env"
    f.write_text(f"TMS_API_KEY={KEY}\nWEBHOOK_SECRET=from-the-file-{'z' * 20}\nTMS_BASE_URL={TMS}\n"
                 "DATABASE_URL=postgresql://never-read\n", encoding="utf-8")
    code, out, [req] = run(created(), env={"WEBHOOK_SECRET": SECRET}, env_file=f)
    assert code == 0 and json.loads(req.content)["url"] == URL and "never-read" not in out


@pytest.mark.parametrize("change,name", [
    ({"TMS_API_KEY": ""}, "TMS_API_KEY"), ({"WEBHOOK_SECRET": ""}, "WEBHOOK_SECRET"), ({"TMS_BASE_URL": ""}, "TMS_BASE_URL"),
    ({"WEBHOOK_SECRET": "short"}, "WEBHOOK_SECRET"), ({"WEBHOOK_SECRET": "has/slash?" + "a" * 20}, "WEBHOOK_SECRET"),
    ({"TMS_BASE_URL": "http://tms.example.com"}, "TMS"),
])
def test_bad_config_sends_nothing_and_names_the_variable(run, change, name):
    code, out, seen = run(created(), env={**ENV, **change})
    assert code == 2 and seen == [] and name in out
    if len(change.get("WEBHOOK_SECRET", "")) > 0:
        assert change["WEBHOOK_SECRET"] not in out


@pytest.mark.parametrize("base", ["http://ndr.example.com", "ndr.example.com", "https://", f"{HOST}/console",
                                  "https://user:pw123@ndr.example.com", f"{HOST}?a=1", "https://localhost",
                                  "https://ndr.example.com:notaport"])
def test_bad_base_url_sends_nothing(run, base):
    code, out, seen = run(created(), base=base)
    assert code == 2 and seen == [] and "--base-url" in out and "pw123" not in out


@pytest.mark.parametrize("status", [302, 400, 401, 408, 422, 429, 500, 503])
def test_an_error_answer_is_redacted_and_not_retried(run, status):
    body = {"error": {"code": "BAD_URL", "message": f"cannot use {URL} with Bearer {KEY} or {SECRET.upper()}"}}
    code, out, seen = run(httpx.Response(status, json=body))
    unknown = status in (408, 500, 503)  # this TMS can store a write and still answer 5xx
    assert code == (3 if unknown else 1) and len(seen) == 1 and ("outcome unknown" in out) is unknown
    assert str(status) in out and "BAD_URL" in out and "[REDACTED]" in out


def test_a_non_json_body_is_redacted_before_it_is_cut(run):
    code, out, _ = run(httpx.Response(502, text="x" * (rw.BODY_MAX - 10) + SECRET))
    assert code == 3 and SECRET[:8] not in out


def test_a_truncated_echo_of_the_url_is_redacted(run):
    code, out, _ = run(httpx.Response(400, json={"error": f"too long: {URL[:-20]}..."}))
    assert code == 1 and SECRET[:10] not in out


def test_a_signing_secret_in_the_answer_is_not_printed(run):
    code, out, _ = run(created(signing_secret="whsec_FROM_TMS", nested={"api_key": "other-key-value"}))
    assert code == 0 and "whsec_FROM_TMS" not in out and "other-key-value" not in out and "signing_secret" in out


@pytest.mark.parametrize("exc", [httpx.ReadTimeout(f"timed out {URL} {KEY}"), httpx.ConnectError(f"no route {KEY}"),
                                 RuntimeError(f"boom {SECRET}")])
def test_no_answer_is_reported_as_unknown_without_the_message(run, exc):
    code, out, seen = run(exc)
    assert code == 3 and len(seen) == 1
    assert type(exc).__name__ in out and "unknown" in out.lower()


def test_default_env_file_is_an_absolute_path_beside_the_backend():
    assert rw.ENV_FILE == BACKEND / ".env" and rw.ENV_FILE.is_absolute()
