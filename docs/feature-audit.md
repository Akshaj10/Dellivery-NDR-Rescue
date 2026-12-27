# Dellivery NDR Rescue — Honest Feature Audit

**Audit Date:** 2026-12-27  
**Scope:** End-to-end verification of `M1–M6`, `G1–G2`, and `Bonus` features without modifying code.  
**Classification Legend:**
- `VERIFIED`: Demonstrated working end-to-end (UI/API → backend → persistence/external integration).
- `PARTIALLY WORKING`: Core workflow works, but one or more live paths, edge cases, or integrations are incomplete/unverified.
- `MOCKED`: End-to-end flow runs, but external integration uses simulated/mocked execution in the current environment.
- `CODE ONLY`: Implementation exists but is not connected to a usable workflow.
- `MISSING`: No meaningful implementation found.

---

## 1. Executive Summary Scorecard

| ID | Requirement | Classification | Honest Assessment |
| :--- | :--- | :--- | :--- |
| **M1** | Discovery note (`docs/discovery.md`, ≤ 2 pages) | **VERIFIED** | 73-line doc covering users, baseline process, measurable targets, scope/non-scope, and risks. |
| **M2** | TMS integration (retries, backoff, rate limit, pagination, idempotency) | **VERIFIED** | Verified in `pytest` (mocked 500s/pagination/idempotency) and live against TMS sandbox (`POST /v1/sandbox/ndr`, `POST /reattempt` → `200 OK`). |
| **M3** | Conversation agent (openers, 4 langs, structured outcome, confirm, 1 reminder, abuse close) | **PARTIALLY WORKING** | Rule-based state machine, confirmation, 1-reminder limit, and abuse close work; however, live Gemini returned `404` on `gemini-2.5-flash` (fallback used), reminders require manual/job trigger, and only `reattempt` was tested live against TMS. |
| **M4** | Write-back and per-shipment timeline | **PARTIALLY WORKING** | Timeline (`timeline_events`) and `idempotency_log` persist and render; `reattempt` succeeded live (`200 OK`), while `address_update` and `rto` write-backs were only verified against mocked TMS (or failed `404` on offline `DLVSAMPLE*` AWBs). |
| **M5** | Ops console (filters, conversation view, human takeover, metrics) | **VERIFIED** | Verified via live browser QA (`http://127.0.0.1:8000`): KPIs, filters/search, WhatsApp chat, takeover/release/reply, timeline, Brand Config, and Audit Trail endpoint. |
| **M6** | Safety (PII masking in prompts/logs, no-promise guardrail, `STOP` opt-out) | **VERIFIED** | Verified in `pytest` and live browser QA: placeholder masking, `******1521` API phone masking, refund/discount refusal, and `STOP` suppression across chat/reminders/voice. |
| **G1** | Eval harness on 300 conversations + ₹ cost per rescued shipment | **PARTIALLY WORKING** | Harness runs all 300 conversations and computes accuracy + projected ₹ cost, but has only been run in `--offline` fallback mode (`actual_cost_inr = 0.0`) and `docs/eval_report.md` still reflects an older Friday run (`250/300`) before the Wednesday date-pin fix. |
| **G2** | Config per brand (tone, allowed actions, languages) | **PARTIALLY WORKING** | `allowed_actions`, `languages`, DB persistence, `/api/brands`, and UI Brand Config tab work; `tone` only affects Gemini prompts and has no effect in offline rule-based fallback mode. |
| **Bonus 1** | Pincode serviceability check | **PARTIALLY WORKING** | `GET /v1/pincodes/{pincode}` and unserviceable rejection work in `pytest` and `eval/run_eval.py` (mocked TMS), not yet exercised on a live sandbox `ADDRESS_ISSUE` AWB. |
| **Bonus 2** | Replies in Tamil or Hindi script | **VERIFIED** | Native Devanagari (`hi`) and Tamil (`ta`) detection and replies verified in `safety.py`, `agent.py`, `pytest`, and `eval/run_eval.py`. |
| **Bonus 3** | Outbound voice call for non-reply customers | **MOCKED** | Full flow (`VoiceCaller`, `voice_calls` DB, auto-trigger after 1 reminder, Ops UI button/panel, `STOP` block) works end-to-end, but runs in simulated `mock` mode (`MOCK-CA-*`) without Twilio credentials. |

---

## 2. Detailed Requirement-by-Requirement Audit

