"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    llm_provider: str = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip()

    tms_base_url: str = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net").rstrip("/")
    tms_api_key: str = os.getenv("TMS_API_KEY", "").strip()
    tms_rate_limit_per_min: int = int(os.getenv("TMS_RATE_LIMIT_PER_MIN", "28"))
    tms_poll_interval_seconds: int = int(os.getenv("TMS_POLL_INTERVAL_SECONDS", "60"))
    tms_enable_poller: bool = os.getenv("TMS_ENABLE_POLLER", "false").lower() in {"1", "true", "yes"}

    enable_eval_hooks: bool = os.getenv("ENABLE_EVAL_HOOKS", "true").lower() in {"1", "true", "yes"}

    pilot_pack_dir: Path = ROOT_DIR / os.getenv("PILOT_PACK_DIR", "1797841775583-dellivery_pack_v1.1")
    database_path: Path = ROOT_DIR / os.getenv("DATABASE_PATH", "data/ndr_rescue.db")
    reminder_delay_minutes: int = int(os.getenv("REMINDER_DELAY_MINUTES", "120"))
    enable_reminder_scheduler: bool = os.getenv("ENABLE_REMINDER_SCHEDULER", "true").lower() in {"1", "true", "yes"}
    reminder_sweep_interval_seconds: int = int(os.getenv("REMINDER_SWEEP_INTERVAL_SECONDS", "60"))


settings = Settings()
