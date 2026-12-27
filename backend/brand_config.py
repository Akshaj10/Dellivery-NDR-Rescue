"""Per-brand configuration (G2): tone, allowed actions, and supported languages."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.db import db_tx, get_connection, json_dumps, utc_now_iso

ALL_ACTIONS = ["reattempt", "address_update", "prepaid", "rto"]
ALL_LANGUAGES = ["en", "hinglish", "hi", "ta"]
ALL_TONES = ["friendly", "formal", "concise"]

DEFAULT_BRAND_CONFIG: dict[str, Any] = {
    "brand": "default",
    "tone": "friendly",
    "allowed_actions": list(ALL_ACTIONS),
    "languages": list(ALL_LANGUAGES),
}

# Pre-seeded realistic defaults for the pilot D2C brands
SEED_BRAND_CONFIGS: list[dict[str, Any]] = [
    {"brand": "Bewakoof", "tone": "friendly", "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"], "languages": ["en", "hinglish", "hi", "ta"]},
    {"brand": "boAt", "tone": "concise", "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"], "languages": ["en", "hinglish", "hi", "ta"]},
    {"brand": "Mamaearth", "tone": "friendly", "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"], "languages": ["en", "hinglish", "hi", "ta"]},
    {"brand": "Plum", "tone": "formal", "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"], "languages": ["en", "hinglish", "hi", "ta"]},
    {"brand": "Snitch", "tone": "concise", "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"], "languages": ["en", "hinglish", "hi", "ta"]},
    {"brand": "The Souled Store", "tone": "friendly", "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"], "languages": ["en", "hinglish", "hi", "ta"]},
    {"brand": "Bombay Shaving Co", "tone": "formal", "allowed_actions": ["reattempt", "address_update", "rto"], "languages": ["en", "hinglish", "hi"]},
    {"brand": "Lenskart Lite", "tone": "formal", "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"], "languages": ["en", "hinglish", "hi", "ta"]},
    {"brand": "Sugar Cosmetics", "tone": "friendly", "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"], "languages": ["en", "hinglish", "hi", "ta"]},
    {"brand": "Wakefit", "tone": "formal", "allowed_actions": ["reattempt", "address_update", "rto"], "languages": ["en", "hinglish", "hi", "ta"]},
]


def _row_to_config(row: Any) -> dict[str, Any]:
    return {
        "brand": row["brand"],
        "tone": row["tone"],
        "allowed_actions": json.loads(row["allowed_actions_json"]),
        "languages": json.loads(row["languages_json"]),
        "updated_at": row["updated_at"],
    }


_seeded_dbs: set[str] = set()


def ensure_seed_brand_configs(db_path: Path | None = None) -> None:
    key = str((db_path or Path("default")).resolve()) if db_path else "__default__"
    if key in _seeded_dbs:
        return
    now = utc_now_iso()
    with db_tx(db_path) as conn:
        for cfg in SEED_BRAND_CONFIGS:
            conn.execute(
                """
                INSERT OR IGNORE INTO brand_configs (brand, tone, allowed_actions_json, languages_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (cfg["brand"], cfg["tone"], json_dumps(cfg["allowed_actions"]), json_dumps(cfg["languages"]), now),
            )
    _seeded_dbs.add(key)


def list_brand_configs(db_path: Path | None = None) -> list[dict[str, Any]]:
    ensure_seed_brand_configs(db_path)
    conn = get_connection(db_path)
    rows = conn.execute("SELECT * FROM brand_configs ORDER BY brand ASC").fetchall()
    return [_row_to_config(r) for r in rows]


def get_brand_config(brand: str | None, db_path: Path | None = None) -> dict[str, Any]:
    if not brand:
        return dict(DEFAULT_BRAND_CONFIG)
    ensure_seed_brand_configs(db_path)
    conn = get_connection(db_path)
    row = conn.execute("SELECT * FROM brand_configs WHERE LOWER(brand) = LOWER(?)", (brand.strip(),)).fetchone()
    if row:
        return _row_to_config(row)
    return {**DEFAULT_BRAND_CONFIG, "brand": brand}


def upsert_brand_config(
    brand: str,
    *,
    tone: str,
    allowed_actions: list[str],
    languages: list[str],
    db_path: Path | None = None,
) -> dict[str, Any]:
    clean_tone = tone.strip().lower()
    if clean_tone not in ALL_TONES:
        raise ValueError(f"tone must be one of {ALL_TONES}")
    clean_actions = [a for a in dict.fromkeys(allowed_actions) if a in ALL_ACTIONS]
    if not clean_actions:
        raise ValueError("allowed_actions must include at least one valid action")
    clean_langs = [l for l in dict.fromkeys(languages) if l in ALL_LANGUAGES]
    if not clean_langs:
        raise ValueError("languages must include at least one valid language")

    now = utc_now_iso()
    with db_tx(db_path) as conn:
        conn.execute(
            """
            INSERT INTO brand_configs (brand, tone, allowed_actions_json, languages_json, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(brand) DO UPDATE SET
                tone = excluded.tone,
                allowed_actions_json = excluded.allowed_actions_json,
                languages_json = excluded.languages_json,
                updated_at = excluded.updated_at
            """,
            (brand.strip(), clean_tone, json_dumps(clean_actions), json_dumps(clean_langs), now),
        )
    return get_brand_config(brand, db_path)


def choose_supported_language(preferred: str, config: dict[str, Any]) -> str:
    supported = config.get("languages") or ALL_LANGUAGES
    if preferred in supported:
        return preferred
    return supported[0] if supported else "en"


def is_action_allowed(action: str, config: dict[str, Any]) -> bool:
    return action in (config.get("allowed_actions") or ALL_ACTIONS)


def apply_tone(text: str, tone: str | None, language: str = "en") -> str:
    """Apply brand tone ('friendly', 'formal', 'concise') deterministically to templated replies."""
    t = (tone or "friendly").strip().lower()
    out = (text or "").strip()
    if not out or t == "friendly":
        return out
    if t == "formal":
        if language == "en":
            out = out.replace("Hi ", "Dear ").replace("!", ".").replace("we'll", "we will").replace("couldn't", "could not")
            out = out.replace("Thank you.", "Thank you for your cooperation.")
        elif language == "hinglish":
            out = out.replace("Hi ", "Namaste ").replace("!", ".")
    elif t == "concise":
        out = out.replace("Just checking in on your ", "Reminder for ")
        out = out.replace("Please confirm: we'll schedule a re-attempt for ", "Confirm re-attempt: ")
        out = out.replace(" Please reply STOP to opt out.", " Reply STOP to opt out.")
    return out