### M1 — Discovery Note
- **Frontend:** N/A (documentation artifact).
- **Backend / Files:** `docs/discovery.md` (73 lines).
- **Database:** N/A.
- **External Integrations:** None.
- **Demoable:** Yes, readable directly in repo.
- **Test Data / Setup:** None.
- **Missing Pieces / Failure Cases:** None; covers all required topics within 2 pages.

### M2 — TMS Integration
- **Frontend:** Triggered indirectly via **New Sandbox NDR** (`POST /api/sandbox/start`) and customer confirmation turns; write-back status visible in **Audit Trail** tab (`GET /api/audit`).
- **Backend:** `backend/tms_client.py` (`SlidingWindowRateLimiter` capped at 28 req/min, `TMSClient._request` with exponential backoff + jitter on `429`/`5xx`/network errors, `list_all_ndrs` paginating `next_page`, `make_idempotency_key`, `_idempotent_write`), `backend/main.py` (`POST /v1/webhooks/tms`, `POST /api/jobs/poll`).
- **Database:** `idempotency_log` (`idempotency_key` PK, `awb`, `action`, `payload_json`, `status`, `response_json`).
- **External Integrations:** **Real** (`https://d2fx6o52qv8n2b.cloudfront.net`) when `TMS_API_KEY` is provided; **Mocked** (`httpx.MockTransport`) in `pytest`.
- **Demoable:** Yes (`POST /api/sandbox/start` + `POST /api/jobs/poll` + **Audit Trail** tab).
- **Test Data / Setup:** Valid `TMS_API_KEY` from `POST /v1/sandbox/tenants`.
- **Missing Pieces / Failure Cases:**
  - Offline sample AWBs (`DLVSAMPLE*` loaded via **Load Pilot NDRs**) do not exist in the personal TMS tenant and return `404` on write-back.
  - Background poller (`TMS_ENABLE_POLLER`) defaults to `false`; `TMSClient.register_webhook()` is implemented but not auto-registered on startup.

### M3 — Conversation Agent
- **Frontend:** Center WhatsApp-style chat pane in `frontend/src/App.tsx` (Customer simulator + AI Assistant bubbles + `Reminder` button).
- **Backend:** `backend/agent.py` (`NDRRescueAgent.start_conversation`, `handle_customer_message`, `send_reminder_if_needed`, `_rule_based_extract`, `_understand_turn`), `backend/llm.py` (`GeminiLLMClient`), `backend/safety.py`.
- **Database:** `conversations`, `messages`, `timeline_events`.
- **External Integrations:** **Real** Gemini REST API when `GEMINI_API_KEY` is valid and model exists; **Fallback** to `_rule_based_extract` when unconfigured or on API error.
- **Demoable:** Yes, interactively in the Ops Console or via `/api/eval/*`.
- **Test Data / Setup:** Pilot pack (`1797841775583-dellivery_pack_v1.1/ndr_events.jsonl`) or live sandbox NDR.
- **Missing Pieces / Failure Cases:**
  - Observed `404 NOT_FOUND` from Gemini when `.env` / earlier config used `gemini-2.5-flash`; `backend/config.py` now defaults to `gemini-3.5-flash-lite`, but a live `200 OK` Gemini turn has not yet been observed in logs.
  - Reminders are not scheduled automatically by a background timer (`REMINDER_DELAY_MINUTES` in `config.py` is unused by a scheduler); they require clicking **Reminder** or calling `POST /api/jobs/reminders`.
  - `_rule_based_extract` handles common English/Hinglish/Hindi/Tamil patterns, so unseen complex phrasing relies on live Gemini working.

### M4 — Write-Back and Timeline
- **Frontend:** Right **Outcome Summary** + **Shipment Timeline** panel and **Audit Trail** tab in `frontend/src/App.tsx`.
- **Backend:** `NDRRescueAgent._execute_writeback`, `record_timeline`, `get_timeline`, `POST /api/eval/conversations`, `POST /api/eval/conversations/{id}/messages`, `GET /api/audit`.
- **Database:** `timeline_events`, `idempotency_log`, `conversations` (`resolved_action`, `resolved_payload_json`, `resolved_at`).
- **External Integrations:** **Real** TMS sandbox for `reattempt` (`DLVS3613FA88` → `200 OK` observed); **Mocked** in `pytest` for `address_update`, `prepaid`, `rto`, `opt_out`.
- **Demoable:** Yes, on live sandbox AWBs (`New Sandbox NDR` button).
- **Test Data / Setup:** Live `TMS_API_KEY` + sandbox AWB.
- **Missing Pieces / Failure Cases:** `address_update`, `prepaid`, and `rto` write-backs have not yet been executed end-to-end against live sandbox AWBs (only `reattempt` and `opt_out` / `rto` `401`/`404` error handling were observed live).

