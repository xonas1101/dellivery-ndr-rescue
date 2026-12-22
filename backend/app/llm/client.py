"""Gemini REST client for the extraction-only fallback (C-08). Plain httpx, no SDK.

- One call = one `generateContent` request with a JSON response schema, temperature 0, a small
  output cap and thinking off. The API key travels in the `x-goog-api-key` header, never in the
  URL, so it cannot leak through an httpx error or a log line.
- A hard timeout (`TIMEOUT_S`, about 3 s, inside the D10 turn budget). No retries: on a timeout,
  a network error, a 429 or any non-200 the caller falls back to the rules' unclear path.
- `CAP` limits calls per minute and per day for the free tier, and a 429 starts a cooldown.
- Errors carry a `kind` and an HTTP status only, never a request or response body.
- Nothing here logs prompts or responses.

`TRANSPORT` is the test seam: tests set an `httpx.MockTransport`; production leaves it None.
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from dataclasses import dataclass

import httpx

__all__ = ["LLMError", "LLMReply", "GeminiClient", "RateCap", "CAP", "TRANSPORT", "TIMEOUT_S", "cost_inr"]

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
# gemini-3.5-flash-lite answered in about 2.5 s with thinkingLevel "low" (live, 22 Dec 2026);
# 3 s timed out too often. 4.5 s still fits the per-turn budget (D10).
TIMEOUT_S = 4.5
# Free tier for flash-lite models is about 15 requests/min and 1000/day; stay well below.
MAX_PER_MIN = 10
MAX_PER_DAY = 500
COOLDOWN_S = 60.0  # after a 429 without Retry-After

# Assumed paid-tier price for flash-lite (gemini-2.5-flash-lite list price, USD per 1M tokens; the
# 3.5 price is unverified) and a fixed exchange rate. The
# free tier costs nothing; we record the price we would pay in production, so ₹ per rescue is not
# understated. Output price applies to thinking tokens too (thinking is kept at "low").
PRICE_IN_USD_PER_M = 0.10
PRICE_OUT_USD_PER_M = 0.40
USD_INR = 88.0

TRANSPORT: httpx.BaseTransport | None = None
_clock = time.perf_counter  # test seam for the latency check


class LLMError(Exception):
    """kind: timeout | network | rate_limited | http_error | bad_response."""

    def __init__(self, kind: str, status: int | None = None, retry_after: float | None = None):
        super().__init__(f"llm {kind}" + (f" status={status}" if status is not None else ""))
        self.kind = kind
        self.status = status
        self.retry_after = retry_after


@dataclass(frozen=True)
class LLMReply:
    text: str
    input_tokens: int
    output_tokens: int
    latency_ms: int


def cost_inr(input_tokens: int, output_tokens: int) -> float:
    usd = (input_tokens * PRICE_IN_USD_PER_M + output_tokens * PRICE_OUT_USD_PER_M) / 1_000_000
    return round(usd * USD_INR, 6)


class RateCap:
    """Calls per rolling minute and per rolling day, plus a cooldown after a 429. Thread-safe,
    per process (the deployment runs one worker)."""

    def __init__(self, per_min: int = MAX_PER_MIN, per_day: int = MAX_PER_DAY, clock=time.monotonic):
        self.per_min = per_min
        self.per_day = per_day
        self.clock = clock
        self._minute: deque[float] = deque()
        self._day: deque[float] = deque()
        self._cool_until = 0.0
        self._lock = threading.Lock()

    def acquire(self) -> bool:
        """Take one call slot; False when capped or cooling down (no call may be made)."""
        with self._lock:
            now = self.clock()
            if now < self._cool_until:
                return False
            while self._minute and now - self._minute[0] >= 60.0:
                self._minute.popleft()
            while self._day and now - self._day[0] >= 86400.0:
                self._day.popleft()
            if len(self._minute) >= self.per_min or len(self._day) >= self.per_day:
                return False
            self._minute.append(now)
            self._day.append(now)
            return True

    def cool_down(self, seconds: float | None) -> None:
        s = COOLDOWN_S if seconds is None else max(1.0, min(float(seconds), 3600.0))
        with self._lock:
            self._cool_until = max(self._cool_until, self.clock() + s)

    def reset(self) -> None:
        with self._lock:
            self._minute.clear()
            self._day.clear()
            self._cool_until = 0.0


CAP = RateCap()


def _retry_after(resp: httpx.Response) -> float | None:
    try:
        return float(resp.headers.get("retry-after", ""))
    except ValueError:
        return None


def _int(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


class GeminiClient:
    def __init__(self, api_key: str, model: str, *, timeout_s: float = TIMEOUT_S,
                 transport: httpx.BaseTransport | None = None, base_url: str = BASE_URL):
        if not api_key:
            raise ValueError("no API key")
        self._key = api_key
        self.model = model
        self.timeout_s = float(timeout_s)
        self._transport = transport if transport is not None else TRANSPORT
        self._base_url = base_url

    def generate_json(self, system: str, user: str, schema: dict, *, max_output_tokens: int = 96) -> LLMReply:
        """One request. Returns the model's JSON text (unparsed) and token counts; raises LLMError."""
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": max_output_tokens,
                "responseMimeType": "application/json",
                "responseSchema": schema,
                # gemini-3.x rejects thinkingBudget (400 INVALID_ARGUMENT); "low" was the fastest level live.
                "thinkingConfig": {"thinkingLevel": "low"},
            },
        }
        url = f"{self._base_url}/models/{self.model}:generateContent"
        headers = {"x-goog-api-key": self._key, "content-type": "application/json"}
        t0 = _clock()
        try:
            with httpx.Client(transport=self._transport, timeout=httpx.Timeout(self.timeout_s)) as http:
                resp = http.post(url, headers=headers, content=json.dumps(body))
        except httpx.TimeoutException:
            raise LLMError("timeout") from None
        except httpx.HTTPError:
            raise LLMError("network") from None
        latency_ms = int((_clock() - t0) * 1000)
        if latency_ms > self.timeout_s * 1000 + 250:  # a slow trickle that each read timeout allowed
            raise LLMError("timeout")
        if resp.status_code == 429:
            raise LLMError("rate_limited", 429, _retry_after(resp))
        if resp.status_code != 200:
            raise LLMError("http_error", resp.status_code)
        try:
            data = resp.json()
            cand = data["candidates"][0]
            text = "".join(p.get("text", "") for p in cand["content"]["parts"] if isinstance(p, dict))
            usage = data.get("usageMetadata") or {}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise LLMError("bad_response", resp.status_code) from None
        if cand.get("finishReason") not in (None, "STOP") or not isinstance(text, str):
            raise LLMError("bad_response", resp.status_code)
        return LLMReply(
            text=text,
            input_tokens=_int(usage.get("promptTokenCount")),
            output_tokens=_int(usage.get("candidatesTokenCount")) + _int(usage.get("thoughtsTokenCount")),
            latency_ms=latency_ms,
        )
