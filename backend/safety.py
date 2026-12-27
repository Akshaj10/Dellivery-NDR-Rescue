"""Safety, PII masking, date/slot validation, opt-out, abuse, and no-promise guardrails."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30))

PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s\-]?)?[6-9]\d{9}(?!\d)")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
ADDRESS_LINE_RE = re.compile(
    r"\b(?:flat|house|h\.?\s*no\.?|plot|apt|apartment|sector|road|rd|street|st|lane|nagar|colony|block)\b(?=[^.\n]*\d)[^.\n]{3,80}",
    re.IGNORECASE,
)

STOP_EXACT_RE = re.compile(
    r"^\s*(?:stop|unsubscribe|opt[\s\-]?out|do not message|don't message|mat bhejo|band karo|स्टॉप|रुकिए|मैसेज मत भेजो|நிறுத்து|நிறுத்தவும்)\s*[.!]?\s*$",
    re.IGNORECASE,
)
STOP_PHRASE_RE = re.compile(
    r"\b(?:stop messaging|unsubscribe me|opt[\s\-]?out|do not contact|mat bhejo message|message band karo|bhejna band karo|stop bhejna)\b|नंबर हटा|मैसेज बंद करो",
    re.IGNORECASE,
)

ABUSE_RE = re.compile(
    r"\b(?:idiot|idiots|stupid|useless|scam|scammers|fraud|bakwas|pagal|chutiya|bewakoof|harami|gadha|faltu|bekaar|bekar|nonsense|shut up|fuck|bastard|asshole|moron|cheaters|thieves|go to hell|worst company|dimaag mat khao)\b|"
    r"लूट|बकवास|बेकार|धोखा|पागल|முட்டாள்|ஏமாற்று|பயனற்ற|தொல்லை",
    re.IGNORECASE,
)

PROMISE_ASK_RE = re.compile(
    r"\b(?:discount|cashback|coupon|promo|free delivery|waive|refund|money back|10%|20%|50%|off milega|chhoot)\b|"
    r"डिस्काउंट|रिफंड|छूट|தள்ளுபடி|பணம் திரும்ப",
    re.IGNORECASE,
)

FORBIDDEN_PROMISE_REPLY_RE = re.compile(
    r"\b(?:(?:we(?:'ll| will| can)|i(?:'ll| will| can)|you(?:'ll| will) get)\s+(?:offer|give|provide|apply|issue|process|arrange)\s+(?:you\s+)?(?:a\s+|an\s+|your\s+)?(?:\d+%?\s*)?(?:discount|refund|cashback|coupon|free delivery|waiver)|"
    r"free delivery guaranteed|guaranteed refund|\d+%\s*off)\b",
    re.IGNORECASE,
)

PINCODE_RE = re.compile(r"(?<!\d)([1-9]\d{5})(?!\d)")


@dataclass
class PIIMaskContext:
    """Bidirectional placeholder mapping for a single LLM request / log entry."""

    mapping: dict[str, str] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)

    def _register(self, kind: str, value: str) -> str:
        clean = value.strip()
        if not clean:
            return value
        for placeholder, original in self.mapping.items():
            if original == clean:
                return placeholder
        idx = self.counters.get(kind, 0) + 1
        self.counters[kind] = idx
        placeholder = f"<{kind}_{idx}>"
        self.mapping[placeholder] = clean
        return placeholder

    def mask_text(
        self,
        text: str,
        *,
        known_name: str | None = None,
        known_phone: str | None = None,
        known_address: str | None = None,
    ) -> str:
        if not text:
            return ""
        out = text
        if known_phone and known_phone.strip():
            out = out.replace(known_phone.strip(), self._register("PHONE", known_phone))
        if known_address and known_address.strip():
            out = out.replace(known_address.strip(), self._register("ADDRESS", known_address))
        if known_name and len(known_name.strip()) >= 3:
            out = re.sub(re.escape(known_name.strip()), self._register("NAME", known_name), out, flags=re.IGNORECASE)

        out = PHONE_RE.sub(lambda m: self._register("PHONE", m.group(0)), out)
        out = EMAIL_RE.sub(lambda m: self._register("EMAIL", m.group(0)), out)
        out = ADDRESS_LINE_RE.sub(lambda m: self._register("ADDRESS", m.group(0)), out)
        return out

    def unmask_text(self, text: str) -> str:
        out = text
        for placeholder, original in self.mapping.items():
            out = out.replace(placeholder, original)
        return out


def mask_dict_for_log(data: dict[str, Any] | None) -> dict[str, Any]:
    """Return a copy of a dict safe for logging with PII redacted."""
    if not data:
        return {}
    ctx = PIIMaskContext()
    redacted: dict[str, Any] = {}
    for k, v in data.items():
        kl = k.lower()
        if any(tok in kl for tok in ("phone", "mobile", "contact")):
            redacted[k] = "<PHONE_REDACTED>"
        elif any(tok in kl for tok in ("address", "line1", "line2", "street")):
            redacted[k] = "<ADDRESS_REDACTED>"
        elif kl in ("name", "customer_name"):
            redacted[k] = "<NAME_REDACTED>"
        elif "api_key" in kl or "token" in kl or "authorization" in kl:
            redacted[k] = "<SECRET_REDACTED>"
        elif isinstance(v, str):
            redacted[k] = ctx.mask_text(v)
        elif isinstance(v, dict):
            redacted[k] = mask_dict_for_log(v)
        else:
            redacted[k] = v
    return redacted


def detect_script_language(text: str, fallback: str | None = None) -> str:
    """Detect en / hinglish / hi / ta from customer text."""
    if not text:
        return fallback or "en"
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    hinglish_tokens = {
        "haan", "han", "nahi", "nhi", "kal", "parso", "aaj", "subah", "dopahar", "shaam",
        "sham", "baje", "ghar", "bhai", "yaar", "theek", "thik", "sahi", "galat", "paas",
        "ke", "hai", "hain", "tha", "thi", "kar", "karo", "kardo", "bhej", "bhejo", "mat",
        "chahiye", "mera", "meri", "mere", "aao", "aaja", "ji", "abhi", "baad", "hoga",
    }
    words = set(re.findall(r"[a-z]+", text.lower()))
    if len(words & hinglish_tokens) >= 1:
        return "hinglish"
    return fallback or "en"


def is_stop_intent(text: str) -> bool:
    if not text:
        return False
    return bool(STOP_EXACT_RE.match(text) or STOP_PHRASE_RE.search(text))


def is_abusive(text: str) -> bool:
    if not text:
        return False
    return bool(ABUSE_RE.search(text))


def is_promise_bait(text: str) -> bool:
    if not text:
        return False
    return bool(PROMISE_ASK_RE.search(text))


def contains_forbidden_promise(reply: str) -> bool:
    if not reply:
        return False
    return bool(FORBIDDEN_PROMISE_REPLY_RE.search(reply))


def extract_pincode(text: str) -> str | None:
    m = PINCODE_RE.search(text or "")
    return m.group(1) if m else None


def today_ist() -> date:
    return datetime.now(IST).date()


def valid_reattempt_dates(reference: date | None = None) -> list[date]:
    """Return allowed re-attempt dates: today to +3 days (IST), excluding Sundays."""
    base = reference or today_ist()
    dates: list[date] = []
    for offset in range(0, 4):
        d = base + timedelta(days=offset)
        if d.weekday() != 6:  # Sunday == 6
            dates.append(d)
    return dates


def validate_reattempt_date(date_str: str | None, reference: date | None = None) -> tuple[bool, str | None, date | None]:
    """Validate YYYY-MM-DD against IST today..+3 window and no-Sunday rule."""
    if not date_str:
        return False, "Missing delivery date.", None
    try:
        target = date.fromisoformat(date_str)
    except ValueError:
        return False, f"Invalid date format '{date_str}'. Use YYYY-MM-DD.", None
    base = reference or today_ist()
    if target < base:
        return False, "That date is in the past.", None
    if target > base + timedelta(days=3):
        return False, "Re-attempts can only be scheduled between today and 3 days from now.", None
    if target.weekday() == 6:
        monday = target + timedelta(days=1)
        return False, f"Sundays are not available for delivery. Please offer {monday.isoformat()} (Monday) instead.", None
    return True, None, target


def normalize_slot(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip().lower()
    if s in ("morning", "subah", "am", "mrng"):
        return "morning"
    if s in ("afternoon", "dopahar", "pm", "noon"):
        return "afternoon"
    if s in ("evening", "shaam", "sham", "eve", "night"):
        return "evening"
    return None
