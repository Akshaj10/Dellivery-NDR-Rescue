# Dellivery NDR Rescue

AI-powered WhatsApp-style NDR rescue agent, resilient TMS integration, and ops console for Dellivery's COD failed-delivery pilot.

## Completed (M1–M6 Core)
- **M1 Discovery Note:** [docs/discovery.md](docs/discovery.md)
- **M2 Resilient TMS Client:** [backend/tms_client.py](backend/tms_client.py) — per-key sliding-window rate limiter (<30 req/min), exponential backoff retries on `429`/`5xx`, pagination (`next_page`), deterministic `Idempotency-Key` headers + local ledger.
- **M3 Multilingual Conversation Agent:** [backend/agent.py](backend/agent.py) — reason-specific openers, English / Hinglish (Roman) / Hindi (Devanagari) / Tamil (Tamil script), confirmation step before write-back, live pincode check, single reminder on no-reply, polite close on abuse, off-topic redirect. Uses **Google Gemini** (`GEMINI_API_KEY`) with deterministic rule-based fallback.
- **M4 Write-Back, Timeline & Eval Hooks:** [backend/main.py](backend/main.py) — full ordered timeline per AWB plus exact automated test hooks gated by `ENABLE_EVAL_HOOKS=true`:
  - `POST /api/eval/conversations` (`{"awb", "tms_api_key"}`)
  - `POST /api/eval/conversations/{id}/messages` (`{"text"}`)
- **M5 Ops Console & WhatsApp Simulator:** `frontend/` (Vite + React + Tailwind) — KPI strip, filterable live NDR list, WhatsApp-style chat view with PII-masked toggle, human takeover/release/reply, shipment timeline.
- **M6 Safety & Compliance:** [backend/safety.py](backend/safety.py) — PII placeholder masking before LLM prompts & logs, no-refund/no-discount guardrails, immediate `STOP` opt-out suppression, IST date window (today to +3 days, no Sundays).

## Data Source
Pilot pack files live in `1797841775583-dellivery_pack_v1.1/` (configured via `PILOT_PACK_DIR`).

## Quick Start

### 1. Backend
```powershell
pip install -r requirements.txt
copy .env.example .env
# Add GEMINI_API_KEY (optional for local rule-based smoke tests) and TMS_API_KEY
uvicorn backend.main:app --reload --port 8000
```

### 2. Frontend
```powershell
cd frontend
npm install
npm run build   # built SPA is served directly by FastAPI on http://localhost:8000
# or for live dev with proxy:
npm run dev     # http://localhost:5173
```

### 3. Run Tests
```powershell
pytest -v
```
Verification
vite build: succeeded (dist/index.html, dist/assets/index-Cp-AGiPk.css, dist/assets/index-BHtYX9yk.js).
pytest -v on test_core.py: 7 passed (PII masking round-trip, safety guardrails, Sunday/date window, TMS pagination + 500 retry + idempotency, Hinglish reattempt & STOP opt-out, unserviceable pincode rejection, and /api/health).
