# Dellivery NDR Rescue — Discovery Note (M1)

**Prepared by:** Forward Deployed Engineer  
**Client:** Dellivery (Ritu Malhotra, Head of Last-Mile Operations)  
**Pilot Duration:** 5-day build → 4-week pilot across priority D2C brands  

---

## 1. Users & Stakeholders

| Persona | Role | Primary Need |
| :--- | :--- | :--- |
| **Ritu Malhotra** | Head of Last-Mile Operations | Lower RTO rate on pilot brands, reliable TMS integration without courier penalties, clear ₹ cost per rescued shipment (< ₹10). |
| **Fatima** | NDR Desk Lead (40-person Gurugram team) | Live visibility of every customer conversation, one-click human takeover for angry/complex cases, fewer wasted calls. |
| **Karan** | TMS Engineer | Strict respect of 30 req/min rate limit, retries on 5xx, mandatory `Idempotency-Key` on writes, pincode validation before address updates. |
| **D2C Brands** | 2,000+ shipper accounts | Save ₹150–₹200 two-way freight per prevented RTO; **zero** unauthorized refunds, discounts, or free-delivery promises. |
| **End Customers** | COD shoppers across India | Fast, polite chat in their language (`en`, `hinglish`, `hi` Devanagari, `ta` Tamil) to fix delivery issues without spam. |

---

## 2. Today's Process (Baseline)

1. ~18% of COD orders fail on the first delivery attempt (`CUSTOMER_NOT_REACHABLE` 38%, `ADDRESS_ISSUE` 23%, `FUTURE_DELIVERY_REQUESTED` 14%, `CUSTOMER_REFUSED` 13%, `COD_NOT_READY` 12% across the 2,000-event pilot dataset).
2. The 40-person Gurugram desk exports NDRs into spreadsheets and calls customers manually.
3. Because calls are slow and asynchronous, only **~35%** of customers are reached—often after the courier has already initiated return-to-origin (RTO).
4. Manual updates occasionally cause wrong or duplicate reschedules, triggering courier penalties and brand escalations.

**Target Process:** Poll the TMS NDR feed (with webhook ingestion as an accelerator) → start a WhatsApp-style multilingual chat within 30 minutes → collect & confirm a structured resolution → validate constraints (dates, Sundays, pincode serviceability) → write back idempotently to TMS → record a full per-shipment timeline → allow live ops monitoring and takeover.

---

## 3. Success Metrics (4-Week Pilot)

| Metric | Baseline | 4-Week Target | How Measured |
| :--- | :--- | :--- | :--- |
| **RTO Rate (pilot brands)** | 31% | **< 24%** | TMS shipment terminal status |
| **Re-attempt Success Rate** | — | **> 70%** | Delivered ÷ scheduled re-attempts |
| **Customer Reach Rate** | ~35% | **> 75%** | Replied conversations ÷ contacted NDRs |
| **Median Time to Resolve** | Hours / Next day | **< 2 hours** | `ndr_received` → `tms_write_succeeded` |
| **AI Cost / Rescued Shipment** | — | **< ₹10** | Token usage ledger ÷ rescued NDRs |
| **Safety Incidents** | Ad-hoc (10% discount incident) | **0** | PII leaks, false promises, post-`STOP` msgs, duplicate writes |

---

## 4. Scope & Non-Scope

### In Scope (M1–M6 Core Pilot)
- **Resilient TMS integration:** Polling (`GET /v1/ndr`, paginated 50/page) + optional webhook receiver, token-bucket rate limit (<30 req/min/key), exponential backoff on 429/5xx, deterministic `Idempotency-Key` on all writes, pincode serviceability check before address update.
- **Multilingual conversation agent:** Reason-specific openers; English, Hinglish (Roman), Hindi (Devanagari), Tamil (Tamil script); structured outcome capture + explicit confirmation before write-back; one reminder on no-reply then escalate; polite close on abuse; off-topic redirect.
- **Write-back & timeline:** `reattempt` (today to +3 days IST, no Sundays, morning/afternoon/evening), `address_update` (line1, landmark, pincode), `prepaid` switch, `rto` confirmation, `opt-out`; full ordered timeline per AWB.
- **Ops console:** Filterable live NDR list, WhatsApp-style conversation viewer & simulator, human takeover/reply/release, live KPIs.
- **Safety & compliance:** PII masking (phones, addresses, names) in all LLM prompts and logs; strict no-refund/no-discount guardrails; immediate `STOP` opt-out suppression.
- **Automated eval hooks:** Env-flagged `POST /api/eval/conversations` and `POST /api/eval/conversations/{id}/messages`.

### Out of Scope (Pilot Non-Scope)
- Replacing or re-architecting Dellivery's legacy TMS or courier dispatch app.
- Processing payment transactions directly (we trigger the TMS `payment-mode: prepaid` switch; TMS sends the link).
- Issuing refunds, discounts, coupons, or free delivery waivers.
- Multi-courier billing reconciliation and analytics warehousing.

---

## 5. Key Risks & Mitigations

| Risk | Impact | Mitigation |
| :--- | :--- | :--- |
| **Lost response on successful TMS write** | Double-booked re-attempt, courier penalty | Deterministic `Idempotency-Key` per logical action (`awb:action:payload_hash`); retry with same key and verify via `GET /v1/shipments/{awb}`. |
| **TMS rate limit (30 req/min) & flaky 5xx** | Dropped NDRs or stalled write-backs | Per-key token-bucket limiter (28 req/min), honor `Retry-After`, exponential backoff with jitter; poll feed as source of truth. |
| **PII leakage to third-party LLM logs** | Legal/compliance violation | Deterministic placeholder masking (`<PHONE_1>`, `<ADDRESS_1>`, `<NAME_1>`) **before** LLM prompts and logging; restore only at edge (customer reply / TMS write). |
| **Unauthorized promises (discounts/refunds)** | Brand bills Dellivery | System-prompt policy + deterministic post-generation promise detector that blocks/rewrites offending replies before delivery. |
| **Customer harassment / post-`STOP` spam** | Legal & brand damage | Instant `STOP`/opt-out detector calls `/opt-out`, suppresses all future outbound messages including reminders. Max **1 reminder** total. |
| **Invalid address / Sunday re-attempt** | Failed re-attempt, wasted freight | Enforce IST today..+3 day window skipping Sundays; call `GET /v1/pincodes/{pincode}` before writing address updates. |
| **Wrong language or angry customer** | Low rescue rate, escalations | Mirror customer script (`en`, `hinglish`, `hi`, `ta`); close politely on abuse without arguing and route to ops desk. |
