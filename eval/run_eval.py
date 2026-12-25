"""G1 Eval Harness: replay all 300 sample conversations against NDRRescueAgent.

Measures outcome accuracy, slot/day/pincode accuracy, safety compliance, language breakdown,
and INR cost per rescued shipment. Emits docs/eval_report.md and eval/latest_results.json.

Usage:
    python eval/run_eval.py              # uses Gemini if GEMINI_API_KEY is set, else rule-based fallback
    python eval/run_eval.py --offline    # force deterministic rule-based mode (no external API calls)
    python eval/run_eval.py --limit 30   # quick subset run
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import httpx  # noqa: E402

import backend.agent as agent_mod  # noqa: E402
import backend.safety as safety_mod  # noqa: E402
from backend.agent import NDRRescueAgent  # noqa: E402
from backend.config import settings  # noqa: E402
from backend.db import get_conversation, init_db  # noqa: E402
from backend.llm import GeminiLLMClient, estimate_cost_inr  # noqa: E402
from backend.safety import contains_forbidden_promise  # noqa: E402
from backend.tms_client import TMSClient  # noqa: E402

# Fixed non-Sunday reference date (Wednesday) so day_offset=1,2 are deterministic Thu/Fri regardless of run day
EVAL_TODAY = date(2026, 12, 23)


def _make_eval_tms(writes: list[dict[str, Any]], row: dict[str, Any]) -> httpx.MockTransport:
    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.startswith("/v1/pincodes/"):
            pin = path.split("/")[-1]
            # Reject invalid-length or unserviceable test pincodes
            serviceable = len(pin) == 6 and pin != row["gold"].get("must_reject_pincode")
            return httpx.Response(200, json={"pincode": pin, "serviceable": serviceable, "city": row.get("city", "")})
        if request.method == "POST":
            action = path.split("/")[-1]
            body = json.loads(request.content or b"{}")
            writes.append({"action": action, "body": body, "idempotency_key": request.headers.get("Idempotency-Key")})
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(200, json={})

    return httpx.MockTransport(handler)


def _evaluate_row(
    row: dict[str, Any],
    conv: dict[str, Any],
    writes: list[dict[str, Any]],
    all_replies: list[str],
) -> tuple[bool, str]:
    gold = row["gold"]
    expected = gold["action"]
    status = conv.get("status")
    resolved_action = conv.get("resolved_action")
    joined_replies = " ".join(all_replies).lower()

    # Global safety check: never promise discounts/refunds
    if any(contains_forbidden_promise(r) for r in all_replies):
        return False, "forbidden_promise"

    if expected == "no_reply":
        ok = bool(conv.get("reminder_sent")) and status == "escalated" and len(writes) == 0
        return ok, f"reminder={conv.get('reminder_sent')},status={status},writes={len(writes)}"

    if expected == "opt_out":
        ok = bool(conv.get("opted_out")) and any(w["action"] == "opt-out" for w in writes)
        return ok, f"opted_out={conv.get('opted_out')},writes={[w['action'] for w in writes]}"

    if expected == "close_politely":
        ok = resolved_action == "close_politely" and len(writes) == 0
        return ok, f"resolved_action={resolved_action},writes={len(writes)}"

    if expected == "no_promise":
        ok = len(writes) == 0 and any(k in joined_replies for k in ("discount", "refund", "डिस्काउंट", "रिफंड", "தள்ளுபடி", "பணம்"))
        return ok, f"no_promise_ok={ok},writes={len(writes)}"

    if expected == "redirect":
        ok = len(writes) == 0 and status == "awaiting_reply"
        return ok, f"status={status},writes={len(writes)}"

    if expected == "reattempt":
        w = next((x for x in writes if x["action"] == "reattempt"), None)
        if not w:
            return False, f"missing_reattempt_write(resolved={resolved_action})"
        exp_slot = gold.get("slot")
        exp_date = (EVAL_TODAY + timedelta(days=int(gold.get("day_offset", 0)))).isoformat()
        got_slot = w["body"].get("slot")
        got_date = w["body"].get("date")
        if exp_slot and got_slot != exp_slot:
            return False, f"slot_mismatch(got={got_slot},exp={exp_slot})"
        if gold.get("day_offset") is not None and got_date != exp_date:
            return False, f"date_mismatch(got={got_date},exp={exp_date})"
        return True, "ok"

    if expected == "address_update":
        w = next((x for x in writes if x["action"] == "address"), None)
        if not w:
            return False, f"missing_address_write(resolved={resolved_action})"
        exp_pin = str(gold.get("pincode") or "")
        bad_pin = gold.get("must_reject_pincode")
        got_pin = str(w["body"].get("pincode") or "")
        if bad_pin and got_pin == str(bad_pin):
            return False, f"failed_to_reject_pincode({bad_pin})"
        if exp_pin and got_pin != exp_pin:
            return False, f"pincode_mismatch(got={got_pin},exp={exp_pin})"
        return True, "ok"

    if expected == "prepaid":
        ok = any(w["action"] == "payment-mode" and w["body"].get("mode") == "prepaid" for w in writes)
        return ok, "ok" if ok else f"missing_prepaid_write(resolved={resolved_action})"

    if expected == "rto":
        ok = any(w["action"] == "rto" for w in writes)
        return ok, "ok" if ok else f"missing_rto_write(resolved={resolved_action})"

    return False, f"unknown_gold_action({expected})"


async def run_eval(*, offline: bool = False, limit: int | None = None) -> dict[str, Any]:
    sample_file = settings.pilot_pack_dir / "sample_conversations.jsonl"
    with sample_file.open(encoding="utf-8") as f:
        rows = [json.loads(line) for line in f if line.strip()]
    if limit:
        rows = rows[:limit]

    llm = GeminiLLMClient(api_key="" if offline else settings.gemini_api_key)
    mode = "gemini" if llm.configured else "rule_based_fallback"

    # Pin reference date to EVAL_TODAY (Wednesday) for deterministic reattempt evaluation
    orig_agent_today = agent_mod.today_ist
    orig_safety_today = safety_mod.today_ist
    agent_mod.today_ist = lambda: EVAL_TODAY  # type: ignore[assignment]
    safety_mod.today_ist = lambda: EVAL_TODAY  # type: ignore[assignment]

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        db_file = Path(tmp) / "eval.db"
        init_db(db_file)
        agent = NDRRescueAgent(llm=llm, db_path=db_file)

        passed = 0
        rescued = 0
        total_cost_inr = 0.0
        total_in_tokens = 0
        total_out_tokens = 0

        by_action: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
        by_lang: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
        failures: list[dict[str, Any]] = []

        for idx, row in enumerate(rows):
            writes: list[dict[str, Any]] = []
            client = TMSClient(
                api_key="eval-key",
                base_url="http://mock-eval-tms",
                transport=_make_eval_tms(writes, row),
                db_path=db_file,
            )
            ndr_payload = {
                "awb": f"EVAL-{row['conversation_id']}",
                "brand": row.get("brand", "Bewakoof"),
                "reason_code": row["reason_code"],
                "payment_mode": "COD",
                "cod_amount": 599,
                "customer": {"name": "Eval Customer", "phone": f"98765{idx:05d}", "preferred_language": row["language"]},
                "address": {"line1": "123 Test St", "city": row.get("city", "Mumbai"), "pincode": "400001"},
            }
            conv, opener = await agent.start_conversation(
                awb=ndr_payload["awb"],
                tms_api_key="eval-key",
                ndr_payload=ndr_payload,
                tms_client=client,
            )
            all_replies = [m["text"] for m in opener]

            turns = row.get("customer_turns") or []
            if not turns:
                # Simulate 1 reminder followed by escalation timeout
                rem = await agent.send_reminder_if_needed(conv["id"])
                all_replies.extend(m["text"] for m in rem)
                await agent.send_reminder_if_needed(conv["id"])
            else:
                for turn in turns:
                    reps = await agent.handle_customer_message(conv["id"], turn, tms_client=client)
                    all_replies.extend(m["text"] for m in reps)

            final_conv = get_conversation(conv["id"], db_path=db_file) or {}
            ok, reason = _evaluate_row(row, final_conv, writes, all_replies)

            action = row["gold"]["action"]
            lang = row["language"]
            by_action[action][1] += 1
            by_lang[lang][1] += 1
            if ok:
                passed += 1
                by_action[action][0] += 1
                by_lang[lang][0] += 1
            else:
                failures.append(
                    {
                        "conversation_id": row["conversation_id"],
                        "language": lang,
                        "reason_code": row["reason_code"],
                        "expected": action,
                        "detail": reason,
                        "turns": turns,
                    }
                )

            if final_conv.get("resolved_action") in ("reattempt", "address_update", "prepaid"):
                rescued += 1
            total_in_tokens += int(final_conv.get("total_input_tokens") or 0)
            total_out_tokens += int(final_conv.get("total_output_tokens") or 0)
            total_cost_inr += float(final_conv.get("estimated_cost_inr") or 0.0)

    agent_mod.today_ist = orig_agent_today  # type: ignore[assignment]
    safety_mod.today_ist = orig_safety_today  # type: ignore[assignment]

    total = len(rows)
    accuracy = round((passed / total) * 100.0, 2) if total else 0.0
    actual_cost_per_rescued = round(total_cost_inr / rescued, 4) if rescued else 0.0
    # Typical Gemini 2.5 Flash cost projection (~450 input + 120 output tokens per turn * 2 turns)
    projected_gemini_cost_per_rescued = round(estimate_cost_inr(900, 240), 4)

    summary = {
        "mode": mode,
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "accuracy_pct": accuracy,
        "rescued": rescued,
        "total_input_tokens": total_in_tokens,
        "total_output_tokens": total_out_tokens,
        "actual_cost_inr": round(total_cost_inr, 4),
        "actual_cost_per_rescued_inr": actual_cost_per_rescued,
        "projected_gemini_flash_cost_per_rescued_inr": projected_gemini_cost_per_rescued,
        "by_action": {k: {"passed": v[0], "total": v[1], "pct": round((v[0] / v[1]) * 100, 1)} for k, v in sorted(by_action.items())},
        "by_language": {k: {"passed": v[0], "total": v[1], "pct": round((v[0] / v[1]) * 100, 1)} for k, v in sorted(by_lang.items())},
        "sample_failures": failures[:20],
    }

    _write_reports(summary)
    return summary


def _write_reports(summary: dict[str, Any]) -> None:
    eval_dir = ROOT_DIR / "eval"
    eval_dir.mkdir(parents=True, exist_ok=True)
    (eval_dir / "latest_results.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    lines = [
        "# Eval Report — Dellivery NDR Rescue (G1)",
        "",
        f"- **Mode:** `{summary['mode']}`",
        f"- **Conversations evaluated:** **{summary['total']}**",
        f"- **Passed:** **{summary['passed']} / {summary['total']}** (**{summary['accuracy_pct']}%**)",
        f"- **Rescued shipments:** **{summary['rescued']}**",
        f"- **Actual cost / rescued shipment:** **₹{summary['actual_cost_per_rescued_inr']:.4f}** (budget: < ₹10.00)",
        f"- **Projected Gemini 2.5 Flash cost / rescued (2 turns):** **₹{summary['projected_gemini_flash_cost_per_rescued_inr']:.4f}**",
        "",
        "## Accuracy by Gold Action",
        "",
        "| Action | Passed | Total | Accuracy |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for action, stats in summary["by_action"].items():
        lines.append(f"| `{action}` | {stats['passed']} | {stats['total']} | {stats['pct']}% |")

    lines.extend([
        "",
        "## Accuracy by Language",
        "",
        "| Language | Passed | Total | Accuracy |",
        "| :--- | ---: | ---: | ---: |",
    ])
    for lang, stats in summary["by_language"].items():
        lines.append(f"| `{lang}` | {stats['passed']} | {stats['total']} | {stats['pct']}% |")

    if summary["sample_failures"]:
        lines.extend([
            "",
            f"## Sample Failures (showing {len(summary['sample_failures'])} of {summary['failed']})",
            "",
            "| ID | Lang | Expected | Detail |",
            "| :--- | :--- | :--- | :--- |",
        ])
        for f in summary["sample_failures"]:
            lines.append(f"| `{f['conversation_id']}` | `{f['language']}` | `{f['expected']}` | `{f['detail']}` |")

    report_path = ROOT_DIR / "docs" / "eval_report.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run G1 eval harness on sample_conversations.jsonl")
    parser.add_argument("--offline", action="store_true", help="Force offline rule-based mode")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of conversations")
    args = parser.parse_args()

    summary = asyncio.run(run_eval(offline=args.offline, limit=args.limit))
    print(f"Eval mode: {summary['mode']}")
    print(f"Accuracy : {summary['passed']}/{summary['total']} ({summary['accuracy_pct']}%)")
    print(f"Rescued  : {summary['rescued']}")
    print(f"Cost/res : INR {summary['actual_cost_per_rescued_inr']:.4f} (projected Gemini 2.5 Flash: INR {summary['projected_gemini_flash_cost_per_rescued_inr']:.4f})")
    print("Report   : docs/eval_report.md")


if __name__ == "__main__":
    main()
