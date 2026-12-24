from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite:///./ndr_rescue.db"

    # TMS
    tms_base_url: str = "http://localhost:8001"
    tms_api_key: str = ""  # our own key: the demo tenant on the host (C8); poller/webhook tenant locally. Never the eval hooks
    tms_rate_limit_per_min: int = 30
    tms_max_retries: int = 5
    tms_timeout_s: float = 10.0
    poll_interval_s: int = 60
    # Host polling is off unless switched on explicitly (D1(e)); it also needs tms_api_key.
    poll_enabled: bool = False

    # D10 deadlines (CONTRACTS C2.3, C3.9), in seconds
    write_deadline_s: float = 25.0  # one outbox.execute: lock wait, guard read, attempts, backoff, read-back
    tms_write_attempt_timeout_s: float = 5.0  # one write HTTP attempt
    readback_reserve_s: float = 5.0  # kept for the read-back: no new write attempt once less remains
    tms_read_deadline_s: float = 8.0  # all reads of one message turn, or one read call by default
    start_deadline_s: float = 20.0  # the eval start route's reads

    # Per-key rate budget (B-05, CONTRACTS C2.3). Of the limiter's window (TMS_RATE_LIMIT_PER_MIN - 2):
    tms_write_headroom: int = 8  # slots only writes and the write path's reads (pre-check, read-back) may use
    tms_optional_headroom: int = 16  # optional reads (polling, the start's best-effort shipment read) leave this many free
    pincode_cache_ttl_s: float = 3600.0  # serviceability answers cached per key

    # Polling (B-05): status=open, a cursor kept across cycles, a page cap per cycle
    poll_max_pages: int = 5
    poll_idle_interval_s: int = 300  # once caught up, a cycle runs at most this often

    # Auto-start (B-16, CONTRACTS C2.7): greet fresh NDRs of our own tenant. Off by default; it
    # also needs TMS_API_KEY and an ingest source (POLL_ENABLED or the webhook's WEBHOOK_SECRET).
    autostart_enabled: bool = False
    autostart_max_age_min: float = 720.0  # NDRs attempted longer ago than this are never auto-started
    autostart_interval_s: int = 60  # the sweep job (deferred starts, webhook-ingested NDRs)
    autostart_batch: int = 5  # start attempts per sweep at most

    # Retry job (B-05, CONTRACTS C2.4, C3.4)
    retry_interval_s: int = 30
    retry_batch: int = 10  # ops resumed per pass at most
    writeback_retry_max: int = 5  # failed/unconfirmed outcomes per op after the first before giving up
    eval_key_retry_window_min: float = 60.0  # an organiser key is used only for ops this young

    # Background jobs let the hosted database sleep (app.idle): normal pace for this long after the
    # last activity, then one pass per idle interval. Must exceed two reminder intervals.
    job_active_window_s: float = 7200.0
    job_idle_interval_s: float = 3600.0

    # Eval message route: bounded wait for the per-conversation lock
    conversation_lock_wait_s: float = 60.0

    # Test hooks for the organisers' automated tests
    enable_eval_hooks: bool = False

    # Webhook router is mounted only when this is set (R-00 F16)
    webhook_secret: str = ""

    # Secret for app.safety.pii.phone_hmac (OptOut.phone_hmac); empty -> no HMAC is stored
    phone_hmac_secret: str = ""

    # Agent
    reminder_after_min: float = 30.0
    tick_interval_s: int = 60  # the reminder / no-reply pass (orchestrator.tick, C-07)
    timezone: str = "Asia/Kolkata"
    # Customer-facing support contact (abuse_close template). Set the real one via env.
    ops_contact: str = "Dellivery support"

    # LLM (rules-only when provider is "none")
    llm_provider: str = "none"  # none | gemini | openai
    llm_model: str = "gemini-3.5-flash-lite"  # Google answers 404 for gemini-2.5-flash-lite on new keys
    llm_timeout_s: float = 4.5  # one fallback call; app.llm.extract clamps it at 5 s (D10 turn budget)
    gemini_api_key: str = ""
    openai_api_key: str = ""

    # CORS (B-08). Empty = no CORS headers at all: the console and its API are one origin (D2).
    # Comma-separated exact origins otherwise; "*" is ignored (never a wildcard), and credentials
    # are never allowed cross-origin.
    cors_origins: str = ""

    # Console auth (B-08, CONTRACTS C6.0, D5 = HTTP Basic). Either empty, or a password under
    # CONSOLE_PASSWORD_MIN characters, means "not configured": protected paths answer 503.
    console_user: str = ""
    console_password: str = ""
    auth_fail_max: int = 10  # failed auths per client IP per AUTH_FAIL_WINDOW_S before 429
    auth_fail_window_s: float = 60.0
    # Client IP for the auth-failure limiter: 0 = the socket peer (as uvicorn reports it); N >= 1 =
    # the N-th X-Forwarded-For entry from the right (the one our N-th trusted proxy appended).
    # Render: 1 (its proxy appends the connecting address; anything left of it is client-chosen).
    auth_trusted_proxy_hops: int = 0
    # FastAPI's /docs, /redoc and /openapi.json: off unless this is true (then behind auth).
    enable_api_docs: bool = False

    # Console API (B-10, CONTRACTS C6, C7)
    console_lock_wait_s: float = 10.0  # takeover, hand-back, ops send: bounded conversation-lock wait
    sla_first_contact_min: float = 30.0  # first contact due at Shipment.attempted_at + this (C6.3.1)
    sla_resolve_min: float = 120.0  # resolve due at first_contact_at + this (C6.3.1)
    rto_cost_inr: int = 175  # reverse-logistics cost per RTO, midpoint of the brief's 150-200 (C6.3.1)
    message_cost_inr: float = 0.0  # per agent message (0 for web chat; the WhatsApp utility rate in production)
    sse_poll_s: float = 0.5  # the stream tails new rows this often (C7.1)
    sse_lookback_s: float = 60.0  # rows created this recently are re-read every poll (late commits, C7.1)
    sse_heartbeat_s: float = 15.0  # ": ping" comment interval
    # Extra origins accepted by the console CSRF Origin check (C6.1), comma-separated. Empty in
    # production. Local dev only, for a proxy that rewrites Host (e.g. "http://localhost:3000").
    csrf_trusted_origins: str = ""

    # Demo (B-11, CONTRACTS C8): play-customer on fresh sandbox NDRs with our TMS_API_KEY, paced.
    # Off by default; set it false for B-07 runs, the R-08 live run and the organisers' evaluation.
    enable_demo: bool = False
    demo_budget_per_min: int = 20  # demo TMS requests per rolling 60 s, per process: a create + 4 turns (D1(c) cap: 25)
    demo_min_interval_s: float = 20.0  # at most one demo create per this many seconds

    # Static frontend export (B-11, C3.11): served at / behind console auth when this directory
    # holds an index.html. Empty = not served. The Docker image sets /app/frontend/out.
    frontend_dir: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
