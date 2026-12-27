"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT_DIR = Path(__file__).resolve().parent.parent


def _default_database_path() -> Path:
    """Resolve SQLite path; on Vercel force /tmp (function filesystem is read-only elsewhere)."""
    raw = os.getenv("DATABASE_PATH", "").strip()
    if os.getenv("VERCEL"):
        candidate = Path(raw) if raw else Path()
        return candidate if candidate.is_absolute() else Path("/tmp/ndr_rescue.db")
    return ROOT_DIR / (raw or "data/ndr_rescue.db")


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
    # Vercel Functions have a read-only filesystem except /tmp (see _default_database_path).
    database_path: Path = _default_database_path()
    reminder_delay_minutes: int = int(os.getenv("REMINDER_DELAY_MINUTES", "120"))
    # Background loops cannot sweep reliably inside frozen serverless invocations; on Vercel the sweep runs via Cron (GET /api/cron/reminders) instead.
    enable_reminder_scheduler: bool = os.getenv("ENABLE_REMINDER_SCHEDULER", "false" if os.getenv("VERCEL") else "true").lower() in {"1", "true", "yes"}
    reminder_sweep_interval_seconds: int = int(os.getenv("REMINDER_SWEEP_INTERVAL_SECONDS", "60"))
    cron_secret: str = os.getenv("CRON_SECRET", "").strip()


settings = Settings()
