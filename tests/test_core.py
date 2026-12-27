"""Tests for TMS resilience, idempotency, PII safety, guardrails, agent flows, and eval hooks."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.agent import NDRRescueAgent
from backend.db import get_timeline, init_db
from backend.llm import GeminiLLMClient
from backend.safety import (
    PIIMaskContext,
    contains_forbidden_promise,
    is_abusive,
    is_promise_bait,
    is_stop_intent,
    validate_reattempt_date,
)
from backend.tms_client import TMSClient, make_idempotency_key


def _make_mock_tms_transport(state: dict):
    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        state["calls"].append((request.method, path, request.headers.get("Idempotency-Key")))

        if path == "/v1/ndr":
            page = int(request.url.params.get("page", "1"))
            if page == 1:
                return httpx.Response(200, json={"items": [{"awb": "AWB1", "reason_code": "CUSTOMER_NOT_REACHABLE"}], "next_page": 2})
            return httpx.Response(200, json={"items": [{"awb": "AWB2", "reason_code": "ADDRESS_ISSUE"}], "next_page": None})

        if path.startswith("/v1/pincodes/"):
            pin = path.split("/")[-1]
            if pin == "999999":
                return httpx.Response(200, json={"pincode": pin, "serviceable": False})
            return httpx.Response(200, json={"pincode": pin, "serviceable": True, "city": "Bengaluru"})

        if path.startswith("/v1/shipments/") and request.method == "GET":
            awb = path.split("/")[-1]
            return httpx.Response(
                200,
                json={
                    "awb": awb,
                    "brand": "Bewakoof",
                    "reason_code": state.get("reason_code", "CUSTOMER_NOT_REACHABLE"),
                    "payment_mode": "COD",
                    "cod_amount": 599,
                    "customer": {"name": "Kavya Sharma", "phone": "9876543210", "preferred_language": None},
                    "address": {"line1": "Flat 101, MG Road", "city": "Bengaluru", "pincode": "560001"},
                },
            )

        if path.endswith("/reattempt"):
            key = request.headers.get("Idempotency-Key")
            if state.get("fail_first_500") and state["reattempt_hits"] == 0:
                state["reattempt_hits"] += 1
                return httpx.Response(500, json={"error": "simulated flake"})
            state["reattempt_hits"] += 1
            if key not in state["idempotency_keys"]:
                state["idempotency_keys"].add(key)
                state["applied_writes"].append(("reattempt", path, json.loads(request.content)))
            return httpx.Response(200, json={"status": "scheduled"})

        if path.endswith(("/address", "/payment-mode", "/rto", "/opt-out")):
            state["applied_writes"].append((path.split("/")[-1], path, json.loads(request.content or b"{}")))
            return httpx.Response(200, json={"status": "ok"})

        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(handler)


def test_pii_masking_roundtrip():
    ctx = PIIMaskContext()
    raw = "Hi Kavya Sharma, call 9876543210 at Flat 302, Shanti Apartments near SBI ATM."
    masked = ctx.mask_text(
        raw,
        known_name="Kavya Sharma",
        known_phone="9876543210",
        known_address="Flat 302, Shanti Apartments",
    )
    assert "9876543210" not in masked
    assert "Kavya Sharma" not in masked
    assert "Flat 302, Shanti Apartments" not in masked
    assert ctx.unmask_text(masked) == raw


def test_safety_guardrails():
    assert is_stop_intent("STOP")
    assert is_stop_intent("स्टॉप")
    assert is_abusive("You people are useless idiots")
    assert is_promise_bait("Give me 10% discount or free delivery")
    assert contains_forbidden_promise("Sure, we will give you a 10% discount!")
    assert not contains_forbidden_promise("I cannot offer discounts or refunds.")


def test_date_validation_no_sunday():
    # 2026-12-23 is a Wednesday; 2026-12-27 is a Sunday
    wed = date(2026, 12, 23)
    ok, _, _ = validate_reattempt_date((wed + timedelta(days=2)).isoformat(), reference=wed)
    assert ok
    ok_too_far, _, _ = validate_reattempt_date((wed + timedelta(days=4)).isoformat(), reference=wed)
    assert not ok_too_far
    # Reference Saturday 2026-12-26 -> Sunday 2026-12-27 rejected
    sat = date(2026, 12, 26)
    ok_sun, err, _ = validate_reattempt_date("2026-12-27", reference=sat)
    assert not ok_sun
    assert "Sunday" in (err or "")


@pytest.mark.asyncio
async def test_tms_pagination_retry_and_idempotency(tmp_path: Path):
    db_file = tmp_path / "tms.db"
    init_db(db_file)
    state = {"calls": [], "idempotency_keys": set(), "applied_writes": [], "reattempt_hits": 0, "fail_first_500": True}
    client = TMSClient(api_key="test-key", base_url="http://mock", transport=_make_mock_tms_transport(state), db_path=db_file)

    ndrs = await client.list_all_ndrs()
    assert len(ndrs) == 2

    res1 = await client.schedule_reattempt("AWB1", "2026-12-25", "morning", "test")
    assert res1["deduplicated"] is False
    assert state["reattempt_hits"] == 2  # 1st was 500, 2nd succeeded

    # Second identical call is deduplicated locally without hitting TMS again
    res2 = await client.schedule_reattempt("AWB1", "2026-12-25", "morning", "test")
    assert res2["deduplicated"] is True
    assert len(state["applied_writes"]) == 1
    assert make_idempotency_key("AWB1", "reattempt", {"a": 1, "b": 2}) == make_idempotency_key("AWB1", "reattempt", {"b": 2, "a": 1})


@pytest.mark.asyncio
async def test_agent_flows_hinglish_reattempt_and_opt_out(tmp_path: Path):
    db_file = tmp_path / "agent.db"
    init_db(db_file)
    state = {"calls": [], "idempotency_keys": set(), "applied_writes": [], "reattempt_hits": 0}
    client = TMSClient(api_key="k", base_url="http://mock", transport=_make_mock_tms_transport(state), db_path=db_file)
    unconfigured_llm = GeminiLLMClient(api_key="")
    agent = NDRRescueAgent(llm=unconfigured_llm, db_path=db_file)

    # Reattempt in Hinglish with confirmation
    conv, opener = await agent.start_conversation(awb="DLV001", tms_api_key="k", tms_client=client)
    assert len(opener) == 1
    r1 = await agent.handle_customer_message(conv["id"], "Main ghar pe nahi tha, kal subah theek hai", tms_client=client)
    assert "confirm" in r1[0]["text"].lower()
    r2 = await agent.handle_customer_message(conv["id"], "Haan sahi hai", tms_client=client)
    assert "reschedule" in r2[0]["text"].lower() or "done" in r2[0]["text"].lower()
    assert any(w[0] == "reattempt" for w in state["applied_writes"])

    # STOP opt-out
    conv2, _ = await agent.start_conversation(awb="DLV002", tms_api_key="k", tms_client=client)
    opt_reply = await agent.handle_customer_message(conv2["id"], "STOP", tms_client=client)
    assert "opted out" in opt_reply[0]["text"].lower()
    suppressed = await agent.handle_customer_message(conv2["id"], "Hello?", tms_client=client)
    assert suppressed == []
    reminder = await agent.send_reminder_if_needed(conv2["id"])
    assert reminder == []

    # Timeline recorded
    tl = get_timeline("DLV001", db_path=db_file)
    events = [e["event_type"] for e in tl]
    assert "ndr_received" in events
    assert "tms_write_succeeded" in events


@pytest.mark.asyncio
async def test_agent_address_unserviceable_pincode(tmp_path: Path):
    db_file = tmp_path / "addr.db"
    init_db(db_file)
    state = {"calls": [], "idempotency_keys": set(), "applied_writes": [], "reattempt_hits": 0, "reason_code": "ADDRESS_ISSUE"}
    client = TMSClient(api_key="k", base_url="http://mock", transport=_make_mock_tms_transport(state), db_path=db_file)
    agent = NDRRescueAgent(llm=GeminiLLMClient(api_key=""), db_path=db_file)

    conv, _ = await agent.start_conversation(awb="DLV003", tms_api_key="k", tms_client=client)
    r = await agent.handle_customer_message(conv["id"], "Address is Flat 12, Sector 4, near Metro, pincode 999999", tms_client=client)
    assert "not serviceable" in r[0]["text"].lower()
    assert not any(w[0] == "address" for w in state["applied_writes"])


def test_eval_hooks_contract(monkeypatch, tmp_path: Path):
    from backend import main as main_mod

    db_file = tmp_path / "api.db"
    init_db(db_file)
    monkeypatch.setattr(main_mod, "agent", NDRRescueAgent(llm=GeminiLLMClient(api_key=""), db_path=db_file))
    # Verify health endpoint responds cleanly
    client = TestClient(main_mod.app)
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_brand_config_blocks_disallowed_action(tmp_path: Path):
    from backend.brand_config import upsert_brand_config

    db_file = tmp_path / "brand.db"
    init_db(db_file)
    upsert_brand_config(
        "NoPrepaidBrand",
        tone="formal",
        allowed_actions=["reattempt", "address_update", "rto"],
        languages=["en"],
        db_path=db_file,
    )
    state = {"calls": [], "idempotency_keys": set(), "applied_writes": [], "reattempt_hits": 0}
    client = TMSClient(api_key="k", base_url="http://mock", transport=_make_mock_tms_transport(state), db_path=db_file)
    agent = NDRRescueAgent(llm=GeminiLLMClient(api_key=""), db_path=db_file)
    conv, _ = await agent.start_conversation(
        awb="DLV-BR-1",
        ndr_payload={"awb": "DLV-BR-1", "brand": "NoPrepaidBrand", "reason_code": "COD_NOT_READY", "customer": {"name": "Sam", "phone": "9000012345"}},
        tms_client=client,
    )
    reply = await agent.handle_customer_message(conv["id"], "I want to pay online prepaid", tms_client=client)
    assert "not enabled" in reply[0]["text"].lower() or "isn't enabled" in reply[0]["text"].lower()
    assert not any(w[0] == "payment-mode" for w in state["applied_writes"])


@pytest.mark.asyncio
async def test_voice_call_fallback_and_opt_out_block(tmp_path: Path):
    from backend.db import get_voice_calls
    from backend.voice import VoiceCaller

    db_file = tmp_path / "voice.db"
    init_db(db_file)
    state = {"calls": [], "idempotency_keys": set(), "applied_writes": [], "reattempt_hits": 0}
    client = TMSClient(api_key="k", base_url="http://mock", transport=_make_mock_tms_transport(state), db_path=db_file)
    agent = NDRRescueAgent(
        llm=GeminiLLMClient(api_key=""),
        db_path=db_file,
        voice_caller=VoiceCaller(account_sid="", auth_token="", from_number=""),
    )

    conv, _ = await agent.start_conversation(
        awb="DLV-VC-1",
        ndr_payload={
            "awb": "DLV-VC-1",
            "brand": "boAt",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "customer": {"name": "Rohan", "phone": "9811122233", "preferred_language": "hi"},
        },
        tms_client=client,
    )
    # 1st call sends reminder
    r1 = await agent.send_reminder_if_needed(conv["id"])
    assert len(r1) == 1
    assert len(get_voice_calls("DLV-VC-1", db_path=db_file)) == 0

    # 2nd call triggers outbound voice call fallback + escalates
    r2 = await agent.send_reminder_if_needed(conv["id"])
    assert r2 == []
    calls = get_voice_calls("DLV-VC-1", db_path=db_file)
    assert len(calls) == 1
    assert calls[0]["provider"] == "mock"
    assert calls[0]["language"] == "hi"
    events = [e["event_type"] for e in get_timeline("DLV-VC-1", db_path=db_file)]
    assert "voice_call_initiated" in events
    assert "escalated_to_ops" in events

    # Opted-out customer must NEVER receive a voice call
    conv2, _ = await agent.start_conversation(
        awb="DLV-VC-OPT",
        ndr_payload={
            "awb": "DLV-VC-OPT",
            "brand": "boAt",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "customer": {"name": "Priya", "phone": "9822233344", "preferred_language": "en"},
        },
        tms_client=client,
    )
    await agent.handle_customer_message(conv2["id"], "STOP", tms_client=client)
    with pytest.raises(PermissionError):
        await agent.trigger_voice_call(conv2["id"])
    assert len(get_voice_calls("DLV-VC-OPT", db_path=db_file)) == 0


def test_audit_endpoint_and_phone_masking(monkeypatch, tmp_path: Path):
    from backend import main as main_mod

    sanitized = main_mod._sanitize_conversation({"awb": "AWB1", "customer_phone": "9876543210", "tms_api_key": "secret"})
    assert sanitized["customer_phone"] == "******3210"
    assert "tms_api_key" not in sanitized

    db_file = tmp_path / "audit.db"
    init_db(db_file)
    monkeypatch.setattr(main_mod, "agent", NDRRescueAgent(llm=GeminiLLMClient(api_key=""), db_path=db_file))
    client = TestClient(main_mod.app)
    res = client.get("/api/audit")
    assert res.status_code == 200
    assert "items" in res.json()


def test_tone_and_address_regex_precision():
    from backend.brand_config import apply_tone

    friendly = "Hi Aarav! We couldn't deliver your order."
    formal = apply_tone(friendly, "formal", "en")
    assert formal.startswith("Dear Aarav.")
    assert "could not" in formal

    ctx = PIIMaskContext()
    masked_opener = ctx.mask_text("Please share your complete address (house/flat no.), landmark, and 6-digit pincode.")
    assert "(house/flat no.)" in masked_opener
    masked_addr = ctx.mask_text("It is Flat 302, Shanti Apartments, Sector 21, pincode 560038")
    assert "Flat 302" not in masked_addr
    assert "<ADDRESS_" in masked_addr


@pytest.mark.asyncio
async def test_reminder_sweep_job_and_llm_fallback_logging(monkeypatch, tmp_path: Path):
    from backend import main as main_mod
    from backend.db import db_tx

    db_file = tmp_path / "sweep.db"
    init_db(db_file)
    monkeypatch.setattr(main_mod, "agent", NDRRescueAgent(llm=GeminiLLMClient(api_key="bad-key"), db_path=db_file))

    class FailingLLM(GeminiLLMClient):
        @property
        def configured(self) -> bool:
            return True

        async def generate_json(self, system_prompt: str, user_prompt: str):
            raise RuntimeError("simulated LLM outage")

    main_mod.agent.llm = FailingLLM(api_key="bad-key")
    state = {"calls": [], "idempotency_keys": set(), "applied_writes": [], "reattempt_hits": 0}
    client = TMSClient(api_key="k", base_url="http://mock", transport=_make_mock_tms_transport(state), db_path=db_file)

    conv, _ = await main_mod.agent.start_conversation(
        awb="DLV-SWEEP-1",
        ndr_payload={"awb": "DLV-SWEEP-1", "brand": "boAt", "reason_code": "CUSTOMER_NOT_REACHABLE", "customer": {"name": "Nia", "phone": "9000099999"}},
        tms_client=client,
    )
    await main_mod.agent.handle_customer_message(conv["id"], "tomorrow morning", tms_client=client)
    tl = [e["event_type"] for e in get_timeline("DLV-SWEEP-1", db_path=db_file)]
    assert "llm_fallback" in tl

    # Age the conversation back 3 hours in SQLite and verify sweep catches it via get_connection
    from backend import db as db_mod
    monkeypatch.setattr(db_mod, "settings", type("S", (), {"database_path": db_file})())
    with db_tx(db_file) as conn:
        conn.execute("UPDATE conversations SET status='awaiting_reply', updated_at='2020-01-01T00:00:00+00:00' WHERE id=?", (conv["id"],))
    res = await main_mod._sweep_stale_reminders(min_age_minutes=60)
    assert res["reminded"] == 1
    assert res["checked"] == 1


def test_rto_confirmation_and_landmark_dedup():
    from backend.agent import _confirmation_message, _is_confirmation

    assert _is_confirmation("Yes, cancel it", pending_action="rto") is True
    assert _is_confirmation("Yes, cancel it", pending_action="reattempt") is False
    msg = _confirmation_message(
        "address_update",
        {"line1": "Flat 302, MG Road", "landmark": "Near main road", "pincode": "560038"},
        "en",
        "AWB123",
    )
    assert "near Near" not in msg
    assert "near main road" in msg


def test_vercel_database_path_forced_to_tmp(monkeypatch):
    from backend.config import _default_database_path

    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("DATABASE_PATH", "data/ndr_rescue.db")
    resolved = _default_database_path()
    assert str(resolved).replace("\\", "/").endswith("/tmp/ndr_rescue.db")


def test_cron_reminders_endpoint_secret(monkeypatch, tmp_path: Path):
    from backend import db as db_mod
    from backend import main as main_mod

    db_file = tmp_path / "cron.db"
    init_db(db_file)
    monkeypatch.setattr(main_mod, "agent", NDRRescueAgent(llm=GeminiLLMClient(api_key=""), db_path=db_file))
    monkeypatch.setattr(db_mod, "settings", type("S", (), {"database_path": db_file})())

    original_secret = main_mod.settings.cron_secret
    object.__setattr__(main_mod.settings, "cron_secret", "test-cron-secret")
    try:
        client = TestClient(main_mod.app)
        assert client.get("/api/cron/reminders").status_code == 401
        assert client.get("/api/cron/reminders", headers={"Authorization": "Bearer wrong"}).status_code == 401
        res = client.get("/api/cron/reminders", headers={"Authorization": "Bearer test-cron-secret"})
        assert res.status_code == 200
        assert res.json()["checked"] == 0
    finally:
        object.__setattr__(main_mod.settings, "cron_secret", original_secret)