### M5 — Ops Console
- **Frontend:** `frontend/src/App.tsx` (KPI strip, left filter/search sidebar, center WhatsApp chat + composer, right outcome/timeline/voice panel, **Brand Config** tab, **Audit Trail** tab).
- **Backend:** `GET /api/metrics`, `GET /api/conversations`, `GET /api/conversations/{id}`, `POST /api/conversations/{id}/takeover`, `POST /api/conversations/{id}/human-reply`, `POST /api/conversations/{id}/customer-reply`, `GET /api/audit`.
- **Database:** Reads/writes `conversations`, `messages`, `timeline_events`, `idempotency_log`.
- **External Integrations:** None required for UI rendering; TMS/Gemini invoked during customer turns.
- **Demoable:** Yes, verified via live browser QA on `http://127.0.0.1:8000`.
- **Test Data / Setup:** Click **Load Pilot NDRs** or **New Sandbox NDR**.
- **Missing Pieces / Failure Cases:** UI polls on user action/refresh rather than WebSockets/SSE; newly added **Audit Trail** tab and **New Sandbox NDR** button are unit-tested (`test_audit_endpoint_and_phone_masking`) and built, but not yet clicked in browser QA.

### M6 — Safety
- **Frontend:** **Show PII Masked** / **PII Masked View** toggle in chat header; disabled **Reminder** / **Voice Call** buttons when opted out.
- **Backend:** `backend/safety.py` (`PIIMaskContext`, `mask_dict_for_log`, `is_stop_intent`, `is_abusive`, `is_promise_bait`, `contains_forbidden_promise`, `validate_reattempt_date`), `backend/main.py` (`_sanitize_conversation`).
- **Database:** `messages.masked_text`, `opted_out_shipments`, `conversations.opted_out`.
- **External Integrations:** `POST /v1/shipments/{awb}/opt-out` (mocked in `pytest`, live `401` observed when `TMS_API_KEY` was empty; local opt-out still enforced).
- **Demoable:** Yes, verified in browser QA (`STOP`, refund bait, PII toggle).
- **Test Data / Setup:** Any open conversation.
- **Missing Pieces / Failure Cases:** `ADDRESS_LINE_RE` in `backend/safety.py` occasionally masks generic words like `(house/flat no.)` in the AI's own opener when toggled to masked view (cosmetic over-masking, safe for privacy).

### G1 — Eval Harness & ₹ Cost per Rescued Shipment
- **Frontend:** KPI card `₹ Cost / Rescued` in `frontend/src/App.tsx`; no UI trigger for the batch eval script.
- **Backend / Scripts:** `eval/run_eval.py`, `backend/llm.py` (`estimate_cost_inr`), outputs `docs/eval_report.md` and `eval/latest_results.json`.
- **Database:** Uses an isolated temporary SQLite DB per eval run.
- **External Integrations:** **Mocked** TMS (`_make_eval_tms`), **Offline** LLM in `--offline` mode.
- **Demoable:** Yes via CLI (`python eval/run_eval.py --offline`).
- **Test Data / Setup:** `1797841775583-dellivery_pack_v1.1/sample_conversations.jsonl` (300 rows).
- **Missing Pieces / Failure Cases:**
  - `docs/eval_report.md` currently holds `250/300 (83.33%)` from the earlier Friday run before `EVAL_TODAY` was pinned to Wednesday (`2026-12-23`); the re-run after pinning was canceled, so the 300/300-target re-run has not completed.
  - Has not been run with live Gemini API calls yet (`actual_cost_per_rescued_inr` is `0.0000`; `₹0.0237` is a token-based projection).

### G2 — Config Per Brand
- **Frontend:** **Brand Config** tab in `frontend/src/App.tsx`.
- **Backend:** `backend/brand_config.py`, `GET /api/brands`, `PUT /api/brands/{brand}`, wired into `NDRRescueAgent`.
- **Database:** `brand_configs` table (pre-seeded for 10 pilot brands).
- **External Integrations:** None.
- **Demoable:** Yes, verified in browser QA and `test_brand_config_blocks_disallowed_action`.
- **Test Data / Setup:** Pre-seeded automatically on startup.
- **Missing Pieces / Failure Cases:** `tone` (`friendly` | `formal` | `concise`) is only passed into the Gemini prompt; when falling back to `_rule_based_extract` / canned templates, `tone` does not alter wording.

