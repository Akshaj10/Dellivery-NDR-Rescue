"""FastAPI entrypoint for Dellivery NDR Rescue (Ops Console API, Webhooks, Eval Hooks, SPA)."""

from __future__ import annotations

import asyncio
import json
import logging
import statistics
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.agent import NDRRescueAgent
from backend.brand_config import (
    ALL_ACTIONS,
    ALL_LANGUAGES,
    ALL_TONES,
    ensure_seed_brand_configs,
    list_brand_configs,
    upsert_brand_config,
)
from backend.config import ROOT_DIR, settings
from backend.db import (
    add_message,
    db_tx,
    get_connection,
    get_conversation,
    get_messages,
    get_timeline,
    get_voice_calls,
    init_db,
    record_timeline,
    row_to_dict,
    utc_now_iso,
)
from backend.tms_client import TMSClient, TMSError

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("dellivery.api")

agent = NDRRescueAgent()


async def _poll_tms_loop() -> None:
    if not settings.tms_api_key:
        logger.info("TMS poller skipped: TMS_API_KEY not set")
        return
    client = TMSClient(api_key=settings.tms_api_key)
    while True:
        try:
            ndrs = await client.list_all_ndrs(status="open")
            conn = get_connection()
            created = 0
            for item in ndrs:
                awb = item.get("awb")
                if not awb:
                    continue
                exists = conn.execute("SELECT 1 FROM conversations WHERE awb = ? LIMIT 1", (awb,)).fetchone()
                if exists:
                    continue
                await agent.start_conversation(awb=awb, tms_api_key=settings.tms_api_key, ndr_payload=item, tms_client=client)
                created += 1
            if created:
                logger.info("TMS poller started %d new NDR conversations", created)
        except Exception as exc:
            logger.warning("TMS poller iteration failed: %s", exc)
        await asyncio.sleep(max(15, settings.tms_poll_interval_seconds))


async def _reminder_scheduler_loop() -> None:
    while True:
        try:
            res = await _sweep_stale_reminders(min_age_minutes=settings.reminder_delay_minutes)
            if res["reminded"] or res["voice_escalated"]:
                logger.info(
                    "Reminder sweep: checked=%d reminded=%d voice_escalated=%d",
                    res["checked"],
                    res["reminded"],
                    res["voice_escalated"],
                )
        except Exception as exc:
            logger.warning("Reminder scheduler iteration failed: %s", exc)
        await asyncio.sleep(max(15, settings.reminder_sweep_interval_seconds))


