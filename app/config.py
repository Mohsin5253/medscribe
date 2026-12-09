"""Application settings, loaded from environment variables or a .env file."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # LLM (Groq)
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    llm_temperature: float = 0.1

    # Speech-to-text
    stt_provider: str = "groq"  # groq (hosted Whisper large-v3) | local (faster-whisper on this machine)
    groq_stt_model: str = "whisper-large-v3-turbo"  # or whisper-large-v3: slower, slightly better on Hindi
    # Languages spoken in consultations, comma-separated ISO codes. One code pins the language; several
    # let Whisper detect per segment, and a detection outside the list is retried as the first one.
    stt_languages: str = "en,hi"
    whisper_no_speech_threshold: float = 0.6  # drop segments Whisper thinks are not speech
    stt_context_chars: int = 300  # previous transcript passed to Whisper so each segment keeps the thread

    # Transcript polish: a fast LLM fixes punctuation and mis-heard medical terms in each segment
    transcript_cleanup: bool = True
    cleanup_model: str = "openai/gpt-oss-20b"

    # Interview assistant's voice. Sarvam AI gives natural Hindi and Indian English (female "Ritu" voices);
    # without SARVAM_API_KEY, Groq's English voice (if its terms are accepted) or the browser's voice is used.
    sarvam_api_key: str = ""
    sarvam_tts_model: str = "bulbul:v4-flash"
    sarvam_voice_hi: str = "ritu_hi_medical"
    sarvam_voice_en: str = "ritu_en_medical"
    sarvam_pace: float = 0.95
    sarvam_daily_char_limit: int = 5000  # ~₹10/day on bulbul:v4-flash; above it the free browser voice is used
    tts_model: str = "canopylabs/orpheus-v1-english"
    tts_voice: str = "tara"
    groq_stt_model_interview: str = "whisper-large-v3"  # interview answers: the most accurate model, both languages

    # Local faster-whisper (STT_PROVIDER=local; install requirements-local.txt)
    whisper_model: str = "large-v3-turbo"  # tiny.en | base.en | small.en | medium.en | large-v3-turbo
    whisper_device: str = "auto"  # auto | cpu | cuda
    whisper_compute_type: str = "int8"  # int8 on CPU, float16 on GPU
    whisper_beam_size: int = 5  # 1 is fastest; 5 is more accurate on drug names and numbers

    # Voice activity detection
    sample_rate: int = 16_000
    vad_aggressiveness: int = 2  # 0 (least) .. 3 (most aggressive at filtering non-speech)
    vad_frame_ms: int = 30
    vad_padding_ms: int = 300  # look-back window used to decide speech start
    vad_silence_ms: int = 700  # trailing silence that closes a segment
    vad_min_segment_s: float = 3.0  # shorter utterances wait for more speech, so Whisper gets context
    vad_long_silence_ms: int = 1500  # ...unless the pause is this long
    vad_min_speech_ms: int = 250  # segments with less speech than this are dropped as noise
    vad_max_segment_s: float = 25.0  # force-close very long segments

    # Storage
    database_path: str = str(Path(__file__).resolve().parent.parent / "data" / "medscribe.db")

    # Accounts and security
    allow_signup: bool = True  # anyone can create an account
    session_hours: int = 12  # sign-in lifetime (one clinic day)
    remembered_session_hours: int = 720  # 30 days when keeping a device signed in
    allowed_origins: str = ""  # extra comma-separated origins (e.g. behind a proxy with a different host)
    cookie_secure: bool = False  # set true when served over HTTPS
    max_session_minutes: int = 120  # a recording is stopped after this long
    daily_recording_minutes: int = 600  # per-user quota, protects the speech-to-text bill
    summaries_per_hour: int = 60  # per-user limit on LLM summary generation

    # Reports
    clinic_timezone: str = "Asia/Kolkata"  # visit times on PDF reports are shown in this zone

    # Logging
    log_level: str = "INFO"

    @property
    def extra_origins(self) -> set[str]:
        return {o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()}

    @property
    def languages(self) -> list[str]:
        return [code.strip().lower() for code in self.stt_languages.split(",") if code.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
