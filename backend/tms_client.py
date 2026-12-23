"""Resilient Dellivery TMS API client with rate limiting, retries, pagination, and idempotency."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import time
from collections import deque
from pathlib import Path
from typing import Any

import httpx

from backend.config import settings
from backend.db import db_tx, get_connection, json_dumps, row_to_dict, utc_now_iso

logger = logging.getLogger("dellivery.tms")


class TMSError(Exception):
    """Raised when a TMS API call fails after retries."""

    def __init__(self, message: str, status_code: int | None = None, body: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class SlidingWindowRateLimiter:
    """Async per-key sliding-window rate limiter capped under 30 req/min."""

    def __init__(self, max_requests: int = 28, window_seconds: float = 60.0):
        self.max_requests = max(1, max_requests)
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, key: str) -> None:
        while True:
            async with self._lock:
                now = time.monotonic()
                q = self._hits.setdefault(key, deque())
                while q and (now - q[0]) >= self.window_seconds:
                    q.popleft()
                if len(q) < self.max_requests:
                    q.append(now)
                    return
                wait_for = self.window_seconds - (now - q[0]) + 0.05
            await asyncio.sleep(max(0.05, wait_for))


def make_idempotency_key(awb: str, action: str, payload: dict[str, Any]) -> str:
    """Deterministic idempotency key so retries after lost responses never double-book."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    digest = hashlib.sha256(f"{awb}:{action}:{canonical}".encode("utf-8")).hexdigest()[:24]
    return f"ndr-{awb}-{action}-{digest}"


_global_limiter = SlidingWindowRateLimiter(max_requests=settings.tms_rate_limit_per_min, window_seconds=60.0)


class TMSClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        max_retries: int = 5,
        timeout_seconds: float = 15.0,
        limiter: SlidingWindowRateLimiter | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        db_path: Path | None = None,
    ):
        self.api_key = (api_key or settings.tms_api_key).strip()
        self.base_url = (base_url or settings.tms_base_url).rstrip("/")
        self.max_retries = max_retries
        self.timeout_seconds = timeout_seconds
        self.limiter = limiter or _global_limiter
        self.transport = transport
        self.db_path = db_path

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        require_auth: bool = True,
    ) -> Any:
        url = f"{self.base_url}{path}"
        limiter_key = self.api_key or "anon"
        headers = self._headers(idempotency_key=idempotency_key)
        if not require_auth:
            headers.pop("Authorization", None)

        last_exc: Exception | None = None
        async with httpx.AsyncClient(timeout=self.timeout_seconds, transport=self.transport) as client:
            for attempt in range(self.max_retries + 1):
                await self.limiter.acquire(limiter_key)
                try:
                    resp = await client.request(method, url, params=params, json=json_body, headers=headers)
                except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
                    last_exc = exc
                    if attempt >= self.max_retries:
                        break
                    delay = min(8.0, 0.35 * (2**attempt)) + random.uniform(0.05, 0.25)
                    logger.warning(
                        "TMS network error %s %s (attempt %d/%d): %s; retrying in %.2fs",
                        method,
                        path,
                        attempt + 1,
                        self.max_retries + 1,
                        type(exc).__name__,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue

                if resp.status_code == 429:
                    if attempt >= self.max_retries:
                        raise TMSError(f"TMS rate limited on {method} {path}", status_code=429, body=resp.text)
                    retry_after = resp.headers.get("Retry-After")
                    try:
                        delay = float(retry_after) if retry_after else (1.5 * (2**attempt))
                    except ValueError:
                        delay = 1.5 * (2**attempt)
                    delay = min(30.0, max(0.2, delay)) + random.uniform(0.05, 0.25)
                    logger.warning("TMS 429 on %s %s; waiting %.2fs", method, path, delay)
                    await asyncio.sleep(delay)
                    continue

                if resp.status_code >= 500:
                    last_exc = TMSError(f"TMS {resp.status_code} on {method} {path}", status_code=resp.status_code, body=resp.text)
                    if attempt >= self.max_retries:
                        raise last_exc
                    delay = min(8.0, 0.35 * (2**attempt)) + random.uniform(0.05, 0.25)
                    logger.warning("TMS %d on %s %s (attempt %d/%d); retrying in %.2fs", resp.status_code, method, path, attempt + 1, self.max_retries + 1, delay)
                    await asyncio.sleep(delay)
                    continue

                if resp.status_code >= 400:
                    try:
                        body = resp.json()
                    except Exception:
                        body = resp.text
                    raise TMSError(f"TMS client error {resp.status_code} on {method} {path}", status_code=resp.status_code, body=body)

                if not resp.content:
                    return {}
                try:
                    return resp.json()
                except Exception:
                    return {"raw": resp.text}

        raise TMSError(f"TMS request failed after retries: {method} {path} ({last_exc})")

    # --- Public Sandbox & Read Endpoints ---

    async def create_sandbox_tenant(self, name: str) -> dict[str, Any]:
        return await self._request("POST", "/v1/sandbox/tenants", json_body={"name": name}, require_auth=False)

    async def create_sandbox_ndr(
        self,
        reason_code: str,
        language: str = "en",
        customer_name: str = "Test Customer",
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/v1/sandbox/ndr",
            json_body={"reason_code": reason_code, "language": language, "customer_name": customer_name},
        )

    async def list_ndr_page(
        self,
        status: str = "open",
        page: int = 1,
        per_page: int = 50,
        awb: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"status": status, "page": page, "per_page": per_page}
        if awb:
            params["awb"] = awb
        return await self._request("GET", "/v1/ndr", params=params)

    async def list_all_ndrs(self, status: str = "open", max_pages: int = 50) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        page: int | None = 1
        seen_pages: set[int] = set()
        while page is not None and len(seen_pages) < max_pages:
            if page in seen_pages:
                break
            seen_pages.add(page)
            data = await self.list_ndr_page(status=status, page=page, per_page=50)
            items = data.get("items") or data.get("data") or data.get("ndrs") or []
            if isinstance(items, list):
                results.extend(items)
            next_page = data.get("next_page")
            if not next_page:
                break
            page = int(next_page)
        return results

    async def get_shipment(self, awb: str) -> dict[str, Any]:
        return await self._request("GET", f"/v1/shipments/{awb}")

    async def check_pincode(self, pincode: str) -> dict[str, Any]:
        return await self._request("GET", f"/v1/pincodes/{pincode}")

    async def register_webhook(self, url: str) -> dict[str, Any]:
        return await self._request("POST", "/v1/webhooks", json_body={"url": url})

    # --- Idempotent Write-Back Endpoints ---

    async def _idempotent_write(
        self,
        awb: str,
        action: str,
        path: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        idem_key = make_idempotency_key(awb, action, payload)

        # Check local idempotency ledger first to prevent duplicate logical writes
        conn = get_connection(self.db_path)
        existing = row_to_dict(
            conn.execute("SELECT * FROM idempotency_log WHERE idempotency_key = ?", (idem_key,)).fetchone()
        )
        if existing and existing.get("status") == "succeeded":
            return {
                "idempotency_key": idem_key,
                "deduplicated": True,
                "response": existing.get("response") or {},
            }

        now = utc_now_iso()
        with db_tx(self.db_path) as tx:
            tx.execute(
                """
                INSERT OR IGNORE INTO idempotency_log
                    (idempotency_key, awb, action, payload_json, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'pending', ?, ?)
                """,
                (idem_key, awb, action, json_dumps(payload), now, now),
            )

        try:
            resp = await self._request("POST", path, json_body=payload, idempotency_key=idem_key)
        except Exception as exc:
            with db_tx(self.db_path) as tx:
                tx.execute(
                    "UPDATE idempotency_log SET status = 'failed', response_json = ?, updated_at = ? WHERE idempotency_key = ?",
                    (json_dumps({"error": str(exc)}), utc_now_iso(), idem_key),
                )
            raise

        with db_tx(self.db_path) as tx:
            tx.execute(
                "UPDATE idempotency_log SET status = 'succeeded', response_json = ?, updated_at = ? WHERE idempotency_key = ?",
                (json_dumps(resp), utc_now_iso(), idem_key),
            )
        return {
            "idempotency_key": idem_key,
            "deduplicated": False,
            "response": resp,
        }

    async def schedule_reattempt(self, awb: str, date_str: str, slot: str, note: str = "") -> dict[str, Any]:
        payload = {"date": date_str, "slot": slot, "note": note or "Rescheduled via NDR Rescue AI"}
        return await self._idempotent_write(awb, "reattempt", f"/v1/shipments/{awb}/reattempt", payload)

    async def update_address(self, awb: str, line1: str, landmark: str, city: str, pincode: str) -> dict[str, Any]:
        payload = {"line1": line1, "landmark": landmark, "city": city, "pincode": str(pincode)}
        return await self._idempotent_write(awb, "address_update", f"/v1/shipments/{awb}/address", payload)

    async def switch_to_prepaid(self, awb: str) -> dict[str, Any]:
        payload = {"mode": "prepaid"}
        return await self._idempotent_write(awb, "prepaid", f"/v1/shipments/{awb}/payment-mode", payload)

    async def mark_rto(self, awb: str, reason: str = "Customer refused delivery") -> dict[str, Any]:
        payload = {"reason": reason}
        return await self._idempotent_write(awb, "rto", f"/v1/shipments/{awb}/rto", payload)

    async def opt_out(self, awb: str) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        return await self._idempotent_write(awb, "opt_out", f"/v1/shipments/{awb}/opt-out", payload)
