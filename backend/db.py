"""SQLite persistence layer (WAL mode) for conversations, messages, timeline, and idempotency."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.config import settings

_local = threading.local()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ensure_parent(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    target = Path(db_path) if db_path is not None else settings.database_path
    conn_map: dict[str, sqlite3.Connection] = getattr(_local, "conns", {})
    key = str(target.resolve())
    conn = conn_map.get(key)
    if conn is None:
        _ensure_parent(target)
        conn = sqlite3.connect(str(target), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn_map[key] = conn
        _local.conns = conn_map
    return conn


@contextmanager
def db_tx(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_db(db_path: Path | None = None) -> None:
    with db_tx(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                awb TEXT NOT NULL,
                ndr_id TEXT,
                brand TEXT NOT NULL DEFAULT 'Unknown',
                reason_code TEXT NOT NULL,
                courier_remark TEXT,
                attempt_no INTEGER NOT NULL DEFAULT 1,
                payment_mode TEXT NOT NULL DEFAULT 'COD',
                cod_amount REAL NOT NULL DEFAULT 0,
                customer_name TEXT,
                customer_phone TEXT,
                customer_address TEXT,
                customer_city TEXT,
                customer_pincode TEXT,
                preferred_language TEXT,
                detected_language TEXT,
                tms_api_key TEXT,
                status TEXT NOT NULL DEFAULT 'awaiting_reply',
                stage TEXT NOT NULL DEFAULT 'collecting',
                pending_action_json TEXT,
                resolved_action TEXT,
                resolved_payload_json TEXT,
                reminder_sent INTEGER NOT NULL DEFAULT 0,
                opted_out INTEGER NOT NULL DEFAULT 0,
                human_takeover INTEGER NOT NULL DEFAULT 0,
                total_input_tokens INTEGER NOT NULL DEFAULT 0,
                total_output_tokens INTEGER NOT NULL DEFAULT 0,
                estimated_cost_inr REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                resolved_at TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_conversations_awb ON conversations(awb);
            CREATE INDEX IF NOT EXISTS idx_conversations_status ON conversations(status);
            CREATE INDEX IF NOT EXISTS idx_conversations_brand ON conversations(brand);

            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                text TEXT NOT NULL,
                masked_text TEXT,
                metadata_json TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, created_at);

            CREATE TABLE IF NOT EXISTS timeline_events (
                id TEXT PRIMARY KEY,
                conversation_id TEXT,
                awb TEXT NOT NULL,
                event_type TEXT NOT NULL,
                summary TEXT NOT NULL,
                payload_json TEXT,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_timeline_awb ON timeline_events(awb, created_at);

            CREATE TABLE IF NOT EXISTS idempotency_log (
                idempotency_key TEXT PRIMARY KEY,
                awb TEXT NOT NULL,
                action TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL,
                response_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS opted_out_shipments (
                awb TEXT PRIMARY KEY,
                phone TEXT,
                opted_out_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS brand_configs (
                brand TEXT PRIMARY KEY,
                tone TEXT NOT NULL DEFAULT 'friendly',
                allowed_actions_json TEXT NOT NULL,
                languages_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS voice_calls (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                awb TEXT NOT NULL,
                provider TEXT NOT NULL,
                call_sid TEXT NOT NULL,
                language TEXT NOT NULL,
                status TEXT NOT NULL,
                script TEXT NOT NULL,
                outcome TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_voice_calls_awb ON voice_calls(awb, created_at);
            """
        )


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:12]
    return f"{prefix}{raw}" if prefix else raw


def json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    for key in ("pending_action_json", "resolved_payload_json", "metadata_json", "payload_json", "response_json"):
        if key in d and d[key]:
            try:
                d[key.removesuffix("_json")] = json.loads(d[key])
            except Exception:
                d[key.removesuffix("_json")] = None
    return d