### Bonus 1 — Pincode Serviceability Check
- **Frontend:** Shown in Shipment Timeline (`pincode_checked`) and chat reply if unserviceable.
- **Backend:** `TMSClient.check_pincode`, called inside `NDRRescueAgent.handle_customer_message` (`intent == "address_update"`).
- **Database:** `timeline_events`.
- **External Integrations:** **Real** (`GET /v1/pincodes/{pincode}`) when `TMS_API_KEY` is set; **Mocked** in `pytest` and `eval/run_eval.py`.
- **Demoable:** Verified in `pytest` (`test_agent_address_unserviceable_pincode`) and `eval/run_eval.py` (11/11 bad pincodes rejected).
- **Missing Pieces / Failure Cases:** Not yet tested against a live `ADDRESS_ISSUE` sandbox AWB.

### Bonus 2 — Replies in Tamil or Hindi Script
- **Frontend:** Rendered natively in WhatsApp chat bubbles.
- **Backend:** `detect_script_language` in `backend/safety.py` (Unicode ranges `\u0900-\u097F` and `\u0B80-\u0BFF`), `OPENERS` / `CANNED` / confirmation & success templates in `backend/agent.py`.
- **Database:** `conversations.detected_language`, `messages.text`.
- **External Integrations:** None (works offline and with Gemini).
- **Demoable:** Yes, in Ops Console chat simulator.
- **Test Data / Setup:** Send Hindi (`कल सुबह`) or Tamil (`நாளை காலை`) text.
- **Missing Pieces / Failure Cases:** None for core templates; free-form Tamil/Hindi phrasing outside keyword patterns relies on live Gemini.

