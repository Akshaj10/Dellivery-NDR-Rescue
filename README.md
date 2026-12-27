# Dellivery NDR Rescue

AI-powered WhatsApp-style NDR rescue agent, resilient TMS integration, and ops console for Dellivery's cash-on-delivery (COD) failed-delivery pilot.

---

## Feature Status

| Requirement | Status | Implementation |
| :--- | :---: | :--- |
| **M1** Discovery note (max 2 pages) | Done | [docs/discovery.md](docs/discovery.md) |
| **M2** Resilient TMS client (rate limit, retries, pagination, idempotency) | Done | [backend/tms_client.py](backend/tms_client.py) |
| **M3** Multilingual conversation agent (`en`, `hinglish`, `hi`, `ta`, confirm, 1 reminder, abuse close) | Done | [backend/agent.py](backend/agent.py) |
| **M4** Write-back, per-shipment timeline, & `/api/eval/*` hooks | Done | [backend/main.py](backend/main.py), [backend/db.py](backend/db.py) |
| **M5** Ops Console (filters, chat simulator, human takeover, KPIs) | Done | [frontend/src/App.tsx](frontend/src/App.tsx) |
| **M6** Safety (PII masking in prompts/logs, no-promise guardrail, `STOP` opt-out) | Done | [backend/safety.py](backend/safety.py) |
| **G1** 300-conversation eval harness & ₹ cost per rescued shipment | Done | [eval/run_eval.py](eval/run_eval.py), [docs/eval_report.md](docs/eval_report.md) |
| **G2** Per-brand config (tone, allowed actions, languages) | Done | [backend/brand_config.py](backend/brand_config.py), Ops Console **Brand Config** tab |
| **Bonus 1** Pincode serviceability check (`GET /v1/pincodes/{pincode}`) | Done | [backend/agent.py](backend/agent.py), [backend/tms_client.py](backend/tms_client.py) |
| **Bonus 2** Native Hindi (Devanagari) & Tamil script replies | Done | [backend/safety.py](backend/safety.py), [backend/agent.py](backend/agent.py) |
| **Bonus 3** Outbound voice call fallback for no-reply | Done | [backend/voice.py](backend/voice.py) (Twilio or simulated `mock` mode) |

---

## Required Automated Eval Endpoints

Gated by `ENABLE_EVAL_HOOKS=true`:
- `POST /api/eval/conversations` — Body: `{"awb": "...", "tms_api_key": "..."}` → Returns: `{"conversation_id": "...", "messages": [{"text": "..."}]}`
- `POST /api/eval/conversations/{id}/messages` — Body: `{"text": "..."}` → Returns: `{"messages": [{"text": "..."}]}`
- Health check: `GET /api/health`

---

## Setup & Local Run

### 1. Environment Configuration (`.env.example`)
Copy `.env.example` to `.env` and fill in your keys:
```powershell
copy .env.example .env
```
Key variables in [`.env.example`](.env.example):
- `GEMINI_API_KEY`: Google AI Studio key (optional; falls back cleanly to deterministic rule-based extraction if unset).
- `GEMINI_MODEL`: Defaults to `gemini-3.5-flash-lite`.
- `TMS_BASE_URL`: `https://d2fx6o52qv8n2b.cloudfront.net`
- `TMS_API_KEY`: Your sandbox tenant bearer token.
- `ENABLE_EVAL_HOOKS`: `true`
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
Open **http://127.0.0.1:8000** (incognito-ready, no auth cookie required) and click **Load Pilot NDRs**.

### 4. Docker Deployment (for Public Live Link)
```powershell
docker build -t dellivery-ndr-rescue .
docker run -p 8000:8000 --env-file .env dellivery-ndr-rescue
```

---

## Tests & Eval Harness
```powershell
# Unit & integration tests (9/9 passing)
pytest -v

# 300-conversation eval harness (writes docs/eval_report.md)
python eval/run_eval.py --offline
```

---

## AI Usage Log

| Stage | Tool / Model | How Used | Verification |
| :--- | :--- | :--- | :--- |
| **Runtime Agent** | Google Gemini (`gemini-3.5-flash-lite` via REST) | Structured intent/slot/address extraction & multilingual reply generation with PII-masked prompts | Guarded by deterministic pre/post-filters (`STOP`, abuse, no-promise, IST date/Sunday, pincode check) |
| **Development** | Antigravity AI coding assistant | Scaffolded FastAPI backend, resilient TMS client, safety guardrails, Vite/React Ops Console, tests, and docs | Verified via `pytest -v` (9/9 passing), `vite build`, live TMS sandbox API calls, and interactive browser QA |
