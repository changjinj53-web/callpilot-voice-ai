"""Runtime configuration, read from environment variables (.env is loaded automatically)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

try:  # python-dotenv is optional at runtime
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - trivial fallback
    def load_dotenv(*_args, **_kwargs):  # type: ignore[misc]
        return False


load_dotenv()


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return default if value is None else value.strip()


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name, "1" if default else "0").lower()
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Everything the agent needs, in one immutable object."""

    # Business identity
    business_name: str = "Hanok Grill"
    business_phone: str = "+82-2-555-0100"
    business_address: str = "42 Dosan-daero, Gangnam-gu, Seoul"
    manager_phone: str = ""  # escalation target; empty = take a message instead
    timezone: str = "Asia/Seoul"

    # Reservations model
    open_hour: int = 17
    close_hour: int = 22
    slot_minutes: int = 30
    table_turn_minutes: int = 90
    tables: int = 8
    seats_per_table: int = 4
    max_party: int = 8

    # Web server
    port: int = 8000
    public_base_url: str = ""  # e.g. https://your-subdomain.ngrok.app
    database_path: str = "callpilot.db"
    log_level: str = "INFO"

    # Twilio
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_phone_number: str = ""
    validate_signature: bool = True

    # ConversationRelay voice / speech
    tts_provider: str = "ElevenLabs"
    tts_voice: str = "cgSgspJ2msm6clMCkdW9"  # ElevenLabs "Jessica"
    relay_language: str = "en-US"
    welcome_greeting: str = (
        "Thanks for calling {business}. I'm Aria, the virtual host. "
        "I can book a table, check availability, or answer questions. How can I help?"
    )

    # LLM brain
    llm_provider: str = "simulator"  # simulator | openai | anthropic | gemini
    llm_model: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_timeout: float = 20.0
    llm_max_tool_steps: int = 5

    # Streaming feel
    token_delay_ms: int = 18

    # Behaviour switches
    sms_confirmation: bool = True
    allow_demo_endpoints: bool = True


def get_settings() -> Settings:
    """Build Settings from the environment. Missing values fall back to demo defaults."""
    tts_voices = {
        "ElevenLabs": _env("TTS_VOICE", "cgSgspJ2msm6clMCkdW9"),
        "Amazon": _env("TTS_VOICE", "Joanna"),
        "Google": _env("TTS_VOICE", "en-US-Journey-F"),
    }
    tts_provider = _env("TTS_PROVIDER", "ElevenLabs")
    defaults = Settings()
    provider = _env("LLM_PROVIDER", defaults.llm_provider).lower()
    default_models = {
        "openai": "gpt-4o-mini",
        "anthropic": "claude-sonnet-4-5",
        "gemini": "gemini-2.5-flash",
        "simulator": "simulator",
    }

    return Settings(
        business_name=_env("BUSINESS_NAME", defaults.business_name),
        business_phone=_env("BUSINESS_PHONE", defaults.business_phone),
        business_address=_env("BUSINESS_ADDRESS", defaults.business_address),
        manager_phone=_env("MANAGER_PHONE", ""),
        timezone=_env("BUSINESS_TIMEZONE", defaults.timezone),
        open_hour=_env_int("OPEN_HOUR", defaults.open_hour),
        close_hour=_env_int("CLOSE_HOUR", defaults.close_hour),
        slot_minutes=_env_int("SLOT_MINUTES", defaults.slot_minutes),
        table_turn_minutes=_env_int("TABLE_TURN_MINUTES", defaults.table_turn_minutes),
        tables=_env_int("TABLES", defaults.tables),
        seats_per_table=_env_int("SEATS_PER_TABLE", defaults.seats_per_table),
        max_party=_env_int("MAX_PARTY", defaults.max_party),
        port=_env_int("PORT", defaults.port),
        public_base_url=_env("PUBLIC_BASE_URL", "").rstrip("/"),
        database_path=_env("DATABASE_PATH", defaults.database_path),
        log_level=_env("LOG_LEVEL", defaults.log_level).upper(),
        twilio_account_sid=_env("TWILIO_ACCOUNT_SID", ""),
        twilio_auth_token=_env("TWILIO_AUTH_TOKEN", ""),
        twilio_phone_number=_env("TWILIO_PHONE_NUMBER", ""),
        validate_signature=_env_bool("VALIDATE_TWILIO_SIGNATURE", True),
        tts_provider=tts_provider,
        tts_voice=tts_voices.get(tts_provider, tts_voices["ElevenLabs"]),
        relay_language=_env("RELAY_LANGUAGE", defaults.relay_language),
        welcome_greeting=_env("WELCOME_GREETING", defaults.welcome_greeting),
        llm_provider=provider,
        llm_model=_env("LLM_MODEL", default_models.get(provider, "")),
        llm_base_url=_env("LLM_BASE_URL", defaults.llm_base_url).rstrip("/"),
        llm_api_key=_env("LLM_API_KEY", "") or _env("OPENAI_API_KEY", "") or _env("ANTHROPIC_API_KEY", ""),
        llm_timeout=_env_float("LLM_TIMEOUT", defaults.llm_timeout),
        llm_max_tool_steps=_env_int("LLM_MAX_TOOL_STEPS", defaults.llm_max_tool_steps),
        token_delay_ms=_env_int("TOKEN_DELAY_MS", defaults.token_delay_ms),
        sms_confirmation=_env_bool("SMS_CONFIRMATION", True),
        allow_demo_endpoints=_env_bool("ALLOW_DEMO_ENDPOINTS", True),
    )


@lru_cache(maxsize=1)
def cached_settings() -> Settings:
    return get_settings()
