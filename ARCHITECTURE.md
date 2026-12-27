# Architecture — Dellivery NDR Rescue

## 1. System Diagram

```mermaid
flowchart LR
    TMS["Dellivery TMS API<br/>(28 req/min, 5xx, idempotent)"]
    POLLER["TMS Poller +<br/>/v1/webhooks/tms"]
    SCHED["Reminder Scheduler<br/>(Background sweep, 60s)"]
    AUDIT["Audit & Batch Jobs API<br/>(/api/audit · /api/jobs/poll · /api/jobs/reminders)"]
    CLIENT["Resilient TMSClient<br/>(Token Bucket, Backoff, Idempotency)"]
    AGENT["NDRRescueAgent<br/>(Multilingual State Machine)"]
    SAFETY["Safety & PII Masker<br/>(Masking, STOP, No-Promise, IST Dates)"]
    LLM["Gemini LLM<br/>(gemini-3.1-flash-lite + Rule Fallback)"]
    VOICE["VoiceCaller<br/>(Twilio / Mock Fallback)"]
    DB[("SQLite WAL<br/>(Conversations, Timeline, Idempotency, Brands, Voice)")]
    UI["Ops Console & Chat UI<br/>(Vite + React + Tailwind)"]
    EVAL["Automated Eval Harness<br/>(/api/eval/conversations*)"]

    TMS -->|Poll 50/page or Webhook| POLLER
    POLLER --> AGENT
    SCHED -->|Stale awaiting_reply → 1 Reminder → Voice| AGENT
    AUDIT -->|On-demand Poll / Reminder Sweep| AGENT
    AUDIT -->|Latest 200 idempotency entries| DB
    EVAL --> AGENT
    UI <-->|REST API| AGENT
    AGENT <--> SAFETY
    SAFETY <-->|PII-Masked Prompts| LLM
    AGENT -->|Pincode Check + Deterministic Idempotency-Key| CLIENT
    CLIENT --> TMS
    AGENT -->|No-Reply After 1 Reminder| VOICE
    AGENT <--> DB
    CLIENT <--> DB
```

---

## 2. Data Model (SQLite WAL)

Defined in [backend/db.py](backend/db.py):

| Table | Purpose | Key Columns |
| :--- | :--- | :--- |
| **`conversations`** | Per-NDR state machine, customer/shipment metadata, token & ₹ cost ledger | `id` (PK), `awb`, `brand`, `reason_code`, `status` (`awaiting_reply` \| `resolved` \| `escalated` \| `opted_out` \| `human_takeover`), `stage` (`collecting` \| `confirming` \| `closed`), `pending_action_json`, `resolved_action`, `resolved_payload_json`, `reminder_sent`, `opted_out`, `human_takeover`, `estimated_cost_inr` |
| **`messages`** | Ordered WhatsApp-style chat transcript with PII-masked mirror | `id` (PK), `conversation_id` (FK), `role` (`assistant` \| `customer` \| `operator`), `text`, `masked_text`, `created_at` |
| **`timeline_events`** | Full auditable per-shipment event log (incl. `llm_decision` / `llm_fallback` observability events) | `id` (PK), `conversation_id`, `awb`, `event_type`, `summary`, `payload_json`, `created_at` |
| **`idempotency_log`** | Local write-back deduplication ledger | `idempotency_key` (PK), `awb`, `action`, `payload_json`, `status` (`pending` \| `succeeded` \| `failed`), `response_json` |
| **`opted_out_shipments`** | Permanent `STOP` opt-out registry checked before any outbound message/call | `awb` (PK), `phone`, `opted_out_at` |
| **`brand_configs`** | Per-brand policy rules (`G2`; `tone` is also applied deterministically via `apply_tone` in templated replies, not only in LLM prompts) | `brand` (PK), `tone`, `allowed_actions_json`, `languages_json`, `updated_at` |
| **`voice_calls`** | Outbound voice fallback call records (`Bonus`) | `id` (PK), `conversation_id`, `awb`, `provider`, `call_sid`, `language`, `status`, `script`, `outcome` |

---

## 3. Key Trade-Offs & Design Decisions

1. **Polling + Webhook Dual Ingestion (`M2`):**
   - *Decision:* Poll `GET /v1/ndr` (paginated 50/page) as the source of truth while also exposing `POST /v1/webhooks/tms`, deduplicated by `awb`.
   - *Trade-off:* Slightly higher read volume (mitigated by our 28 req/min sliding-window limiter), but guarantees zero missed NDRs when webhooks drop events.