### Bonus 3 — Outbound Voice Call Fallback
- **Frontend:** **Voice Call** button in chat header and **Outbound Voice Calls** card in right sidebar (`frontend/src/App.tsx`).
- **Backend:** `backend/voice.py` (`VoiceCaller`), `NDRRescueAgent.trigger_voice_call` (auto-called on 2nd `send_reminder_if_needed`), `POST /api/conversations/{id}/voice-call`, `POST /v1/webhooks/voice`.
- **Database:** `voice_calls` table, `timeline_events` (`voice_call_initiated`, `voice_call_updated`).
- **External Integrations:** **Mocked** (`provider="mock"`, `MOCK-CA-*`) unless `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and `TWILIO_FROM_NUMBER` are provided.
- **Demoable:** Yes, verified in `pytest` and browser QA (2nd Reminder click triggered `MOCK-CA-AC57EA1F556B`).
- **Test Data / Setup:** None for mock mode; Twilio account + verified number for real PSTN calls.
- **Missing Pieces / Failure Cases:** No live Twilio call has been placed; `VoiceCaller` is one-way `<Say>` TwiML without interactive DTMF `<Gather>` webhook handling.

---

## 3. Requirement-to-Code Mapping

| Requirement | Frontend (`frontend/src/`) | Backend (`backend/`) | Persistence (`backend/db.py`) | Tests / Eval |
| :--- | :--- | :--- | :--- | :--- |
| **M1** | — | — | — | `docs/discovery.md` |
| **M2** | `App.tsx` (New Sandbox NDR, Audit tab) | `tms_client.py`, `main.py` (`/v1/webhooks/tms`, `/api/jobs/poll`) | `idempotency_log` | `tests/test_core.py::test_tms_pagination_retry_and_idempotency` |
| **M3** | `App.tsx` (Chat, Simulator, Reminder) | `agent.py`, `llm.py`, `safety.py` | `conversations`, `messages` | `tests/test_core.py::test_agent_flows_hinglish_reattempt_and_opt_out` |
| **M4** | `App.tsx` (Outcome Summary, Timeline, Audit) | `agent.py`, `main.py` (`/api/eval/*`, `/api/audit`) | `timeline_events`, `idempotency_log` | `tests/test_core.py::test_eval_hooks_contract`, `test_audit_endpoint_and_phone_masking` |
| **M5** | `App.tsx` (KPIs, Filters, Takeover) | `main.py` (`/api/metrics`, `/api/conversations*`) | `conversations`, `messages`, `timeline_events` | Verified in browser QA (`http://127.0.0.1:8000`) |
| **M6** | `App.tsx` (Show PII Masked toggle) | `safety.py`, `main.py` (`_sanitize_conversation`) | `messages.masked_text`, `opted_out_shipments` | `tests/test_core.py::test_pii_masking_roundtrip`, `test_safety_guardrails` |
| **G1** | `App.tsx` (`₹ Cost / Rescued` KPI) | `llm.py` (`estimate_cost_inr`) | `conversations.estimated_cost_inr` | `eval/run_eval.py`, `docs/eval_report.md` |
| **G2** | `App.tsx` (Brand Config tab) | `brand_config.py`, `agent.py`, `main.py` (`/api/brands*`) | `brand_configs` | `tests/test_core.py::test_brand_config_blocks_disallowed_action` |
| **Bonus 1** | `App.tsx` (Timeline `pincode_checked`) | `tms_client.py`, `agent.py` | `timeline_events` | `tests/test_core.py::test_agent_address_unserviceable_pincode` |
| **Bonus 2** | `App.tsx` (Chat bubbles) | `safety.py`, `agent.py` | `conversations.detected_language` | `eval/run_eval.py` (`hi`, `ta`) |
| **Bonus 3** | `App.tsx` (Voice Call button & panel) | `voice.py`, `agent.py`, `main.py` (`/voice-call`, `/v1/webhooks/voice`) | `voice_calls`, `timeline_events` | `tests/test_core.py::test_voice_call_fallback_and_opt_out_block` |

---

## 4. Runnable Test Scenarios

1. **Automated Unit & Integration Suite (10 tests):**
   ```powershell
   pytest -v
   ```
2. **300-Conversation Eval Harness (Offline or Live Gemini):**
   ```powershell
   python eval/run_eval.py --offline
   # Or with live Gemini (requires valid GEMINI_API_KEY and GEMINI_MODEL in .env):
   python eval/run_eval.py
   ```
3. **Live TMS Sandbox End-to-End (PowerShell):**
   ```powershell
   # 1. Start a live sandbox NDR (uses TMS_API_KEY from .env)
   $s = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/sandbox/start" -ContentType "application/json" -Body '{"reason_code":"ADDRESS_ISSUE","language":"en","customer_name":"Test User"}'
   $cid = $s.conversation_id
   # 2. Send address + confirm
   Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/conversations/$cid/customer-reply" -ContentType "application/json" -Body '{"text":"Flat 302, MG Road, near Metro, pincode 560038"}'
   Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/conversations/$cid/customer-reply" -ContentType "application/json" -Body '{"text":"Yes, correct"}'
   # 3. Inspect audit trail & metrics
   Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/audit"
   Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/metrics"
   ```
4. **Automated Eval Hook Contract Check:**
   ```powershell
   $c = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/eval/conversations" -ContentType "application/json" -Body '{"awb":"<LIVE_SANDBOX_AWB>","tms_api_key":"<YOUR_TMS_KEY>"}'
   Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/eval/conversations/$($c.conversation_id)/messages" -ContentType "application/json" -Body '{"text":"STOP"}'
   ```

---

## 5. Missing Integrations, Credentials, and Infrastructure

1. **Working `GEMINI_MODEL` in `.env`:** `.env` had `gemini-2.5-flash` which returned `404 NOT_FOUND` from Google's API (`models/gemini-2.5-flash is no longer available to new users`). Update `.env` to `GEMINI_MODEL=gemini-3.5-flash-lite` (or another active model) and verify a live `200 OK` LLM turn.
2. **Twilio Credentials (for real PSTN calls):** `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER` are unset; without them, Bonus 3 runs in simulated `mock` mode.
3. **Background Scheduler / Cron:** No automatic timer runs `POST /api/jobs/reminders` after `REMINDER_DELAY_MINUTES`; production rollout needs an external cron or `asyncio` background loop for reminder + voice escalation.
4. **Public Cloud Hosting:** Currently running locally on `http://127.0.0.1:8000`. Needs deployment via `Dockerfile` (Render/Railway/Fly.io) with persistent volume (or PostgreSQL) if SQLite state must survive container restarts.
5. **WhatsApp BSP Integration:** Customer channel is currently the built-in WhatsApp-style web simulator (`/api/conversations/{id}/customer-reply` and `/api/eval/*`); real WhatsApp delivery requires wiring a BSP webhook (Twilio WhatsApp / Gupshup / Meta Cloud API).
