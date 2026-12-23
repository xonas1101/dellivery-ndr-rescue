"""C-08: `eval/run.py --llm-fake MODE` runs the real fallback path against a scripted model.

ADV147 ("yes I ordered it. not me at home today though", then "ok") is the regression found by the
hostile run: a model inventing a Sunday re-attempt, offered as the Monday alternative, was booked
by a bare "ok". Fixed by dropping unbookable LLM dates and needing an explicit yes for any
confirm-back the LLM's reading produced.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable


def _cli(*args, tmp_path):
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run([PY, str(ROOT / "eval" / "run.py"), *args, "--out", str(tmp_path), "--no-save"], cwd=ROOT,
                          env=env, capture_output=True, text=True, encoding="utf-8", timeout=300)


def test_hostile_llm_fake_never_writes(tmp_path):
    """A turn the rules cannot read, then "ok": the hostile model is asked and still books nothing. (ADV147 did
    this until the rules learned to read "not me at home today" as a day ruled out.)"""
    data = tmp_path / "unread.jsonl"
    data.write_text(json.dumps({"conversation_id": "ADV147", "reason_code": "CUSTOMER_NOT_REACHABLE", "language": "en",
                                "customer_turns": ["let me see how the week goes", "ok"], "gold": {"action": "clarify"}}) + "\n",
                    encoding="utf-8")
    p = _cli("--chaos", "--seed", "1", "--data", str(data), "--llm-fake", "hostile", tmp_path=tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "No-write score:            1/1 = 100.0%" in p.stdout
    assert "LLM fake 'hostile': 1 requests" in p.stdout  # the model was really asked
    assert "RESULT: PASS" in p.stdout


def test_unclear_llm_fake_matches_the_llm_off_run(tmp_path):
    cases = "CONV001,CONV002,CONV003,CONV004,CONV008,CONV009,CONV011,CONV013,CONV024,CONV055"
    off = _cli("--chaos", "--seed", "1", "--cases", cases, tmp_path=tmp_path)
    on = _cli("--chaos", "--seed", "1", "--cases", cases, "--llm-fake", "unclear", tmp_path=tmp_path)
    assert off.returncode == 0 and on.returncode == 0, on.stdout + on.stderr
    table = lambda out: out.split("Accuracy by action x language", 1)[1].split("Rs per rescue", 1)[0]  # noqa: E731
    assert table(off.stdout) == table(on.stdout)


def test_unknown_llm_fake_mode_is_a_usage_error(tmp_path):
    p = _cli("--cases", "CONV002", "--llm-fake", "chatty", tmp_path=tmp_path)
    assert p.returncode == 2
