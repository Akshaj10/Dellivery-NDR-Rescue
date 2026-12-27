"""Outbound voice call fallback for non-responsive NDR customers (Bonus).

Uses Twilio REST API when TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_FROM_NUMBER are set;
otherwise operates cleanly in simulated 'mock' mode so the full workflow works live locally.
Never logs raw customer phone numbers and never promises discounts or refunds.
"""

from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

logger = logging.getLogger("dellivery.voice")

VOICE_SCRIPTS: dict[str, str] = {
    "en": (
        "Hello {name}, this is an automated delivery update from Dellivery regarding your {brand} order {awb}. "
        "We tried reaching you on WhatsApp but haven't heard back. "
        "Press 1 to reschedule for the next available slot, press 2 to hear instructions to update your address, "
        "or press 9 to opt out of calls and messages."
    ),
    "hinglish": (
        "Namaste {name}, yeh Dellivery se aapke {brand} order {awb} ke baare mein automated call hai. "
        "Humne WhatsApp par contact kiya tha par reply nahi mila. "
        "Agle slot mein delivery ke liye 1 dabayein, address update jaankari ke liye 2 dabayein, "
        "ya opt-out karne ke liye 9 dabayein."
    ),
    "hi": (
        "नमस्ते {name}, यह डेलिवरी से आपके {brand} ऑर्डर {awb} के बारे में एक स्वचालित कॉल है। "
        "हमने व्हाट्सएप पर संपर्क किया था लेकिन उत्तर नहीं मिला। "
        "अगले उपलब्ध स्लॉट में डिलीवरी के लिए 1 दबाएं, पता अपडेट के लिए 2 दबाएं, "
        "या संदेश बंद करने के लिए 9 दबाएं।"
    ),
    "ta": (
        "வணக்கம் {name}, இது உங்கள் {brand} ஆர்டர் {awb} பற்றிய டெலிவரி அழைப்பு. "
        "வாட்ஸ்அப்பில் தொடர்பு கொள்ள முயற்சித்தோம் ஆனால் பதில் இல்லை. "
        "அடுத்த நேரத்தில் டெலிவரி செய்ய 1 அழுத்தவும், முகவரி மாற்ற 2 அழுத்தவும், "
        "அழைப்புகளை நிறுத்த 9 அழுத்தவும்."
    ),
}


def build_voice_script(name: str, brand: str, awb: str, language: str = "en") -> str:
    lang = language if language in VOICE_SCRIPTS else "en"
    first_name = (name or "Customer").split()[0]
    return VOICE_SCRIPTS[lang].format(name=first_name, brand=brand or "Dellivery", awb=awb)


def _xml_escape(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


@dataclass
class VoiceCallResult:
    provider: str
    call_sid: str
    status: str
    script: str
    language: str
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "call_sid": self.call_sid,
            "status": self.status,
            "script": self.script,
            "language": self.language,
            "error": self.error,
        }


class VoiceCaller:
    def __init__(
        self,
        account_sid: str | None = None,
        auth_token: str | None = None,
        from_number: str | None = None,
    ):
        self.account_sid = (account_sid if account_sid is not None else os.getenv("TWILIO_ACCOUNT_SID", "")).strip()
        self.auth_token = (auth_token if auth_token is not None else os.getenv("TWILIO_AUTH_TOKEN", "")).strip()
        self.from_number = (from_number if from_number is not None else os.getenv("TWILIO_FROM_NUMBER", "")).strip()

    @property
    def twilio_configured(self) -> bool:
        return bool(self.account_sid and self.auth_token and self.from_number)

    async def place_call(
        self,
        *,
        to_phone: str,
        name: str,
        brand: str,
        awb: str,
        language: str = "en",
    ) -> VoiceCallResult:
        lang = language if language in VOICE_SCRIPTS else "en"
        script = build_voice_script(name=name, brand=brand, awb=awb, language=lang)

        if not self.twilio_configured or not to_phone.strip():
            call_sid = f"MOCK-CA-{uuid.uuid4().hex[:12].upper()}"
            logger.info("Voice call simulated (mock) for AWB=%s phone=<PHONE_REDACTED> sid=%s lang=%s", awb, call_sid, lang)
            return VoiceCallResult(
                provider="mock",
                call_sid=call_sid,
                status="queued",
                script=script,
                language=lang,
            )

        voice_lang = {"en": "en-IN", "hinglish": "en-IN", "hi": "hi-IN", "ta": "ta-IN"}.get(lang, "en-IN")
        twiml = f'<Response><Say language="{voice_lang}">{_xml_escape(script)}</Say></Response>'
        url = f"https://api.twilio.com/2010-04-01/Accounts/{self.account_sid}/Calls.json"
        to_e164 = to_phone.strip()
        if not to_e164.startswith("+"):
            to_e164 = f"+91{to_e164[-10:]}" if len(to_e164) >= 10 else f"+91{to_e164}"

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    url,
                    auth=(self.account_sid, self.auth_token),
                    data={"To": to_e164, "From": self.from_number, "Twiml": twiml},
                )
            if resp.status_code >= 400:
                logger.warning("Twilio voice call failed for AWB=%s status=%d", awb, resp.status_code)
                return VoiceCallResult(
                    provider="twilio",
                    call_sid=f"ERR-{uuid.uuid4().hex[:8].upper()}",
                    status="failed",
                    script=script,
                    language=lang,
                    error=f"Twilio HTTP {resp.status_code}",
                )
            data = resp.json()
            sid = str(data.get("sid") or f"CA-{uuid.uuid4().hex[:12].upper()}")
            status = str(data.get("status") or "queued")
            logger.info("Twilio voice call placed for AWB=%s phone=<PHONE_REDACTED> sid=%s status=%s", awb, sid, status)
            return VoiceCallResult(provider="twilio", call_sid=sid, status=status, script=script, language=lang)
        except Exception as exc:
            logger.warning("Twilio voice call error for AWB=%s: %s", awb, type(exc).__name__)
            return VoiceCallResult(
                provider="twilio",
                call_sid=f"ERR-{uuid.uuid4().hex[:8].upper()}",
                status="failed",
                script=script,
                language=lang,
                error=type(exc).__name__,
            )
