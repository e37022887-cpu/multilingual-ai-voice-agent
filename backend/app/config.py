"""Application settings, read from environment variables or backend/.env."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Database ---------------------------------------------------------
    database_url: str = "sqlite+aiosqlite:///./voice_agent.db"
    auto_create_tables: bool = True  # dev convenience; use `alembic upgrade head` in production

    # --- Agent brain --------------------------------------------------------
    # auto   -> Claude when ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN is set (with Ollama backup if running),
    #           otherwise Ollama if reachable, otherwise the offline mock
    # claude -> always Claude
    # ollama -> always Ollama
    # mock   -> rule-based offline brain (tests, demos without a key)
    brain_mode: Literal["auto", "claude", "ollama", "mock"] = "auto"
    anthropic_api_key: str | None = None
    llm_model: str = "claude-sonnet-5-5"  # live conversation turns
    llm_summary_model: str = "claude-haiku-5-5"  # summaries, history compression, retry fallback
    llm_effort: Literal["low", "medium", "high"] = "low"  # low keeps voice latency down
    # between_tools = no extended thinking (Sonnet 5.5 only); adaptive = model decides
    llm_thinking: Literal["between_tools", "adaptive"] = "between_tools"
    llm_server_fallback: bool = True  # server-side refusal fallback (beta)
    llm_first_token_timeout_s: float = 6.0
    llm_total_timeout_s: float = 20.0
    llm_max_retries: int = 2
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    ollama_first_token_timeout_s: float = 30.0
    ollama_total_timeout_s: float = 60.0

    # --- Persona / business ------------------------------------------------
    agent_gender: Literal["female", "male"] = "female"  # picks the voice and Hindi grammar
    agent_name: str = ""  # empty = Priya (female) or Arjun (male)
    company_name: str = "Horizon Realty"
    business_context: str = (
        "Horizon Realty sells residential apartments and villas in Pune, Mumbai and Bengaluru. "
        "Typical inventory: 1BHK to 4BHK apartments from INR 35 lakh to INR 3 crore, and villas "
        "from INR 1.5 crore. Site visits are free and can be booked any day 10am-7pm."
    )
    timezone: str = "Asia/Kolkata"
    callback_start_hour: int = 9  # experts call back between these local hours
    callback_end_hour: int = 20

    # --- Conversation control ----------------------------------------------
    history_window_turns: int = 20  # verbatim turns kept in the prompt; older ones are compressed
    stt_min_confidence: float = 0.55
    max_clarify_retries: int = 2
    max_silence_reprompts: int = 2
    max_consecutive_off_topic: int = 3
    max_unresolved_clarification_asks: int = 2

    # --- Voice pipeline -------------------------------------------------------
    # auto: deepgram if DEEPGRAM_API_KEY is set, else browser (the page's Web Speech API sends text)
    # mock: accepts audio but never transcribes (tests); text can still be injected
    stt_provider: Literal["auto", "deepgram", "browser", "mock"] = "auto"
    deepgram_api_key: str | None = None
    deepgram_model: str = "nova-3"
    deepgram_language: str = "multi"  # multi = English/Hindi code-switching
    deepgram_endpointing_ms: int = 300  # silence that ends a phrase
    deepgram_utterance_end_ms: int = 1000  # backstop end-of-turn when endpointing misses
    deepgram_url: str = "wss://api.deepgram.com/v1/listen"
    # auto: sarvam if key, else elevenlabs if key, else browser speechSynthesis (browser calls only)
    tts_provider: Literal["auto", "sarvam", "elevenlabs", "browser", "mock"] = "auto"
    sarvam_api_key: str | None = None
    sarvam_model: str = "bulbul:v3"
    sarvam_speaker: str = ""  # empty = ishita (female) or shubh (male)
    sarvam_pace: float = 1.05
    # Hinglish replies are written in Roman script; an Indian-English voice reads them most naturally.
    sarvam_hinglish_language_code: str = "en-IN"
    sarvam_url: str = "https://api.sarvam.ai/text-to-speech"
    elevenlabs_api_key: str | None = None
    elevenlabs_voice_id: str = ""  # empty = a premade voice matching agent_gender
    elevenlabs_model: str = "eleven_v3_conversational"  # expressive, ~0.3 s to first audio
    elevenlabs_stability: float = 0.45
    elevenlabs_style: float = 0.2
    elevenlabs_speed: float = 1.0
    elevenlabs_url: str = "https://api.elevenlabs.io/v1/text-to-speech"
    tts_timeout_s: float = 8.0
    mock_tts_ms_per_char: int = 5  # test tone length; ~60 sounds like speech pace for demos
    sample_rate: int = 16000  # internal PCM16 mono rate; Twilio audio is converted to/from 8 kHz mu-law
    silence_timeout_s: float = 7.0
    vad_energy_threshold: float = 500.0  # RMS of PCM16; raised while the agent speaks (echo guard)
    vad_min_speech_ms: int = 150
    vad_hangover_ms: int = 400
    record_audio: bool = True

    # --- Twilio (optional) ------------------------------------------------------
    twilio_account_sid: str | None = None
    twilio_auth_token: str | None = None
    twilio_phone_number: str | None = None
    public_base_url: str | None = None  # e.g. https://abc123.ngrok.app, needed for Twilio webhooks
    twilio_validate_signature: bool = True

    # --- Misc ----------------------------------------------------------------
    storage_dir: str = "./storage"
    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]

    # --- Public deployment (on when ADMIN_PASSWORD is set) ---------------------------------
    admin_password: str | None = None  # protects the dashboard and data APIs
    session_secret: str | None = None  # signs cookies; defaults to a value derived from ADMIN_PASSWORD
    public_calls_per_hour: int = 8  # per visitor IP
    public_max_concurrent_calls: int = 4
    public_max_call_seconds: int = 300
    public_max_text_chars: int = 400  # typed or recognized text per turn
    tts_daily_char_budget: int = 40000  # paid TTS characters per day before falling back to the browser voice

    @model_validator(mode="after")
    def _persona_defaults(self) -> "Settings":
        from app.agent.persona import DEFAULT_NAME, ELEVENLABS_VOICE, SARVAM_SPEAKER

        self.agent_name = self.agent_name or DEFAULT_NAME[self.agent_gender]
        self.sarvam_speaker = self.sarvam_speaker or SARVAM_SPEAKER[self.agent_gender]
        self.elevenlabs_voice_id = self.elevenlabs_voice_id or ELEVENLABS_VOICE[self.agent_gender]
        return self

    @property
    def use_claude(self) -> bool:
        if self.brain_mode == "claude":
            return True
        if self.brain_mode in ("mock", "ollama"):
            return False
        return bool(
            self.anthropic_api_key
            or os.environ.get("ANTHROPIC_API_KEY")
            or os.environ.get("ANTHROPIC_AUTH_TOKEN")
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