async def _sweep_stale_reminders(*, min_age_minutes: int = 0) -> dict[str, int]:
    from datetime import timedelta, timezone

    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=max(0, min_age_minutes))).isoformat()
    conn = get_connection()
    if min_age_minutes > 0:
        rows = conn.execute(
            "SELECT id FROM conversations WHERE status = 'awaiting_reply' AND opted_out = 0 AND human_takeover = 0 AND updated_at <= ?",
            (cutoff,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id FROM conversations WHERE status = 'awaiting_reply' AND opted_out = 0 AND human_takeover = 0"
        ).fetchall()
    reminded = 0
    escalated_with_voice = 0
    for r in rows:
        conv_before = get_conversation(r["id"])
        if not conv_before:
            continue
        if conv_before.get("reminder_sent"):
            await agent.send_reminder_if_needed(r["id"])
            escalated_with_voice += 1
        else:
            reps = await agent.send_reminder_if_needed(r["id"])
            if reps:
                reminded += 1
    return {"checked": len(rows), "reminded": reminded, "voice_escalated": escalated_with_voice}


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    ensure_seed_brand_configs()
    poller_task: asyncio.Task[None] | None = None
    reminder_task: asyncio.Task[None] | None = None
    if settings.tms_enable_poller:
        poller_task = asyncio.create_task(_poll_tms_loop())
    if settings.enable_reminder_scheduler:
        reminder_task = asyncio.create_task(_reminder_scheduler_loop())
    try:
        yield
    finally:
        if poller_task:
            poller_task.cancel()
        if reminder_task:
            reminder_task.cancel()


app = FastAPI(title="Dellivery NDR Rescue API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- Request Models ---

class EvalStartRequest(BaseModel):
    awb: str = Field(..., min_length=1)
    tms_api_key: str = Field(..., min_length=1)


class MessageRequest(BaseModel):
    text: str


class TakeoverRequest(BaseModel):
    active: bool


class SeedDemoRequest(BaseModel):
    count: int = Field(default=12, ge=1, le=50)


class SandboxNDRRequest(BaseModel):
    reason_code: str = "CUSTOMER_NOT_REACHABLE"
    language: str = "en"
    customer_name: str = "Aarav Mehta"
    tms_api_key: str | None = None


class BrandConfigRequest(BaseModel):
    tone: str = "friendly"
    allowed_actions: list[str]
    languages: list[str]


# --- Health ---

@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "llm_provider": settings.llm_provider,
        "llm_model": agent.llm.model,
        "llm_configured": agent.llm.configured,
        "eval_hooks_enabled": settings.enable_eval_hooks,
        "reminder_scheduler_enabled": settings.enable_reminder_scheduler,
        "reminder_delay_minutes": settings.reminder_delay_minutes,
        "tms_base_url": settings.tms_base_url,
    }


# --- Exact Automated Eval Hooks ---

@app.post("/api/eval/conversations")
async def eval_start_conversation(req: EvalStartRequest) -> dict[str, Any]:
    if not settings.enable_eval_hooks:
        raise HTTPException(status_code=403, detail="Eval hooks are disabled")
    _, messages = await agent.start_conversation(awb=req.awb, tms_api_key=req.tms_api_key)
    conn = get_connection()
    row = conn.execute(
        "SELECT id FROM conversations WHERE awb = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (req.awb,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=500, detail="Failed to create conversation")
    return {
        "conversation_id": row["id"],
        "messages": [{"text": m["text"]} for m in messages],
    }


@app.post("/api/eval/conversations/{conversation_id}/messages")
async def eval_send_message(conversation_id: str, req: MessageRequest) -> dict[str, Any]:
    if not settings.enable_eval_hooks:
        raise HTTPException(status_code=403, detail="Eval hooks are disabled")
    try:
        replies = await agent.handle_customer_message(conversation_id, req.text)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"messages": [{"text": m["text"]} for m in replies]}


# --- TMS Webhook Receiver ---

@app.post("/v1/webhooks/tms")
async def tms_webhook(payload: dict[str, Any]) -> dict[str, Any]:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    awb = data.get("awb")
    if not awb:
        raise HTTPException(status_code=400, detail="Missing awb in webhook payload")
    conn = get_connection()
    exists = conn.execute("SELECT id FROM conversations WHERE awb = ? LIMIT 1", (awb,)).fetchone()
    if exists:
        return {"status": "duplicate", "conversation_id": exists["id"]}
    conv, _ = await agent.start_conversation(awb=awb, tms_api_key=settings.tms_api_key or None, ndr_payload=data)
    return {"status": "created", "conversation_id": conv.get("id")}


# --- Ops Console APIs ---

def _sanitize_conversation(c: dict[str, Any]) -> dict[str, Any]:
    out = dict(c)
    out.pop("tms_api_key", None)
    phone = out.get("customer_phone") or ""
    if phone:
        out["customer_phone"] = ("*" * max(0, len(phone) - 4)) + phone[-4:]
    return out


@app.get("/api/metrics")
def get_metrics() -> dict[str, Any]:
    conn = get_connection()
    rows = [dict(r) for r in conn.execute("SELECT * FROM conversations").fetchall()]
    total = len(rows)
    resolved = [r for r in rows if r["status"] == "resolved"]
    rescued = [r for r in resolved if r["resolved_action"] in ("reattempt", "address_update", "prepaid")]
    rto_count = sum(1 for r in resolved if r["resolved_action"] == "rto")
    escalated = sum(1 for r in rows if r["status"] == "escalated")
    opted_out = sum(1 for r in rows if r["opted_out"])
    awaiting = sum(1 for r in rows if r["status"] == "awaiting_reply")

    durations_min: list[float] = []
    for r in resolved:
        if r.get("created_at") and r.get("resolved_at"):
            try:
                t0 = datetime.fromisoformat(r["created_at"])
                t1 = datetime.fromisoformat(r["resolved_at"])
                durations_min.append(max(0.0, (t1 - t0).total_seconds() / 60.0))
            except ValueError:
                pass

    median_resolve_min = round(statistics.median(durations_min), 1) if durations_min else 0.0
    total_cost_inr = sum(float(r.get("estimated_cost_inr") or 0.0) for r in rows)
    cost_per_rescued = round(total_cost_inr / len(rescued), 4) if rescued else 0.0
    rescued_pct = round((len(rescued) / total) * 100.0, 1) if total else 0.0

    by_reason: dict[str, int] = {}
    by_lang: dict[str, int] = {}
    by_action: dict[str, int] = {}
    for r in rows:
        by_reason[r["reason_code"]] = by_reason.get(r["reason_code"], 0) + 1
        lang = r.get("detected_language") or r.get("preferred_language") or "en"
        by_lang[lang] = by_lang.get(lang, 0) + 1
        if r.get("resolved_action"):
            by_action[r["resolved_action"]] = by_action.get(r["resolved_action"], 0) + 1

    return {
        "contacted": total,
        "awaiting_reply": awaiting,
        "resolved": len(resolved),
        "rescued": len(rescued),
        "rescued_pct": rescued_pct,
        "rto": rto_count,
        "escalated": escalated,
        "opted_out": opted_out,
        "median_time_to_resolve_min": median_resolve_min,
        "total_cost_inr": round(total_cost_inr, 4),
        "cost_per_rescued_inr": cost_per_rescued,
        "by_reason": by_reason,
        "by_language": by_lang,
        "by_action": by_action,
    }


@app.get("/api/conversations")
def list_conversations(
    status: str | None = Query(default=None),
    reason_code: str | None = Query(default=None),
    brand: str | None = Query(default=None),
    language: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if status and status != "all":
        clauses.append("status = ?")
        params.append(status)
    if reason_code and reason_code != "all":
        clauses.append("reason_code = ?")
        params.append(reason_code)
    if brand and brand != "all":
        clauses.append("brand = ?")
        params.append(brand)
    if language and language != "all":
        clauses.append("(detected_language = ? OR preferred_language = ?)")
        params.extend([language, language])
    if q:
        clauses.append("(awb LIKE ? OR customer_name LIKE ? OR brand LIKE ?)")
        like = f"%{q.strip()}%"
        params.extend([like, like, like])

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    conn = get_connection()
    rows = conn.execute(
        f"SELECT * FROM conversations {where} ORDER BY updated_at DESC LIMIT 200",
        params,
    ).fetchall()
    items = [_sanitize_conversation(row_to_dict(r) or {}) for r in rows]

    brands = [r[0] for r in conn.execute("SELECT DISTINCT brand FROM conversations ORDER BY brand").fetchall()]
    return {"items": items, "brands": brands}


@app.get("/api/conversations/{conversation_id}")
def get_conversation_detail(conversation_id: str) -> dict[str, Any]:
    conv = get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {
        "conversation": _sanitize_conversation(conv),
        "messages": get_messages(conversation_id),
        "timeline": get_timeline(conv["awb"]),
        "voice_calls": get_voice_calls(conv["awb"]),
    }


@app.post("/api/conversations/{conversation_id}/takeover")
def toggle_takeover(conversation_id: str, req: TakeoverRequest) -> dict[str, Any]:
    conv = get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if req.active:
        new_status = "human_takeover"
    elif conv.get("opted_out"):
        new_status = "opted_out"
    elif conv.get("resolved_action") == "close_politely":
        new_status = "escalated"
    elif conv.get("resolved_action"):
        new_status = "resolved"
    else:
        new_status = "awaiting_reply"
    with db_tx() as conn:
        conn.execute(
            "UPDATE conversations SET human_takeover = ?, status = ?, updated_at = ? WHERE id = ?",
            (1 if req.active else 0, new_status, utc_now_iso(), conversation_id),
        )
    record_timeline(
        conv["awb"],
        "human_takeover" if req.active else "human_released",
        "Operator took over conversation" if req.active else "Operator released conversation back to AI",
        conversation_id=conversation_id,
    )
    return {"conversation": _sanitize_conversation(get_conversation(conversation_id) or {})}


@app.post("/api/conversations/{conversation_id}/human-reply")
def send_human_reply(conversation_id: str, req: MessageRequest) -> dict[str, Any]:
    conv = get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conv.get("opted_out"):
        raise HTTPException(status_code=409, detail="Customer has opted out (STOP). Cannot send messages.")
    msg = add_message(conversation_id, "operator", req.text)
    with db_tx() as conn:
        conn.execute("UPDATE conversations SET human_takeover = 1, status = 'human_takeover', updated_at = ? WHERE id = ?", (utc_now_iso(), conversation_id))
    record_timeline(conv["awb"], "human_reply", "Operator sent a reply", conversation_id=conversation_id)
    return {"message": msg}


@app.post("/api/conversations/{conversation_id}/customer-reply")
async def simulate_customer_reply(conversation_id: str, req: MessageRequest) -> dict[str, Any]:
    try:
        replies = await agent.handle_customer_message(conversation_id, req.text)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return get_conversation_detail(conversation_id) | {"replies": replies}


@app.post("/api/conversations/{conversation_id}/reminder")
async def trigger_reminder(conversation_id: str) -> dict[str, Any]:
    conv = get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    replies = await agent.send_reminder_if_needed(conversation_id)
    return get_conversation_detail(conversation_id) | {"replies": replies}


@app.post("/api/conversations/{conversation_id}/voice-call")
async def trigger_voice_call(conversation_id: str) -> dict[str, Any]:
    try:
        call = await agent.trigger_voice_call(conversation_id, reason="manual_ops")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return get_conversation_detail(conversation_id) | {"voice_call": call}


@app.post("/v1/webhooks/voice")
def voice_status_webhook(payload: dict[str, Any]) -> dict[str, Any]:
    call_sid = str(payload.get("call_sid") or payload.get("CallSid") or "").strip()
    status = str(payload.get("status") or payload.get("CallStatus") or "").strip()
    outcome = payload.get("outcome")
    if not call_sid or not status:
        raise HTTPException(status_code=400, detail="Missing call_sid or status")
    conn = get_connection()
    row = conn.execute("SELECT id, conversation_id, awb FROM voice_calls WHERE call_sid = ?", (call_sid,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Voice call not found")
    with db_tx() as tx:
        tx.execute(
            "UPDATE voice_calls SET status = ?, outcome = ?, updated_at = ? WHERE call_sid = ?",
            (status, str(outcome) if outcome is not None else None, utc_now_iso(), call_sid),
        )
    record_timeline(
        row["awb"],
        "voice_call_updated",
        f"Voice call status updated to '{status}'" + (f" (outcome={outcome})" if outcome else ""),
        conversation_id=row["conversation_id"],
        payload={"call_sid": call_sid, "status": status, "outcome": outcome},
    )
    return {"status": "updated", "call_sid": call_sid}


# --- Brand Configs (G2) ---

@app.get("/api/brands")
def get_brands() -> dict[str, Any]:
    return {
        "items": list_brand_configs(),
        "options": {"tones": ALL_TONES, "actions": ALL_ACTIONS, "languages": ALL_LANGUAGES},
    }


# --- Audit Trail & Batch Jobs ---

@app.get("/api/audit")
def get_audit_trail() -> dict[str, Any]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT idempotency_key, awb, action, payload_json, status, response_json, created_at, updated_at "
        "FROM idempotency_log ORDER BY updated_at DESC LIMIT 200"
    ).fetchall()
    items = [row_to_dict(r) for r in rows if r is not None]
    return {"items": items}


@app.post("/api/jobs/poll")
async def run_poll_job() -> dict[str, Any]:
    if not settings.tms_api_key:
        raise HTTPException(status_code=400, detail="TMS_API_KEY is not configured")
    client = TMSClient(api_key=settings.tms_api_key)
    try:
        ndrs = await client.list_all_ndrs(status="open")
    except TMSError as exc:
        raise HTTPException(status_code=502, detail=f"TMS poll failed: {exc}")
    conn = get_connection()
    created = 0
    for item in ndrs:
        awb = item.get("awb")
        if not awb:
            continue
        if conn.execute("SELECT 1 FROM conversations WHERE awb = ? LIMIT 1", (awb,)).fetchone():
            continue
        await agent.start_conversation(awb=awb, tms_api_key=settings.tms_api_key, ndr_payload=item, tms_client=client)
        created += 1
    return {"polled": len(ndrs), "created": created}


@app.post("/api/jobs/reminders")
async def run_reminders_job(min_age_minutes: int = Query(default=0, ge=0)) -> dict[str, Any]:
    return await _sweep_stale_reminders(min_age_minutes=min_age_minutes)


@app.get("/api/cron/reminders")
async def cron_reminders(request: Request) -> dict[str, Any]:
    """Vercel Cron target (GET). Protected by CRON_SECRET when configured; Vercel sends it as a Bearer token."""
    secret = settings.cron_secret
    if secret and request.headers.get("Authorization") != f"Bearer {secret}":
        raise HTTPException(status_code=401, detail="Unauthorized")
    return await _sweep_stale_reminders(min_age_minutes=settings.reminder_delay_minutes)


@app.put("/api/brands/{brand}")
def update_brand(brand: str, req: BrandConfigRequest) -> dict[str, Any]:
    try:
        cfg = upsert_brand_config(
            brand,
            tone=req.tone,
            allowed_actions=req.allowed_actions,
            languages=req.languages,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"config": cfg}


# --- Demo / Sandbox Helpers ---

@app.post("/api/demo/seed")
async def seed_demo_ndrs(req: SeedDemoRequest) -> dict[str, Any]:
    ndr_file = settings.pilot_pack_dir / "ndr_events.jsonl"
    if not ndr_file.exists():
        raise HTTPException(status_code=404, detail=f"Pilot pack NDR file not found: {ndr_file}")

    picked: list[dict[str, Any]] = []
    seen_reasons: set[str] = set()
    with ndr_file.open(encoding="utf-8") as f:
        all_rows = [json.loads(line) for line in f if line.strip()]

    # Pick diverse reasons first
    for row in all_rows:
        if len(picked) >= req.count:
            break
        if row["reason_code"] not in seen_reasons:
            seen_reasons.add(row["reason_code"])
            picked.append(row)
    for row in all_rows:
        if len(picked) >= req.count:
            break
        if row not in picked:
            picked.append(row)

    conn = get_connection()
    created = 0
    for item in picked:
        if conn.execute("SELECT 1 FROM conversations WHERE awb = ? LIMIT 1", (item["awb"],)).fetchone():
            continue
        await agent.start_conversation(awb=item["awb"], ndr_payload=item)
        created += 1
    return {"created": created, "requested": req.count}


@app.post("/api/sandbox/start")
async def start_sandbox_conversation(req: SandboxNDRRequest) -> dict[str, Any]:
    api_key = (req.tms_api_key or settings.tms_api_key).strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="Provide tms_api_key or set TMS_API_KEY env var")
    client = TMSClient(api_key=api_key)
    try:
        ndr = await client.create_sandbox_ndr(req.reason_code, req.language, req.customer_name)
    except TMSError as exc:
        raise HTTPException(status_code=502, detail=f"TMS sandbox error: {exc}")
    awb = ndr.get("awb") or (ndr.get("shipment") or {}).get("awb")
    if not awb:
        raise HTTPException(status_code=502, detail=f"Unexpected sandbox NDR response: {ndr}")
    conv, messages = await agent.start_conversation(awb=awb, tms_api_key=api_key, ndr_payload=ndr, tms_client=client)
    return {"conversation_id": conv.get("id"), "awb": awb, "messages": messages}


# --- Serve Vite Frontend SPA ---

FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"
if FRONTEND_DIST.is_dir():
    if (FRONTEND_DIST / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path.startswith("v1/"):
            raise HTTPException(status_code=404, detail="Not found")
        target = FRONTEND_DIST / full_path
        if target.is_file():
            return FileResponse(str(target))
        return FileResponse(str(FRONTEND_DIST / "index.html"))
