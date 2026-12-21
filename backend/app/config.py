from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite:///./ndr_rescue.db"

    # TMS
    tms_base_url: str = "http://localhost:8001"
    tms_api_key: str = ""  # our own key: poller and webhook tenant (the eval hooks don't need it)
    tms_rate_limit_per_min: int = 30
    tms_max_retries: int = 5
    tms_timeout_s: float = 10.0
    poll_interval_s: int = 60
    # Host polling is off unless switched on explicitly (D1(e)); it also needs tms_api_key.
    poll_enabled: bool = False

    # Test hooks for the organisers' automated tests
    enable_eval_hooks: bool = False

    # Webhook router is mounted only when this is set (R-00 F16)
    webhook_secret: str = ""

    # Secret for app.safety.pii.phone_hmac (OptOut.phone_hmac); empty -> no HMAC is stored
    phone_hmac_secret: str = ""

    # Agent
    reminder_after_min: float = 30.0
    timezone: str = "Asia/Kolkata"
    # Customer-facing support contact (abuse_close template). Set the real one via env.
    ops_contact: str = "Dellivery support"

    # LLM (rules-only when provider is "none")
    llm_provider: str = "none"  # none | gemini | openai
    llm_model: str = "gemini-2.5-flash-lite"
    gemini_api_key: str = ""
    openai_api_key: str = ""

    # Console
    cors_origins: str = "*"


@lru_cache
def get_settings() -> Settings:
    return Settings()