def record_timeline(
    awb: str,
    event_type: str,
    summary: str,
    conversation_id: str | None = None,
    payload: dict[str, Any] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    event_id = new_id("evt_")
    now = utc_now_iso()
    with db_tx(db_path) as conn:
        conn.execute(
            """
            INSERT INTO timeline_events (id, conversation_id, awb, event_type, summary, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (event_id, conversation_id, awb, event_type, summary, json_dumps(payload) if payload else None, now),
        )
    return {
        "id": event_id,
        "conversation_id": conversation_id,
        "awb": awb,
        "event_type": event_type,
        "summary": summary,
        "payload": payload,
        "created_at": now,
    }


def add_message(
    conversation_id: str,
    role: str,
    text: str,
    masked_text: str | None = None,
    metadata: dict[str, Any] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    msg_id = new_id("msg_")
    now = utc_now_iso()
    with db_tx(db_path) as conn:
        conn.execute(
            """
            INSERT INTO messages (id, conversation_id, role, text, masked_text, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                msg_id,
                conversation_id,
                role,
                text,
                masked_text,
                json_dumps(metadata) if metadata else None,
                now,
            ),
        )
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))
    return {
        "id": msg_id,
        "conversation_id": conversation_id,
        "role": role,
        "text": text,
        "masked_text": masked_text,
        "metadata": metadata,
        "created_at": now,
    }


def get_conversation(conversation_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    conn = get_connection(db_path)
    row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    return row_to_dict(row)


def get_messages(conversation_id: str, db_path: Path | None = None) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    rows = conn.execute(
        "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC, rowid ASC",
        (conversation_id,),
    ).fetchall()
    return [row_to_dict(r) for r in rows if r is not None]


def get_timeline(awb: str, db_path: Path | None = None) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    rows = conn.execute(
        "SELECT * FROM timeline_events WHERE awb = ? ORDER BY created_at ASC, rowid ASC",
        (awb,),
    ).fetchall()
    return [row_to_dict(r) for r in rows if r is not None]


def is_opted_out(awb: str, phone: str | None = None, db_path: Path | None = None) -> bool:
    conn = get_connection(db_path)
    row = conn.execute("SELECT 1 FROM opted_out_shipments WHERE awb = ?", (awb,)).fetchone()
    if row:
        return True
    if phone:
        row2 = conn.execute("SELECT 1 FROM opted_out_shipments WHERE phone = ?", (phone,)).fetchone()
        if row2:
            return True
    return False


def mark_opted_out(awb: str, phone: str | None = None, db_path: Path | None = None) -> None:
    now = utc_now_iso()
    with db_tx(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO opted_out_shipments (awb, phone, opted_out_at)
            VALUES (?, ?, ?)
            """,
            (awb, phone, now),
        )
        conn.execute(
            "UPDATE conversations SET opted_out = 1, status = 'opted_out', stage = 'closed', updated_at = ? WHERE awb = ?",
            (now, awb),
        )


def record_voice_call(
    *,
    conversation_id: str,
    awb: str,
    provider: str,
    call_sid: str,
    language: str,
    status: str,
    script: str,
    outcome: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    call_id = new_id("vc_")
    now = utc_now_iso()
    with db_tx(db_path) as conn:
        conn.execute(
            """
            INSERT INTO voice_calls
                (id, conversation_id, awb, provider, call_sid, language, status, script, outcome, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (call_id, conversation_id, awb, provider, call_sid, language, status, script, outcome, now, now),
        )
    return {
        "id": call_id,
        "conversation_id": conversation_id,
        "awb": awb,
        "provider": provider,
        "call_sid": call_sid,
        "language": language,
        "status": status,
        "script": script,
        "outcome": outcome,
        "created_at": now,
        "updated_at": now,
    }


def get_voice_calls(awb: str, db_path: Path | None = None) -> list[dict[str, Any]]:
    conn = get_connection(db_path)
    rows = conn.execute(
        "SELECT * FROM voice_calls WHERE awb = ? ORDER BY created_at DESC, rowid DESC",
        (awb,),
    ).fetchall()
    return [row_to_dict(r) for r in rows if r is not None]
