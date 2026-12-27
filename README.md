<div align="center">

# Dellivery NDR Rescue

### *Rescue failed COD deliveries on WhatsApp — before they become returns.*

AI-powered WhatsApp-style NDR rescue agent, resilient TMS integration, and ops console for Dellivery's cash-on-delivery (COD) failed-delivery pilot.

<br/>

[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-20232A?style=for-the-badge&logo=react&logoColor=61DAFB)](https://react.dev)
[![Vite](https://img.shields.io/badge/Vite-646CFF?style=for-the-badge&logo=vite&logoColor=white)](https://vite.dev)
[![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-38B2AC?style=for-the-badge&logo=tailwind-css&logoColor=white)](https://tailwindcss.com)
[![SQLite](https://img.shields.io/badge/SQLite-07405E?style=for-the-badge&logo=sqlite&logoColor=white)](https://sqlite.org)
[![Google Gemini](https://img.shields.io/badge/Google_Gemini-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white)](https://ai.google.dev)
[![Docker](https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://www.docker.com)

<br/>

**[Architecture](ARCHITECTURE.md)** · **[Quick Start](#setup--local-run)** · **[Discovery](docs/discovery.md)**

</div>

---

## Architecture

```mermaid
graph TD
    UI["Ops Console & Chat Simulator<br/>(Vite + React + Tailwind)"] -->|REST API| FastAPI["FastAPI Backend<br/>(backend/main.py)"]

    subgraph Rescue Engine
        Poller["TMS Poller + Webhook<br/>(Poll 50/page · /v1/webhooks/tms)"]
        Agent["NDR Rescue Agent<br/>(Multilingual State Machine)"]
        Safety["Safety & PII Masker<br/>(Masking · STOP · No-Promise · IST Dates)"]
        LLM["Gemini LLM<br/>(gemini-3.1-flash-lite + Rule Fallback)"]
        Scheduler["Reminder Scheduler<br/>(60s Sweep · 1 Reminder → Voice)"]
        Client["Resilient TMSClient<br/>(Rate Limit · Backoff · Idempotency)"]
        Voice["Voice Caller<br/>(Twilio / Mock Fallback)"]
    end

    TMS[("Dellivery TMS API<br/>(NDR · Pincode · Write-back)")] -->|Ingest NDRs| Poller
    Poller --> Agent
    Scheduler -->|Idle > Reminder Delay| Agent
    FastAPI --> Agent
    Agent <--> Safety
    Safety <-->|PII-Masked Prompts| LLM
    Agent -->|Pincode Check + Idempotent Write-back| Client
    Client --> TMS
    Agent -->|No Reply After 1 Reminder| Voice
    Agent <--> DB[("SQLite WAL<br/>(Conversations · Timeline · Brands · Voice)")]
    Client <--> DB
```

Full design rationale and trade-offs: [ARCHITECTURE.md](ARCHITECTURE.md).

---

## Database Schema

```mermaid
erDiagram
    conversations ||--o{ messages : contains
    conversations ||--o{ timeline_events : logs
    conversations ||--o{ voice_calls : tracks

    conversations {
        string id PK
        string awb
        string brand
        string status "awaiting_reply / resolved / escalated / opted_out / human_takeover"
        string stage "collecting / confirming / closed"
        string resolved_action
        float estimated_cost_inr
    }

    messages {
        string id PK
        string conversation_id FK
        string role "assistant / customer / operator"
        string masked_text
    }

    timeline_events {
        string id PK
        string conversation_id
        string awb
        string event_type
        string summary
    }

    voice_calls {
        string id PK
        string conversation_id
        string awb
        string provider "twilio / mock"
        string status
    }

    idempotency_log {
        string idempotency_key PK
        string awb
        string action
        string status "pending / succeeded / failed"
    }

    opted_out_shipments {
        string awb PK
        string phone
        timestamp opted_out_at
    }

    brand_configs {
        string brand PK
        string tone
        json allowed_actions_json
        json languages_json
    }
```

---

## Feature Status

| Requirement | Status | Implementation |
| :--- | :---: | :--- |
| **M1** Discovery note (max 2 pages) | Done | [docs/discovery.md](docs/discovery.md) |
| **M2** Resilient TMS client (rate limit, retries, pagination, idempotency, manual poll job) | Done | [backend/tms_client.py](backend/tms_client.py), `POST /api/jobs/poll` |
| **M3** Multilingual conversation agent (`en`, `hinglish`, `hi`, `ta`, confirm, 1 reminder via background scheduler, abuse close) | Done | [backend/agent.py](backend/agent.py), [backend/main.py](backend/main.py) (`ENABLE_REMINDER_SCHEDULER`) |
| **M4** Write-back, per-shipment timeline (incl. `llm_decision`/`llm_fallback` events), `/api/audit` trail, & `/api/eval/*` hooks | Done | [backend/main.py](backend/main.py), [backend/db.py](backend/db.py) |
| **M5** Ops Console (filters, chat simulator, human takeover, KPIs, **Audit Trail** tab, **New Sandbox NDR**) | Done | [frontend/src/App.tsx](frontend/src/App.tsx) |
| **M6** Safety (PII masking in prompts/logs, `customer_phone` masking in Ops API responses, no-promise guardrail, `STOP` opt-out) | Done | [backend/safety.py](backend/safety.py), [backend/main.py](backend/main.py) |
| **G1** 300-conversation eval harness & ₹ cost per rescued shipment | Done | [eval/run_eval.py](eval/run_eval.py), [docs/eval_report.md](docs/eval_report.md) |
| **G2** Per-brand config (tone — applied deterministically via `apply_tone` in templated replies, allowed actions, languages) | Done | [backend/brand_config.py](backend/brand_config.py), Ops Console **Brand Config** tab |
| **Bonus 1** Pincode serviceability check (`GET /v1/pincodes/{pincode}`) | Done | [backend/agent.py](backend/agent.py), [backend/tms_client.py](backend/tms_client.py) |
| **Bonus 2** Native Hindi (Devanagari) & Tamil script replies | Done | [backend/safety.py](backend/safety.py), [backend/agent.py](backend/agent.py) |
| **Bonus 3** Outbound voice call fallback for no-reply | Done | [backend/voice.py](backend/voice.py) (Twilio or simulated `mock` mode) |

Supporting docs: [docs/feature-audit.md](docs/feature-audit.md) (honest per-requirement audit) · [docs/walkthrough-prep.md](docs/walkthrough-prep.md) (live-walkthrough prep) · [ARCHITECTURE.md](ARCHITECTURE.md)

---

## Required Automated Eval Endpoints

Gated by `ENABLE_EVAL_HOOKS=true`:
- `POST /api/eval/conversations` — Body: `{"awb": "...", "tms_api_key": "..."}` → Returns: `{"conversation_id": "...", "messages": [{"text": "..."}]}`
- `POST /api/eval/conversations/{id}/messages` — Body: `{"text": "..."}` → Returns: `{"messages": [{"text": "..."}]}`
- Health check: `GET /api/health` (also returns `llm_model`, `reminder_scheduler_enabled`, `reminder_delay_minutes`)

### Ops Jobs & Audit Endpoints
- `GET /api/audit` — Latest 200 `idempotency_log` write-back entries (Idempotency-Key, AWB, action, status, payload); shown in the Ops Console **Audit Trail** tab.
- `POST /api/jobs/poll` — On-demand TMS poll: creates conversations for open NDRs not already tracked (requires `TMS_API_KEY`).
- `POST /api/jobs/reminders` — On-demand reminder sweep (`?min_age_minutes=0` default); the background scheduler runs the same sweep automatically (see `ENABLE_REMINDER_SCHEDULER` below).
- `GET /api/cron/reminders` — Vercel Cron target for the same sweep (Bearer `CRON_SECRET` when configured).

---

## Setup & Local Run

### 1. Environment Configuration (`.env.example`)
Copy `.env.example` to `.env` and fill in your keys:
```powershell
copy .env.example .env
```
Key variables in [`.env.example`](.env.example):
- `GEMINI_API_KEY`: Google AI Studio key (optional; falls back cleanly to deterministic rule-based extraction if unset).
- `GEMINI_MODEL`: Defaults to `gemini-3.1-flash-lite`.
- `TMS_BASE_URL`: `https://d2fx6o52qv8n2b.cloudfront.net`
- `TMS_API_KEY`: Your sandbox tenant bearer token.
- `ENABLE_EVAL_HOOKS`: `true`
- `ENABLE_REMINDER_SCHEDULER`: `true` (background loop; auto-disabled on Vercel — reminders run via Cron instead, see below)
- `CRON_SECRET`: Random secret (≥16 chars) protecting the Vercel Cron endpoint `GET /api/cron/reminders` (Vercel sends it as a Bearer token)
- `REMINDER_DELAY_MINUTES` / `REMINDER_SWEEP_INTERVAL_SECONDS`: Idle threshold before the single reminder (`120`) and scheduler sweep interval (`60`)
- `PILOT_PACK_DIR`: `1797841775583-dellivery_pack_v1.1`
- `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_FROM_NUMBER`: Optional; leaves voice calls in `mock` mode when unset.

### 2. Test Logins / Sandbox Key Creation
No user login is required for the Ops Console. To generate a fresh TMS sandbox tenant key:
```powershell
Invoke-RestMethod -Method Post -Uri "https://d2fx6o52qv8n2b.cloudfront.net/v1/sandbox/tenants" -ContentType "application/json" -Body '{"name":"dellivery-pilot"}'
```

### 3. Install & Run
```powershell
pip install -r requirements.txt
cd frontend ; npm install ; npm run build ; cd ..
uvicorn backend.main:app --host 127.0.0.1 --port 8000
```
Open **http://127.0.0.1:8000** (incognito-ready, no auth cookie required) and click **Load Pilot NDRs** — or **New Sandbox NDR** to create a live sandbox AWB. Idempotent TMS write-backs are inspectable in the **Audit Trail** tab.

### 4. Docker Deployment (for Public Live Link)
```powershell
docker build -t dellivery-ndr-rescue .
docker run -p 8000:8000 --env-file .env dellivery-ndr-rescue
```

### 5. Vercel Deployment (Serverless)
The repo is set up for Vercel: [`pyproject.toml`](pyproject.toml) declares the FastAPI entrypoint (`backend.main:app`), [`vercel.json`](vercel.json) builds the Vite frontend into the function bundle, and [`.python-version`](.python-version) pins Python 3.13.

1. Import this repo in Vercel (**New Project**) — framework preset auto-detects FastAPI from `requirements.txt`; no build/output overrides needed (they are codified in `vercel.json`). Or deploy from CLI: `npx vercel deploy --prod`.
2. Set Environment Variables (Production): `GEMINI_API_KEY`, `GEMINI_MODEL`, `TMS_API_KEY`, `ENABLE_EVAL_HOOKS`, and `CRON_SECRET`. Do **not** set `DATABASE_PATH` — on Vercel it defaults to `/tmp/ndr_rescue.db`.
3. Post-deploy check: open `/` (Ops Console) and `/api/health`.

> **Serverless caveats:** SQLite on `/tmp` is ephemeral — conversations may reset on cold starts/redeploys (fine for a demo; use Postgres for durable production data). The background reminder scheduler/poller loops are auto-disabled on Vercel; instead a daily Vercel Cron hits `GET /api/cron/reminders` (protected by `CRON_SECRET`). On Pro, change the schedule in `vercel.json` to `0 * * * *` for hourly sweeps (Hobby crons are limited to once/day).

---

## Tests & Eval Harness
```powershell
# Unit & integration tests (14/14 passing)
pytest -v

# 300-conversation eval harness (writes docs/eval_report.md)
python eval/run_eval.py --offline
```

---

## AI Usage Log

| Stage | Tool / Model | How Used | Verification |
| :--- | :--- | :--- | :--- |
| **Runtime Agent** | Google Gemini (`gemini-3.1-flash-lite` via REST) | Structured intent/slot/address extraction & multilingual reply generation with PII-masked prompts; every turn logged as `llm_decision`/`llm_fallback` timeline events | Guarded by deterministic pre/post-filters (`STOP`, abuse, no-promise, IST date/Sunday, pincode check) |
| **Development** | Antigravity AI coding assistant | Scaffolded FastAPI backend, resilient TMS client, safety guardrails, Vite/React Ops Console, tests, and docs | Verified via `pytest -v` (14/14 passing), `vite build`, live TMS sandbox API calls, and interactive browser QA |
