import os
from functools import lru_cache
from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("*", mode="before")
    @classmethod
    def _strip_str(cls, v):
        return v.strip() if isinstance(v, str) else v

    sarvam_api_key: str = ""
    sarvam_stt_model: str = "saaras:v4"
    sarvam_tts_model: str = "bulbul:v4-flash"
    sarvam_tts_speaker: str = "shubh"
    sarvam_tts_sample_rate: int = 24000
    tts_chunk_chars: int = 1000          # keep well under provider per-request text limit

    voice_max_audio_bytes: int = 10 * 1024 * 1024
    voice_sync_max_seconds: float = 30.0  # Sarvam sync REST limit; longer -> batch API (phase 1b)
    voice_store_audio: bool = False
    voice_bucket: str = "voice-media"
    voice_retention_hours: int = 24

    supabase_url: str = ""
    supabase_service_key: str = ""
    db_backend: str = "auto"              # auto | sqlite | memory | supabase
    sqlite_db_path: str = "partsfinder.db"
    local_state_file: str = ""            # optional JSON persistence when using InMemoryRepo

    app_env: str = "dev"                  # dev | prod
    auth_mode: str = "local"              # local | supabase | disabled (dev only)
    auth_secret: str = ""                 # HMAC signing key for local JWT/bearer tokens
    admin_api_key: str = ""
    cors_origins: str = ""                # comma-separated
    cors_origin_regex: str = ""           # optional regex (e.g. https://.*\.onrender\.com)
    rate_limit_per_min: int = 60

    gemini_api_key: str = ""
    google_model: str = "gemini-3.5-flash-lite"
    google_maps_api_key: str = ""
    google_maps_demo_key: str = ""

    default_country_code: str = "91"
    initial_radius_km: float = 5.0
    max_radius_km: float = 10.0
    min_results: int = 3
    routes_top_n: int = 5
    quote_ttl_hours: int = 24
    default_partial_payment_pct: float = 20.0

    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""
    whatsapp_template_name: str = ""      # approved template, needed to message suppliers first
    whatsapp_template_lang: str = "en"

    enable_twilio_fallback: bool = False  # optional fallback only when Meta API is unavailable
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_whatsapp_number: str = ""      # e.g. whatsapp:+14155238886 or +14155238886
    twilio_sms_number: str = ""
    public_base_url: str = ""             # e.g. https://xxxx.ngrok-free.app (for webhook signature checks)
    twilio_min_interval_s: float = 3.0    # Twilio sandbox throughput limit (1 msg / 3s)

    payment_mode: str = "cashfree_sandbox"  # cashfree_sandbox | demo
    payment_webhook_secret: str = ""
    cashfree_client_id: str = ""
    cashfree_client_secret: str = ""
    cashfree_env: str = "sandbox"          # sandbox | production
    cashfree_api_version: str = "2023-08-01"

    @field_validator("payment_mode", mode="before")
    @classmethod
    def _validate_payment_mode(cls, v):
        val = (v or "cashfree_sandbox").strip().lower() if isinstance(v, str) else "cashfree_sandbox"
        if not val:
            return "cashfree_sandbox"
        if val not in ("demo", "cashfree_sandbox"):
            raise ValueError("PAYMENT_MODE must be 'demo' or 'cashfree_sandbox'")
        return val

    @model_validator(mode="after")
    def _fallback_render_url(self):
        if not self.public_base_url:
            self.public_base_url = os.getenv("RENDER_EXTERNAL_URL", "").strip()
        return self

    max_image_bytes: int = 8 * 1024 * 1024
    image_bucket: str = "part-images"


@lru_cache
def get_settings() -> Settings:
    return Settings()


SUPPORTED_TTS_LANGUAGES = {
    "hi-IN", "bn-IN", "kn-IN", "ml-IN", "mr-IN",
    "od-IN", "pa-IN", "ta-IN", "te-IN", "gu-IN", "en-IN",
}
DEFAULT_SPEAKERS = {lang: "shubh" for lang in SUPPORTED_TTS_LANGUAGES}
DEFAULT_SPEAKERS_V4 = {
    "en-IN": "shubh_en_narration",
    "hi-IN": "shubh_hi_customer",
    "mr-IN": "ishita_mr_conversational",
    "gu-IN": "bhavik_gu_conversation",
    "kn-IN": "chaitra_kn_conversation",
    "ta-IN": "gokul_ta_narration",
    "te-IN": "kavitha_te_conversation",
    "pa-IN": "anand_pa_conversation",
    "bn-IN": "arnab_bn_conversation",
    "ml-IN": "shubh_en_narration",
    "od-IN": "shubh_hi_customer",
}
