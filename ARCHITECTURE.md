# Architecture — Dellivery NDR Rescue

## 1. System Diagram

```mermaid
flowchart LR
    TMS["Mock TMS API<br/>(30 req/min, 5xx, idempotent)"]
    POLLER["TMS Poller +<br/>/v1/webhooks/tms"]
    CLIENT["Resilient TMSClient<br/>(Token Bucket, Backoff, Idempotency)"]
    AGENT["NDRRescueAgent<br/>(Multilingual State Machine)"]
    SAFETY["Safety & PII Masker<br/>(Masking, STOP, No-Promise, IST Dates)"]
    LLM["Gemini LLM<br/>(gemini-3.5-flash-lite + Rule Fallback)"]
    VOICE["VoiceCaller<br/>(Twilio / Mock Fallback)"]
    DB[("SQLite WAL<br/>(Conversations, Timeline, Idempotency, Brands, Voice)")]
    UI["Ops Console & Chat UI<br/>(Vite + React + Tailwind)"]
    EVAL["Automated Eval Harness<br/>(/api/eval/conversations*)"]

    TMS -->|Poll 50/page or Webhook| POLLER
    POLLER --> AGENT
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
| **`timeline_events`** | Full auditable per-shipment event log | `id` (PK), `conversation_id`, `awb`, `event_type`, `summary`, `payload_json`, `created_at` |
| **`idempotency_log`** | Local write-back deduplication ledger | `idempotency_key` (PK), `awb`, `action`, `payload_json`, `status` (`pending` \| `succeeded` \| `failed`), `response_json` |
| **`opted_out_shipments`** | Permanent `STOP` opt-out registry checked before any outbound message/call | `awb` (PK), `phone`, `opted_out_at` |
| **`brand_configs`** | Per-brand policy rules (`G2`) | `brand` (PK), `tone`, `allowed_actions_json`, `languages_json`, `updated_at` |
| **`voice_calls`** | Outbound voice fallback call records (`Bonus`) | `id` (PK), `conversation_id`, `awb`, `provider`, `call_sid`, `language`, `status`, `script`, `outcome` |

---

## 3. Key Trade-Offs & Design Decisions

1. **Polling + Webhook Dual Ingestion (`M2`):**
   - *Decision:* Poll `GET /v1/ndr` (paginated 50/page) as the source of truth while also exposing `POST /v1/webhooks/tms`, deduplicated by `awb`.
   - *Trade-off:* Slightly higher read volume (mitigated by our 28 req/min sliding-window limiter), but guarantees zero missed NDRs when webhooks drop events.

2. **Deterministic `Idempotency-Key` + Local Ledger (`M2`, `M4`):**
   - *Decision:* Generate keys as `ndr-{awb}-{action}-{sha256(canonical_payload)[:24]}` and persist status in `idempotency_log`.
   - *Trade-off:* Retries after a 5xx or a lost HTTP response on a successful write never double-book a courier run, at the cost of one extra local SQLite lookup per write.

3. **Edge PII Masking + Deterministic Guardrails (`M6`):**
   - *Decision:* Replace names, phones, emails, and street addresses with `<NAME_1>`, `<PHONE_1>`, `<ADDRESS_1>` before any LLM prompt or log write, and enforce `STOP`, abuse close, no-promise filtering, and IST date/Sunday validation deterministically around the LLM.
   - *Trade-off:* Slightly more regex/state-machine code in [backend/safety.py](backend/safety.py), but guarantees zero PII leakage and zero unauthorized refund/discount promises even if the LLM hallucinates.

4. **Gemini + Deterministic Rule-Based Fallback (`M3`, `G1`):**
   - *Decision:* Default to `gemini-3.5-flash-lite` with structured JSON output, falling back automatically to deterministic multilingual extractors when `GEMINI_API_KEY` is absent or an API error occurs.
   - *Trade-off:* Keeps the system 100% testable offline and resilient to LLM outages while staying far below the ₹10/rescued budget (~₹0.024 projected per rescued shipment).

5. **SQLite (WAL Mode) + Single-Container SPA Serving (`M5`):**
   - *Decision:* FastAPI serves the built Vite + React + Tailwind bundle (`frontend/dist`) and uses SQLite WAL for persistence.
   - *Trade-off:* Zero external DB setup for a 5-day pilot and instant single-process deployment; easy to swap to PostgreSQL later if scaling beyond one instance.

6. **Pluggable Outbound Voice Fallback (`Bonus`):**
   - *Decision:* Trigger `VoiceCaller` automatically after 1 unanswered reminder (and via Ops Console button), using Twilio when configured or simulated `mock` mode otherwise.
   - *Trade-off:* Demonstrates end-to-end multi-channel escalation and opt-out blocking without requiring paid telephony credentials during local evaluation.
