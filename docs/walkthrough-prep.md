# Walkthrough Prep — Dellivery NDR Rescue

Concise notes for the live evaluation walkthrough covering the three required topics.

---

## 1. Role-Play: Explaining a Wrong Reschedule to Ritu (Ops Head)

**Scenario:** A courier was dispatched twice or rescheduled on the wrong day, incurring a courier penalty.

1. **Own it & inspect the shipment timeline immediately:**  
   Open the shipment in the Ops Console → check the **Shipment Timeline** (`ndr_received` → `awaiting_confirmation` → `tms_write_started` → `tms_write_succeeded`) and the **Audit & Outbox** tab (`Idempotency-Key`, payload, `dedup` flag).
2. **Isolate the root cause:**
   - *If it was a TMS retry after a dropped HTTP response:* Show the `idempotency_log` entry proving the same deterministic `Idempotency-Key` (`ndr-{awb}-{action}-{sha256}`) was sent on every retry, so Dellivery's TMS deduped it and never double-booked.
   - *If it was a customer-confirmed date/slot:* Show the exact **customer confirmation turn** (`"Yes, correct"` / `"Haan sahi hai"`)—our backend refuses any TMS write unless `stage == "confirming"` with a validated IST date (`today..+3`, no Sundays).
   - *If it was a human/data mismatch:* Use **Take Over** in the Ops Console to message the customer immediately and coordinate the corrected slot.
3. **Prevent recurrence:**  
   Ensure `Idempotency-Key` is never regenerated across retries for the same logical action, and keep `brand_configs` / IST Sunday guards enforced deterministically outside the LLM.

---

## 2. Scoping Trade-Offs (5-Day Pilot)

| What We Built | What We Deliberately Scoped Out | Why |
| :--- | :--- | :--- |
| **Polling + Webhook dual ingestion** | Webhook-only ingestion | Kick-off transcript warned webhooks drop events; polling `GET /v1/ndr` (50/page) guarantees zero missed NDRs while keeping `<30 req/min` rate limits. |
| **Deterministic state machine + Gemini JSON** | Free-form autonomous LLM tool calling | Free-form agents risk hallucinating discounts/refunds or firing writes without confirmation. Deterministic guards + confirmation stage eliminate policy leaks. |
| **SQLite (WAL) + single-container SPA** | Multi-service Postgres + Redis + separate frontend | Zero-ops deployment for a 5-day pilot; easy to swap SQLite for Postgres later without changing the API or domain layer. |
| **TMS `payment-mode: prepaid` trigger** | In-chat Razorpay/UPI checkout | TMS already generates and sends the payment link; duplicating payment collection adds PCI/reconciliation scope with zero pilot upside. |
| **Twilio/mock outbound voice fallback** | Full conversational voice ASR | Covers the no-reply escalation path cleanly and respects `STOP` opt-outs without blocking on telephony approvals. |

---

## 3. What We Would Measure in Week 1 of a Real Rollout

1. **Operational Rescue Funnel:**
   - **Contacted → Replied rate** (target **> 75%** vs. ~35% manual calling baseline).
   - **Resolution rate & breakdown** (`reattempt` vs. `address_update` vs. `prepaid` vs. `rto` vs. `escalated`).
   - **Median time to resolve** (target **< 2 hours**, `ndr_received` → `tms_write_succeeded`).
2. **Downstream Courier & Brand Outcomes (with TMS):**
   - **Re-attempt delivery success rate** (target **> 70%**).
   - **Pilot-brand RTO rate** (tracking movement from **31% → < 24%**).
   - **Pincode rejection & correction rate** (how often customers fix unserviceable pincodes in chat).
3. **Reliability, Cost & Safety (Zero-Tolerance):**
   - **Duplicate write rate:** **0** (verified via `idempotency_log`).
   - **Safety incidents:** **0** PII leaks in LLM/app logs, **0** refund/discount promises, **0** post-`STOP` messages or voice calls.
   - **₹ Cost per rescued shipment:** Must stay well under **₹10** (currently **~₹0.024** projected on Gemini Flash).
