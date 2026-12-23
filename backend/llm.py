"""Pluggable LLM client defaulting to Google Gemini (REST API) with token & INR cost tracking."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from backend.config import settings

logger = logging.getLogger("dellivery.llm")

# Approximate pricing for Gemini 2.5 Flash (USD per 1M tokens) converted at 85 INR/USD
INR_PER_USD = 85.0
GEMINI_INPUT_USD_PER_M = 0.15
GEMINI_OUTPUT_USD_PER_M = 0.60


def estimate_cost_inr(input_tokens: int, output_tokens: int) -> float:
    usd = (input_tokens / 1_000_000.0) * GEMINI_INPUT_USD_PER_M + (output_tokens / 1_000_000.0) * GEMINI_OUTPUT_USD_PER_M
    return round(usd * INR_PER_USD, 6)


@dataclass
class LLMResponse:
    data: dict[str, Any]
    input_tokens: int = 0
    output_tokens: int = 0
    cost_inr: float = 0.0
    provider: str = "gemini"


class GeminiLLMClient:
    def __init__(self, api_key: str | None = None, model: str | None = None, timeout_seconds: float = 20.0):
        self.api_key = (api_key if api_key is not None else settings.gemini_api_key).strip()
        self.model = (model or settings.gemini_model).strip()
        self.timeout_seconds = timeout_seconds

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.api_key != "your_gemini_api_key_here")

    async def generate_json(self, system_prompt: str, user_prompt: str) -> LLMResponse:
        if not self.configured:
            raise RuntimeError("GEMINI_API_KEY is not configured")

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        params = {"key": self.api_key}
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.post(url, params=params, json=payload)
            if resp.status_code >= 400:
                logger.error("Gemini API error %d: %s", resp.status_code, resp.text[:400])
                raise RuntimeError(f"Gemini API error {resp.status_code}")
            body = resp.json()

        candidates = body.get("candidates") or []
        text = ""
        if candidates:
            parts = (candidates[0].get("content") or {}).get("parts") or []
            text = "".join(p.get("text", "") for p in parts).strip()

        usage = body.get("usageMetadata") or {}
        in_tok = int(usage.get("promptTokenCount") or 0)
        out_tok = int(usage.get("candidatesTokenCount") or 0)
        cost = estimate_cost_inr(in_tok, out_tok)

        try:
            parsed = json.loads(text) if text else {}
        except json.JSONDecodeError:
            # Strip accidental markdown code fences
            cleaned = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
            parsed = json.loads(cleaned) if cleaned else {}

        return LLMResponse(data=parsed, input_tokens=in_tok, output_tokens=out_tok, cost_inr=cost, provider="gemini")


def get_llm_client() -> GeminiLLMClient:
    return GeminiLLMClient()