2. **Deterministic `Idempotency-Key` + Local Ledger (`M2`, `M4`):**
   - *Decision:* Generate keys as `ndr-{awb}-{action}-{sha256(canonical_payload)[:24]}` and persist status in `idempotency_log`.
   - *Trade-off:* Retries after a 5xx or a lost HTTP response on a successful write never double-book a courier run, at the cost of one extra local SQLite lookup per write. The ledger is operator-visible via `GET /api/audit` (latest 200 entries) and the Ops Console **Audit Trail** tab.

3. **Edge PII Masking + Deterministic Guardrails (`M6`):**
   - *Decision:* Replace names, phones, emails, and street addresses with `<NAME_1>`, `<PHONE_1>`, `<ADDRESS_1>` before any LLM prompt or log write, unmask placeholders when persisting a confirmed structured address, and mask `customer_phone` (last 4 digits only) in Ops API responses. The address regex now requires a digit so generic opener text like `(house/flat no.)` is not over-masked. Enforce `STOP`, abuse close, no-promise filtering, and IST date/Sunday validation deterministically around the LLM.
   - *Trade-off:* Slightly more regex/state-machine code in [backend/safety.py](backend/safety.py), but guarantees zero PII leakage and zero unauthorized refund/discount promises even if the LLM hallucinates.

4. **Gemini + Deterministic Rule-Based Fallback (`M3`, `G1`):**
   - *Decision:* Default to `gemini-3.1-flash-lite` with structured JSON output, falling back automatically to deterministic multilingual extractors when `GEMINI_API_KEY` is absent or an API error occurs. Every LLM turn is observable in the per-shipment timeline as an `llm_decision` event (model, intent, tokens, ₹ cost) or an `llm_fallback` event (error type) when the fallback path is taken.
   - *Trade-off:* Keeps the system 100% testable offline and resilient to LLM outages while staying far below the ₹10/rescued budget (~₹0.024 projected per rescued shipment).

5. **SQLite (WAL Mode) + Single-Container SPA Serving (`M5`):**
   - *Decision:* FastAPI serves the built Vite + React + Tailwind bundle (`frontend/dist`) and uses SQLite WAL for persistence.
   - *Trade-off:* Zero external DB setup for a 5-day pilot and instant single-process deployment; easy to swap to PostgreSQL later if scaling beyond one instance. On Vercel the same codebase deploys as a single FastAPI function (`pyproject.toml` entrypoint `backend.main:app`, Python 3.13 via `.python-version`, frontend built by `vercel.json` into the bundle) with SQLite defaulting to ephemeral `/tmp/ndr_rescue.db` and the background scheduler replaced by a Vercel Cron hitting `GET /api/cron/reminders`.

6. **Pluggable Outbound Voice Fallback (`Bonus`):**
   - *Decision:* Trigger `VoiceCaller` automatically after 1 unanswered reminder (and via Ops Console button), using Twilio when configured or simulated `mock` mode otherwise.
   - *Trade-off:* Demonstrates end-to-end multi-channel escalation and opt-out blocking without requiring paid telephony credentials during local evaluation.

7. **In-Process Reminder Scheduler + On-Demand Batch Jobs (`M3`):**
   - *Decision:* The FastAPI lifespan starts a background `_reminder_scheduler_loop` when `ENABLE_REMINDER_SCHEDULER=true` (default), sweeping every `REMINDER_SWEEP_INTERVAL_SECONDS` (60s) for `awaiting_reply` conversations idle past `REMINDER_DELAY_MINUTES` (120m) and driving the single-reminder → voice-escalation path. The same sweep and a TMS poll are exposed on demand as `POST /api/jobs/reminders` and `POST /api/jobs/poll` (also used by the Ops Console **Audit Trail** / **New Sandbox NDR** flows).
   - *Trade-off:* One extra periodic SQLite scan in-process instead of an external cron/worker — negligible at pilot scale, keeps single-container deployment zero-ops, and the loop is cancelled cleanly on shutdown.

---

## 4. Supporting Docs

- [docs/feature-audit.md](docs/feature-audit.md) — honest per-requirement audit (`VERIFIED` / `PARTIALLY WORKING` / `MOCKED`) of `M1–M6`, `G1–G2`, and Bonus features.
- [docs/walkthrough-prep.md](docs/walkthrough-prep.md) — live-walkthrough prep: wrong-reschedule role-play, scoping trade-offs, and Week-1 rollout metrics.
