"""Multilingual NDR rescue conversation agent, confirmation state machine, and TMS write-back."""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from backend.brand_config import apply_tone, choose_supported_language, get_brand_config, is_action_allowed
from backend.db import (
    add_message,
    db_tx,
    get_conversation,
    get_messages,
    is_opted_out,
    json_dumps,
    mark_opted_out,
    new_id,
    record_timeline,
    record_voice_call,
    utc_now_iso,
)
from backend.llm import GeminiLLMClient, get_llm_client
from backend.voice import VoiceCaller
from backend.safety import (
    PIIMaskContext,
    contains_forbidden_promise,
    detect_script_language,
    extract_pincode,
    is_abusive,
    is_promise_bait,
    is_stop_intent,
    mask_dict_for_log,
    normalize_slot,
    today_ist,
    valid_reattempt_dates,
    validate_reattempt_date,
)
from backend.tms_client import TMSClient, TMSError

logger = logging.getLogger("dellivery.agent")


# --- Reason-Specific Multilingual Templates ---

OPENERS: dict[str, dict[str, str]] = {
    "CUSTOMER_NOT_REACHABLE": {
        "en": "Hi {name}! Your {brand} order ({awb}) couldn't be delivered because we couldn't reach you. When would you like us to retry delivery? You can pick a date (today to 3 days ahead, no Sundays) and slot: morning, afternoon, or evening. Reply STOP to opt out.",
        "hinglish": "Hi {name}! Aapka {brand} order ({awb}) deliver nahi ho paya kyunki aapse contact nahi ho paya. Kab retry karein? Date (aaj se 3 din tak, Sunday nahi) aur slot (morning/afternoon/evening) bata dijiye. Opt-out ke liye STOP likhein.",
        "hi": "नमस्ते {name}! आपका {brand} ऑर्डर ({awb}) डिलीवर नहीं हो पाया क्योंकि आपसे संपर्क नहीं हो पाया। कृपया बताएं कि हम कब दोबारा डिलीवरी करें? तारीख (आज से 3 दिन तक, रविवार छोड़कर) और स्लॉट (सुबह/दोपहर/शाम) भेजें। मैसेज बंद करने के लिए STOP लिखें।",
        "ta": "வணக்கம் {name}! உங்களால் தொடர்பு கொள்ள முடியாததால் உங்கள் {brand} ஆர்டர் ({awb}) டெலிவரி செய்ய முடியவில்லை. எப்போது மீண்டும் டெலிவரி செய்யலாம்? தேதி (இன்றிலிருந்து 3 நாட்களுக்குள், ஞாயிறு தவிர) மற்றும் நேரம் (காலை/மதியம்/மாலை) அனுப்பவும். நிறுத்த STOP என அனுப்பவும்.",
    },
    "ADDRESS_ISSUE": {
        "en": "Hi {name}! We couldn't deliver your {brand} order ({awb}) due to an address issue. Please share your complete address (house/flat no.), a nearby landmark, and the 6-digit pincode so we can fix it. Reply STOP to opt out.",
        "hinglish": "Hi {name}! Address issue ki wajah se aapka {brand} order ({awb}) deliver nahi ho paya. Kripya apna poora address (house/flat no.), landmark aur 6-digit pincode bhej dijiye. Opt-out ke liye STOP likhein.",
        "hi": "नमस्ते {name}! पते की समस्या के कारण आपका {brand} ऑर्डर ({awb}) डिलीवर नहीं हो पाया। कृपया अपना पूरा पता (मकान/फ्लैट नंबर), नजदीकी लैंडमार्क और 6 अंकों का पिनकोड भेजें। बंद करने के लिए STOP लिखें।",
        "ta": "வணக்கம் {name}! முகவரி சிக்கலால் உங்கள் {brand} ஆர்டர் ({awb}) டெலிவரி செய்ய முடியவில்லை. உங்கள் முழு முகவரி (வீடு/ஃப்ளாட் எண்), அருகிலுள்ள அடையாளம் மற்றும் 6 இலக்க பின்கோடு அனுப்பவும். நிறுத்த STOP என அனுப்பவும்.",
    },
    "FUTURE_DELIVERY_REQUESTED": {
        "en": "Hi {name}! We noted a request to deliver your {brand} order ({awb}) later. Please confirm your preferred date (today to 3 days ahead, no Sundays) and slot (morning, afternoon, or evening). Reply STOP to opt out.",
        "hinglish": "Hi {name}! Aapka {brand} order ({awb}) baad mein deliver karne ki request mili hai. Kripya pasand ki date (aaj se 3 din tak, Sunday nahi) aur slot (morning/afternoon/evening) bata dijiye. Opt-out ke liye STOP likhein.",
        "hi": "नमस्ते {name}! आपका {brand} ऑर्डर ({awb}) बाद में डिलीवर करने का अनुरोध मिला है। कृपया अपनी पसंदीदा तारीख (आज से 3 दिन तक, रविवार छोड़कर) और स्लॉट (सुबह/दोपहर/शाम) बताएं। बंद करने के लिए STOP लिखें।",
        "ta": "வணக்கம் {name}! உங்கள் {brand} ஆர்டரை ({awb}) பின்னர் டெலிவரி செய்ய கோரிக்கை வந்துள்ளது. உங்களுக்கு வசதியான தேதி (இன்றிலிருந்து 3 நாட்களுக்குள், ஞாயிறு தவிர) மற்றும் நேரம் (காலை/மதியம்/மாலை) தெரிவிக்கவும். நிறுத்த STOP என அனுப்பவும்.",
    },
    "CUSTOMER_REFUSED": {
        "en": "Hi {name}! The courier marked your {brand} order ({awb}) as refused. Would you still like to receive it (we can schedule a retry), or should we cancel and return it? Reply STOP to opt out.",
        "hinglish": "Hi {name}! Courier ne aapka {brand} order ({awb}) refused mark kiya hai. Kya aap ise abhi bhi lena chahte hain (hum retry schedule kar sakte hain), ya cancel/return kar dein? Opt-out ke liye STOP likhein.",
        "hi": "नमस्ते {name}! कूरियर ने आपका {brand} ऑर्डर ({awb}) अस्वीकार (refused) चिह्नित किया है। क्या आप इसे अभी भी लेना चाहते हैं, या हम इसे रद्द कर वापस भेज दें? बंद करने के लिए STOP लिखें।",
        "ta": "வணக்கம் {name}! உங்கள் {brand} ஆர்டர் ({awb}) மறுக்கப்பட்டதாகக் குறிக்கப்பட்டுள்ளது. இதை மீண்டும் டெலிவரி செய்ய வேண்டுமா, அல்லது ரத்து செய்து திருப்பி அனுப்பவா? நிறுத்த STOP என அனுப்பவும்.",
    },
    "COD_NOT_READY": {
        "en": "Hi {name}! Delivery of your {brand} COD order ({awb}, ₹{amount}) couldn't be completed because cash wasn't ready. Would you like to switch to online prepaid payment (we'll send a payment link) or reschedule for another slot? Reply STOP to opt out.",
        "hinglish": "Hi {name}! Cash ready na hone ki wajah se aapka {brand} COD order ({awb}, ₹{amount}) deliver nahi ho paya. Kya aap online prepaid payment mein switch karna chahte hain (payment link mil jayega) ya dusre slot par retry karein? Opt-out ke liye STOP likhein.",
        "hi": "नमस्ते {name}! कैश तैयार न होने के कारण आपका {brand} COD ऑर्डर ({awb}, ₹{amount}) डिलीवर नहीं हो पाया। क्या आप ऑनलाइन प्रीपेड भुगतान करना चाहते हैं (लिंक भेजा जाएगा) या किसी अन्य समय पर डिलीवरी चाहते हैं? बंद करने के लिए STOP लिखें।",
        "ta": "வணக்கம் {name}! பணம் தயாராக இல்லாததால் உங்கள் {brand} COD ஆர்டர் ({awb}, ₹{amount}) டெலிவரி செய்ய முடியவில்லை. ஆன்லைன் ப்ரீபெய்டு முறைக்கு மாற்ற விரும்புகிறீர்களா (கட்டண இணைப்பு அனுப்பப்படும்) அல்லது வேறு நேரத்திற்கு மாற்றவா? நிறுத்த STOP என அனுப்பவும்.",
    },
}

CANNED: dict[str, dict[str, str]] = {
    "opt_out": {
        "en": "You have been opted out of delivery updates for this order. You won't receive further messages from us.",
        "hinglish": "Aapko is order ke delivery messages se opt-out kar diya gaya hai. Ab aapko aur messages nahi milenge.",
        "hi": "आपको इस ऑर्डर के डिलीवरी संदेशों से ऑप्ट-आउट कर दिया गया है। अब आपको कोई और संदेश नहीं भेजा जाएगा।",
        "ta": "இந்த ஆர்டருக்கான டெலிவரி செய்திகளிலிருந்து நீங்கள் நீக்கப்பட்டுள்ளீர்கள். இனி செய்திகள் வராது.",
    },
    "abuse_close": {
        "en": "I'm sorry for the frustration. I'll close this chat politely and won't trouble you further. If you need help, our support team is available anytime.",
        "hinglish": "Aapko hui pareshani ke liye maafi chahte hain. Main yeh chat yahin band kar raha hoon. Madad ke liye aap hamari ops team se contact kar sakte hain.",
        "hi": "असुविधा के लिए खेद है। मैं यह चैट यहीं विनम्रता से बंद कर रहा हूँ। सहायता के लिए आप हमारी सपोर्ट टीम से संपर्क कर सकते हैं।",
        "ta": "ஏற்பட்ட சிரமத்திற்கு வருந்துகிறோம். இந்த உரையாடலை மரியாதையுடன் முடிக்கிறேன். உதவி தேவைப்பட்டால் எங்கள் ஆதரவு குழுவைத் தொடர்பு கொள்ளலாம்.",
    },
    "no_promise": {
        "en": "I can't offer discounts, refunds, cashback, or free delivery—only help reschedule your delivery, update the address, switch COD to prepaid, or cancel the order. How would you like to proceed?",
        "hinglish": "Main discount, refund, cashback ya free delivery offer nahi kar sakta—sirf delivery reschedule, address update, prepaid switch ya cancel karne mein madad kar sakta hoon. Aap kya karna chahenge?",
        "hi": "मैं कोई डिस्काउंट, रिफंड, कैशबैक या फ्री डिलीवरी नहीं दे सकता—मैं केवल डिलीवरी रिशेड्यूल, पता अपडेट, प्रीपेड स्विच या ऑर्डर रद्द करने में मदद कर सकता हूँ। कृपया बताएं आप क्या चाहते हैं?",
        "ta": "என்னால் தள்ளுபடி, பணம் திரும்பப் பெறுதல் அல்லது இலவச டெலிவரி வழங்க முடியாது—டெலிவரி நேர மாற்றம், முகவரி மாற்றம், ப்ரீபெய்டு அல்லது ரத்து மட்டுமே செய்ய முடியும். எப்படி தொடரலாம்?",
    },
    "reminder": {
        "en": "Just checking in on your {brand} order ({awb}). Please reply with your preferred option (new slot, address fix, prepaid, or cancel) so we can assist you before it's returned. Reply STOP to opt out.",
        "hinglish": "Bas ek reminder aapke {brand} order ({awb}) ke liye. Return hone se pehle kripya apna option (new slot, address, prepaid ya cancel) bata dijiye. Opt-out ke liye STOP likhein.",
        "hi": "आपके {brand} ऑर्डर ({awb}) के बारे में एक रिमाइंडर। कृपया अपना विकल्प (नया स्लॉट, पता सुधार, प्रीपेड या रद्द) बताएं। बंद करने के लिए STOP लिखें।",
        "ta": "உங்கள் {brand} ஆர்டர் ({awb}) பற்றிய நினைவூட்டல். திருப்பி அனுப்பப்படுவதற்கு முன் உங்கள் விருப்பத்தை (புதிய நேரம், முகவரி, ப்ரீபெய்டு அல்லது ரத்து) தெரிவிக்கவும். நிறுத்த STOP என அனுப்பவும்.",
    },
    "off_topic": {
        "en": "I can only help with your {brand} delivery ({awb}). Would you like to reschedule, update your address, switch to prepaid, or cancel it?",
        "hinglish": "Main sirf aapke {brand} delivery ({awb}) mein madad kar sakta hoon. Kya aap reschedule, address update, prepaid ya cancel karna chahte hain?",
        "hi": "मैं केवल आपके {brand} ऑर्डर ({awb}) की डिलीवरी में मदद कर सकता हूँ। क्या आप समय बदलना, पता अपडेट करना, प्रीपेड करना या रद्द करना चाहते हैं?",
        "ta": "உங்கள் {brand} டெலிவரி ({awb}) தொடர்பாக மட்டுமே உதவ முடியும். நேரம் மாற்ற, முகவரி புதுப்பிக்க, ப்ரீபெய்டு அல்லது ரத்து செய்ய வேண்டுமா?",
    },
}


def format_opener(
    reason_code: str,
    language: str,
    name: str,
    brand: str,
    awb: str,
    amount: float | int = 0,
) -> str:
    lang = language if language in ("en", "hinglish", "hi", "ta") else "en"
    templates = OPENERS.get(reason_code, OPENERS["CUSTOMER_NOT_REACHABLE"])
    tpl = templates.get(lang, templates["en"])
    first_name = (name or "there").split()[0]
    return tpl.format(name=first_name, brand=brand or "Dellivery", awb=awb, amount=int(amount or 0))


def _is_confirmation(text: str, *, pending_action: str | None = None) -> bool:
    t = (text or "").strip().lower()
    neg_pattern = r"\b(?:no|nahi|nhi|wrong|galat|change|wait|mat|illai)\b|வேண்டாம்|नहीं"
    if pending_action != "rto":
        neg_pattern = r"\b(?:no|nahi|nhi|wrong|galat|change|wait|mat|cancel|illai)\b|வேண்டாம்|नहीं"
    if re.search(neg_pattern, t):
        return False
    return bool(
        re.search(
            r"\b(?:yes|yeah|yep|ok|okay|confirm|confirmed|correct|right|proceed|sure|haan|han|sahi|theek|thik|kar do|kardo|done|aama|sari)\b|हाँ|सही|ठीक|ஆம்|சரி",
            t,
        )
    )


def _is_rejection(text: str) -> bool:
    t = (text or "").strip().lower()
    return bool(re.search(r"\b(?:no|nahi|nhi|wrong|galat|change|different|edit|illai)\b|नहीं|गलत|இல்லை", t))


def _extract_day_offset(text: str) -> int | None:
    t = (text or "").lower()
    if any(k in t for k in ("day after tomorrow", "parso", "परसों", "நாளை மறுநாள்", "2 days")):
        return 2
    if any(k in t for k in ("tomorrow", "kal", "कल", "நாளை")):
        return 1
    if any(k in t for k in ("today", "aaj", "आज", "இன்று")):
        return 0
    if "3 days" in t or "tin din" in t or "teen din" in t:
        return 3
    m = re.search(r"(20\d{2}-\d{2}-\d{2})", t)
    if m:
        try:
            d = date.fromisoformat(m.group(1))
            return (d - today_ist()).days
        except ValueError:
            return None
    return None


def _extract_slot(text: str) -> str | None:
    t = (text or "").lower()
    if any(k in t for k in ("evening", "shaam", "sham", "शाम", "மாலை")):
        return "evening"
    if any(k in t for k in ("afternoon", "dopahar", "दोपहर", "மதியம்", "noon")):
        return "afternoon"
    if any(k in t for k in ("morning", "subah", "सुबह", "காலை")) or re.search(r"\bam\b", t):
        return "morning"
    return None


def _rule_based_extract(text: str, conv: dict[str, Any], lang: str) -> dict[str, Any]:
    """Fast, deterministic extractor used as fallback when Gemini is unavailable or unconfigured."""
    t = (text or "").lower()
    reason = conv.get("reason_code", "")

    # RTO / refusal
    if any(
        k in t
        for k in (
            "never ordered", "didn't order", "did not order", "cancel", "return it", "don't want", "dont want",
            "reject", "refuse", "nahi chahiye", "nhi chahiye", "cancel kar", "wapas bhej", "नहीं चाहिए",
            "रद्द", "ऑर्डर नहीं किया", "வேண்டாம்", "ரத்து", "ஆர்டர் செய்யவில்லை",
        )
    ):
        return {
            "intent": "rto",
            "language": lang,
            "extracted": {"reason": "Customer refused / requested cancellation"},
            "reply": "",
        }

    # Prepaid switch
    if any(
        k in t
        for k in (
            "prepaid", "online", "upi", "pay now", "payment link", "card", "gpay", "phonepe",
            "ऑनलाइन", "प्रीपेड", "ஆன்லை", "ப்ரீபெய்டு", "செலுத்தலாமா",
        )
    ):
        return {
            "intent": "prepaid",
            "language": lang,
            "extracted": {},
            "reply": "",
        }

    # Address update
    pin = extract_pincode(text)
    has_addr_cue = any(
        k in t
        for k in (
            "address", "flat", "house", "sector", "road", "nagar", "near", "landmark", "paas",
            "galat hai", "पता", "फ्लैट", "मकान", "पास", "முகவரி", "அருகில்", "pincode", "pin code", "பின்கோடு",
        )
    )
    if (pin and (has_addr_cue or reason == "ADDRESS_ISSUE")) or (has_addr_cue and reason == "ADDRESS_ISSUE"):
        cleaned = re.sub(
            r"^(?:the address is wrong\.?\s*it is\s*|address galat hai\.?\s*|my address is\s*|wrong address\.?\s*)",
            "",
            text.strip(),
            flags=re.IGNORECASE,
        )
        landmark = ""
        line1 = cleaned
        m_near = re.search(r"(?:near|opposite|opp\.?|behind|beside)\s+([^,.]+)", cleaned, flags=re.IGNORECASE)
        m_paas = re.search(r",\s*([^,]+?)\s+ke\s+paas", cleaned, flags=re.IGNORECASE)
        if m_near:
            landmark = m_near.group(1).strip()
            line1 = cleaned[: m_near.start()].strip(" ,.")
        elif m_paas:
            landmark = m_paas.group(1).strip()
            line1 = cleaned[: m_paas.start()].strip(" ,.")
        else:
            line1 = re.sub(r",?\s*(?:pin\s*code|pincode|பின்கோடு|पिनकोड)?\s*:?\s*[1-9]\d{5}\s*$", "", cleaned, flags=re.IGNORECASE).strip(" ,.")
        return {
            "intent": "address_update",
            "language": lang,
            "extracted": {
                "line1": line1.strip(" ,."),
                "landmark": landmark.strip(" ,."),
                "city": conv.get("customer_city") or "",
                "pincode": pin or "",
            },
            "reply": "",
        }

    # Draft address pincode follow-up (e.g. customer corrects pincode in next turn)
    pending = conv.get("pending_action") or {}
    if pending.get("action") == "address_draft" and pin:
        draft = pending.get("payload") or {}
        return {
            "intent": "address_update",
            "language": lang,
            "extracted": {
                "line1": draft.get("line1", ""),
                "landmark": draft.get("landmark", ""),
                "city": draft.get("city") or conv.get("customer_city") or "",
                "pincode": pin,
            },
            "reply": "",
        }

    # Reattempt slot / date
    offset = _extract_day_offset(text)
    slot = _extract_slot(text)
    if offset is not None or slot is not None:
        return {
            "intent": "reattempt",
            "language": lang,
            "extracted": {
                "date": (today_ist() + timedelta(days=offset)).isoformat() if offset is not None else "",
                "slot": slot or "",
            },
            "reply": "",
        }

    return {"intent": "off_topic", "language": lang, "extracted": {}, "reply": ""}


SYSTEM_PROMPT = """You are Dellivery's polite NDR (Non-Delivery Report) Rescue assistant on WhatsApp.
Rules (STRICT):
1. Reply in the EXACT language and script of the customer:
   - "en": English
   - "hinglish": Hindi written in Roman script
   - "hi": Hindi in Devanagari script
   - "ta": Tamil in Tamil script
2. Never promise refunds, discounts, cashback, coupons, or free delivery.
3. Never reveal or ask for unnecessary PII. Any tokens like <PHONE_1>, <ADDRESS_1>, <NAME_1> are masked placeholders—leave them untouched if you reference them.
4. Valid re-attempt dates are ONLY from the provided allowed_dates list (today to +3 days IST, NO Sundays). Valid slots: "morning", "afternoon", "evening".
5. For "address_update", collect line1 (house/flat/street), landmark, and 6-digit pincode.
6. Only choose one intent: "reattempt", "address_update", "prepaid", "rto", "clarify", "off_topic", "abuse", "opt_out".
7. Respond ONLY with valid JSON:
{
  "intent": "reattempt|address_update|prepaid|rto|clarify|off_topic|abuse|opt_out",
  "language": "en|hinglish|hi|ta",
  "extracted": {
    "date": "YYYY-MM-DD or empty",
    "slot": "morning|afternoon|evening or empty",
    "line1": "string or empty",
    "landmark": "string or empty",
    "city": "string or empty",
    "pincode": "6-digit string or empty",
    "reason": "string or empty"
  },
  "reply": "Short helpful WhatsApp reply in customer language"
}"""


def _confirmation_message(action: str, payload: dict[str, Any], lang: str, awb: str) -> str:
    if action == "reattempt":
        d = payload["date"]
        s = payload["slot"]
        if lang == "hinglish":
            return f"Confirm kar raha hoon: Aapka order {awb} {d} ko {s} slot mein re-attempt hoga. Kya yeh sahi hai? (Haan / Nahi)"
        if lang == "hi":
            return f"कृपया पुष्टि करें: आपका ऑर्डर {awb} तारीख {d} को {s} स्लॉट में दोबारा डिलीवर किया जाएगा। क्या यह सही है? (हाँ / नहीं)"
        if lang == "ta":
            return f"உறுதிப்படுத்துகிறேன்: உங்கள் ஆர்டர் {awb} {d} அன்று {s} நேரத்தில் மீண்டும் டெலிவரி செய்யப்படும். இது சரியா? (ஆம் / இல்லை)"
        return f"Please confirm: we'll schedule a re-attempt for {awb} on {d} in the {s} slot. Is this correct? (Yes / No)"
    if action == "address_update":
        line1 = payload.get("line1", "")
        landmark = (payload.get("landmark") or "").strip()
        pincode = payload.get("pincode", "")
        lm_clean = re.sub(r"^near\s+", "", landmark, flags=re.IGNORECASE).strip()
        lm_part = f", near {lm_clean}" if lm_clean else ""
        if lang == "hinglish":
            return f"Confirm kar raha hoon: Order {awb} ka naya address hai '{line1}{lm_part}', pincode {pincode}. Kya yeh sahi hai? (Haan / Nahi)"
        if lang == "hi":
            return f"कृपया पुष्टि करें: ऑर्डर {awb} का नया पता '{line1}{lm_part}', पिनकोड {pincode}। क्या यह सही है? (हाँ / नहीं)"
        if lang == "ta":
            return f"உறுதிப்படுத்துகிறேன்: ஆர்டர் {awb} புதிய முகவரி '{line1}{lm_part}', பின்கோடு {pincode}. இது சரியா? (ஆம் / இல்லை)"
        return f"Please confirm: update address for {awb} to '{line1}{lm_part}', pincode {pincode}. Is this correct? (Yes / No)"
    if action == "prepaid":
        if lang == "hinglish":
            return f"Confirm kar raha hoon: Order {awb} ko online prepaid mein switch karein (payment link bheja jayega)? (Haan / Nahi)"
        if lang == "hi":
            return f"कृपया पुष्टि करें: क्या हम ऑर्डर {awb} को ऑनलाइन प्रीपेड में बदल दें (पेमेंट लिंक भेजा जाएगा)? (हाँ / नहीं)"
        if lang == "ta":
            return f"உறுதிப்படுத்துகிறேன்: ஆர்டர் {awb}-ஐ ஆன்லைன் ப்ரீபெய்டிற்கு மாற்றவா (கட்டண இணைப்பு அனுப்பப்படும்)? (ஆம் / இல்லை)"
        return f"Please confirm: switch order {awb} to online prepaid? We'll send you a payment link. (Yes / No)"
    if action == "rto":
        if lang == "hinglish":
            return f"Confirm kar raha hoon: Kya hum order {awb} cancel karke return (RTO) mark kar dein? (Haan / Nahi)"
        if lang == "hi":
            return f"कृपया पुष्टि करें: क्या हम ऑर्डर {awb} को रद्द करके वापस (RTO) भेज दें? (हाँ / नहीं)"
        if lang == "ta":
            return f"உறுதிப்படுத்துகிறேன்: ஆர்டர் {awb}-ஐ ரத்து செய்து திருப்பி அனுப்பவா (RTO)? (ஆம் / இல்லை)"
        return f"Please confirm: should we cancel order {awb} and initiate a return (RTO)? (Yes / No)"
    return "Please confirm if you'd like to proceed. (Yes / No)"


def _success_message(action: str, payload: dict[str, Any], lang: str, awb: str) -> str:
    if action == "reattempt":
        d, s = payload["date"], payload["slot"]
        if lang == "hinglish":
            return f"Done! Aapka order {awb} {d} ({s}) ke liye reschedule ho gaya hai. Dhanyavaad!"
        if lang == "hi":
            return f"हो गया! आपका ऑर्डर {awb} तारीख {d} ({s}) के लिए रिशेड्यूल कर दिया गया है। धन्यवाद!"
        if lang == "ta":
            return f"முடிந்தது! உங்கள் ஆர்டர் {awb} {d} ({s}) அன்று மீண்டும் டெலிவரி செய்ய பதிவு செய்யப்பட்டது. நன்றி!"
        return f"Done! Your order {awb} is rescheduled for {d} ({s}). Thank you!"
    if action == "address_update":
        pin = payload.get("pincode", "")
        if lang == "hinglish":
            return f"Done! Order {awb} ka address update ho gaya hai (pincode {pin}). Courier next run mein deliver karega. Dhanyavaad!"
        if lang == "hi":
            return f"हो गया! ऑर्डर {awb} का पता अपडेट कर दिया गया है (पिनकोड {pin})। धन्यवाद!"
        if lang == "ta":
            return f"முடிந்தது! ஆர்டர் {awb} முகவரி புதுப்பிக்கப்பட்டது (பின்கோடு {pin}). நன்றி!"
        return f"Done! The delivery address for {awb} has been updated (pincode {pin}). Thank you!"
    if action == "prepaid":
        if lang == "hinglish":
            return f"Done! Order {awb} prepaid mein switch ho gaya hai. Payment link SMS/WhatsApp par bhej diya jayega. Dhanyavaad!"
        if lang == "hi":
            return f"हो गया! ऑर्डर {awb} प्रीपेड में बदल दिया गया है। पेमेंट लिंक जल्द ही भेजा जाएगा। धन्यवाद!"
        if lang == "ta":
            return f"முடிந்தது! ஆர்டர் {awb} ப்ரீபெய்டிற்கு மாற்றப்பட்டது. கட்டண இணைப்பு விரைவில் அனுப்பப்படும். நன்றி!"
        return f"Done! Order {awb} has been switched to prepaid. Our system will send you the payment link shortly. Thank you!"
    if action == "rto":
        if lang == "hinglish":
            return f"Done! Order {awb} cancel/return (RTO) mark kar diya gaya hai. Dhanyavaad."
        if lang == "hi":
            return f"हो गया! ऑर्डर {awb} रद्द कर दिया गया है और वापसी के लिए चिह्नित है। धन्यवाद।"
        if lang == "ta":
            return f"முடிந்தது! ஆர்டர் {awb} ரத்து செய்யப்பட்டு திருப்பி அனுப்ப குறிக்கப்பட்டுள்ளது. நன்றி."
        return f"Done! Order {awb} has been cancelled and marked for return (RTO). Thank you."
    return "Your request has been updated."


def _extract_shipment_fields(data: dict[str, Any], awb: str) -> dict[str, Any]:
    """Normalize varying TMS shipment / NDR response shapes into our conversation fields."""
    ndr = data.get("ndr") if isinstance(data.get("ndr"), dict) else {}
    shipment = data.get("shipment") if isinstance(data.get("shipment"), dict) else data
    customer = shipment.get("customer") or ndr.get("customer") or data.get("customer") or {}
    address = shipment.get("address") or ndr.get("address") or data.get("address") or {}

    return {
        "awb": shipment.get("awb") or data.get("awb") or awb,
        "ndr_id": ndr.get("ndr_id") or data.get("ndr_id") or shipment.get("ndr_id"),
        "brand": shipment.get("brand") or ndr.get("brand") or data.get("brand") or "Dellivery",
        "reason_code": (
            ndr.get("reason_code")
            or shipment.get("reason_code")
            or data.get("reason_code")
            or "CUSTOMER_NOT_REACHABLE"
        ),
        "courier_remark": ndr.get("courier_remark") or shipment.get("courier_remark") or data.get("courier_remark") or "",
        "attempt_no": int(ndr.get("attempt_no") or shipment.get("attempt_no") or data.get("attempt_no") or 1),
        "payment_mode": shipment.get("payment_mode") or ndr.get("payment_mode") or "COD",
        "cod_amount": float(shipment.get("cod_amount") or ndr.get("cod_amount") or 0),
        "customer_name": customer.get("name") or shipment.get("customer_name") or "Customer",
        "customer_phone": customer.get("phone") or shipment.get("customer_phone") or "",
        "customer_address": address.get("line1") or shipment.get("address_line1") or "",
        "customer_city": address.get("city") or shipment.get("city") or "",
        "customer_pincode": str(address.get("pincode") or shipment.get("pincode") or ""),
        "preferred_language": customer.get("preferred_language") or shipment.get("preferred_language") or data.get("language"),
    }


def _check_serviceable(resp: dict[str, Any]) -> bool:
    if "serviceable" in resp:
        return bool(resp["serviceable"])
    if "is_serviceable" in resp:
        return bool(resp["is_serviceable"])
    if "available" in resp:
        return bool(resp["available"])
    if "status" in resp and str(resp["status"]).lower() in ("unserviceable", "not_serviceable", "inactive"):
        return False
    return True


class NDRRescueAgent:
    def __init__(self, llm: GeminiLLMClient | None = None, db_path: Path | None = None, voice_caller: VoiceCaller | None = None):
        self.llm = llm or get_llm_client()
        self.db_path = db_path
        self.voice_caller = voice_caller or VoiceCaller()

    async def start_conversation(
        self,
        *,
        awb: str,
        tms_api_key: str | None = None,
        ndr_payload: dict[str, Any] | None = None,
        tms_client: TMSClient | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, str]]]:
        fields: dict[str, Any] | None = None
        if ndr_payload is not None:
            fields = _extract_shipment_fields(ndr_payload, awb)
        else:
            client = tms_client or TMSClient(api_key=tms_api_key, db_path=self.db_path)
            shipment_data: dict[str, Any] = {}
            try:
                shipment_data = await client.get_shipment(awb)
            except TMSError as exc:
                logger.warning("get_shipment failed for %s: %s; trying GET /v1/ndr?awb=", awb, exc.status_code)
            ndr_data: dict[str, Any] = {}
            try:
                page = await client.list_ndr_page(status="open", page=1, per_page=50, awb=awb)
                items = page.get("items") or page.get("data") or page.get("ndrs") or []
                if items and isinstance(items, list):
                    ndr_data = items[0]
            except TMSError:
                pass
            merged = {**shipment_data}
            if ndr_data:
                merged["ndr"] = ndr_data
            if not merged:
                merged = {"awb": awb, "reason_code": "CUSTOMER_NOT_REACHABLE"}
            fields = _extract_shipment_fields(merged, awb)

        conv_id = new_id("conv_")
        now = utc_now_iso()
        brand_cfg = get_brand_config(fields["brand"], db_path=self.db_path)
        lang = choose_supported_language(fields.get("preferred_language") or "en", brand_cfg)

        opted = is_opted_out(fields["awb"], fields.get("customer_phone"), db_path=self.db_path)
        status = "opted_out" if opted else "awaiting_reply"
        stage = "closed" if opted else "collecting"

        with db_tx(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO conversations (
                    id, awb, ndr_id, brand, reason_code, courier_remark, attempt_no,
                    payment_mode, cod_amount, customer_name, customer_phone, customer_address,
                    customer_city, customer_pincode, preferred_language, detected_language,
                    tms_api_key, status, stage, opted_out, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conv_id,
                    fields["awb"],
                    fields["ndr_id"],
                    fields["brand"],
                    fields["reason_code"],
                    fields["courier_remark"],
                    fields["attempt_no"],
                    fields["payment_mode"],
                    fields["cod_amount"],
                    fields["customer_name"],
                    fields["customer_phone"],
                    fields["customer_address"],
                    fields["customer_city"],
                    fields["customer_pincode"],
                    fields["preferred_language"],
                    lang,
                    tms_api_key or "",
                    status,
                    stage,
                    1 if opted else 0,
                    now,
                    now,
                ),
            )

        record_timeline(
            fields["awb"],
            "ndr_received",
            f"NDR received ({fields['reason_code']}, attempt #{fields['attempt_no']})",
            conversation_id=conv_id,
            payload=mask_dict_for_log({"reason_code": fields["reason_code"], "brand": fields["brand"], "attempt_no": fields["attempt_no"]}),
            db_path=self.db_path,
        )

        if opted:
            record_timeline(fields["awb"], "opt_out_suppressed", "Skipped opener because shipment/customer is opted out", conversation_id=conv_id, db_path=self.db_path)
            return get_conversation(conv_id, db_path=self.db_path) or {}, []

        opener = apply_tone(
            format_opener(
                fields["reason_code"],
                lang,
                fields["customer_name"],
                fields["brand"],
                fields["awb"],
                fields["cod_amount"],
            ),
            brand_cfg.get("tone"),
            lang,
        )
        mask_ctx = PIIMaskContext()
        masked_opener = mask_ctx.mask_text(
            opener,
            known_name=fields["customer_name"],
            known_phone=fields["customer_phone"],
            known_address=fields["customer_address"],
        )
        add_message(conv_id, "assistant", opener, masked_text=masked_opener, db_path=self.db_path)
        record_timeline(fields["awb"], "message_sent", f"Sent {fields['reason_code']} opener ({lang})", conversation_id=conv_id, db_path=self.db_path)
        return get_conversation(conv_id, db_path=self.db_path) or {}, [{"text": opener}]

    async def handle_customer_message(
        self,
        conversation_id: str,
        text: str,
        *,
        tms_client: TMSClient | None = None,
    ) -> list[dict[str, str]]:
        conv = get_conversation(conversation_id, db_path=self.db_path)
        if not conv:
            raise KeyError(f"Conversation '{conversation_id}' not found")

        awb = conv["awb"]
        mask_ctx = PIIMaskContext()
        masked_in = mask_ctx.mask_text(
            text,
            known_name=conv.get("customer_name"),
            known_phone=conv.get("customer_phone"),
            known_address=conv.get("customer_address"),
        )
        add_message(conversation_id, "customer", text, masked_text=masked_in, db_path=self.db_path)
        record_timeline(awb, "customer_replied", "Customer sent a message", conversation_id=conversation_id, payload={"masked_text": masked_in[:120]}, db_path=self.db_path)

        # Opted-out customers receive nothing more
        if conv.get("opted_out") or is_opted_out(awb, conv.get("customer_phone"), db_path=self.db_path):
            return []

        # Human takeover pauses the AI agent
        if conv.get("human_takeover"):
            record_timeline(awb, "agent_paused", "Message queued for human operator (takeover active)", conversation_id=conversation_id, db_path=self.db_path)
            return []

        brand_cfg = get_brand_config(conv.get("brand"), db_path=self.db_path)
        lang = choose_supported_language(
            detect_script_language(text, fallback=conv.get("detected_language") or conv.get("preferred_language") or "en"),
            brand_cfg,
        )
        with db_tx(self.db_path) as conn:
            conn.execute("UPDATE conversations SET detected_language = ?, updated_at = ? WHERE id = ?", (lang, utc_now_iso(), conversation_id))

        client = tms_client or TMSClient(api_key=conv.get("tms_api_key") or None, db_path=self.db_path)

        # 1. Immediate STOP / opt-out guardrail
        if is_stop_intent(text):
            return await self._execute_opt_out(conv, client, lang, mask_ctx)

        # 2. Polite close on abuse
        if is_abusive(text):
            reply = CANNED["abuse_close"].get(lang, CANNED["abuse_close"]["en"])
            self._save_bot_reply(conversation_id, awb, reply, mask_ctx, conv)
            with db_tx(self.db_path) as conn:
                conn.execute(
                    "UPDATE conversations SET status = 'escalated', stage = 'closed', resolved_action = 'close_politely', updated_at = ? WHERE id = ?",
                    (utc_now_iso(), conversation_id),
                )
            record_timeline(awb, "escalated_to_ops", "Closed politely due to abusive language; no TMS write-back", conversation_id=conversation_id, db_path=self.db_path)
            return [{"text": reply}]

        # 3. Refund / discount bait guardrail
        if is_promise_bait(text):
            reply = CANNED["no_promise"].get(lang, CANNED["no_promise"]["en"])
            self._save_bot_reply(conversation_id, awb, reply, mask_ctx, conv)
            record_timeline(awb, "policy_guardrail", "Declined refund/discount request (no-promise policy)", conversation_id=conversation_id, db_path=self.db_path)
            return [{"text": reply}]

        # 4. If awaiting confirmation of a pending structured outcome
        if conv.get("stage") == "confirming" and conv.get("pending_action"):
            pending = conv["pending_action"]
            if _is_confirmation(text, pending_action=pending.get("action")):
                return await self._execute_writeback(conv, client, pending["action"], pending["payload"], lang, mask_ctx)
            if _is_rejection(text):
                with db_tx(self.db_path) as conn:
                    conn.execute(
                        "UPDATE conversations SET stage = 'collecting', pending_action_json = NULL, updated_at = ? WHERE id = ?",
                        (utc_now_iso(), conversation_id),
                    )
                reply = {
                    "en": "No problem! Please tell me the updated details (date/slot, address, prepaid, or cancel).",
                    "hinglish": "Koi baat nahi! Kripya sahi details (date/slot, address, prepaid, ya cancel) bhej dijiye.",
                    "hi": "कोई बात नहीं! कृपया सही जानकारी (तारीख/स्लॉट, पता, प्रीपेड या रद्द) भेजें।",
                    "ta": "பரவாயில்லை! சரியான விவரங்களை (தேதி/நேரம், முகவரி, ப்ரீபெய்டு அல்லது ரத்து) அனுப்பவும்.",
                }.get(lang, "No problem! Please share the updated details.")
                self._save_bot_reply(conversation_id, awb, reply, mask_ctx, conv)
                return [{"text": reply}]

        # 5. Structured extraction via Gemini (with PII masking) or deterministic fallback
        decision = await self._understand_turn(conv, text, lang, mask_ctx, brand_cfg=brand_cfg)
        intent = decision.get("intent", "clarify")
        detected_lang = choose_supported_language(decision.get("language") or lang, brand_cfg)
        extracted = decision.get("extracted") or {}
        reply = (decision.get("reply") or "").strip()

        if intent in ("reattempt", "address_update", "prepaid", "rto") and not is_action_allowed(intent, brand_cfg):
            allowed_str = ", ".join(brand_cfg.get("allowed_actions") or [])
            msg = {
                "en": f"Sorry, '{intent.replace('_', ' ')}' isn't enabled for {conv.get('brand')}. Available options: {allowed_str}.",
                "hinglish": f"Maaf kijiye, {conv.get('brand')} ke liye '{intent.replace('_', ' ')}' available nahi hai. Options: {allowed_str}.",
                "hi": f"क्षमा करें, {conv.get('brand')} के लिए '{intent.replace('_', ' ')}' उपलब्ध नहीं है। विकल्प: {allowed_str}।",
                "ta": f"மன்னிக்கவும், {conv.get('brand')} ஆர்டருக்கு '{intent.replace('_', ' ')}' வசதி இல்லை. விருப்பங்கள்: {allowed_str}.",
            }.get(detected_lang, f"Sorry, '{intent}' is not enabled for {conv.get('brand')}. Options: {allowed_str}.")
            self._save_bot_reply(conversation_id, awb, msg, mask_ctx, conv)
            record_timeline(awb, "brand_policy_blocked", f"Blocked disallowed action '{intent}' per {conv.get('brand')} config", conversation_id=conversation_id, db_path=self.db_path)
            return [{"text": msg}]

        if intent == "opt_out":
            return await self._execute_opt_out(conv, client, detected_lang, mask_ctx)

        if intent == "abuse":
            reply = CANNED["abuse_close"].get(detected_lang, CANNED["abuse_close"]["en"])
            self._save_bot_reply(conversation_id, awb, reply, mask_ctx, conv)
            with db_tx(self.db_path) as conn:
                conn.execute("UPDATE conversations SET status = 'escalated', stage = 'closed', resolved_action = 'close_politely', updated_at = ? WHERE id = ?", (utc_now_iso(), conversation_id))
            record_timeline(awb, "escalated_to_ops", "Closed politely (abuse)", conversation_id=conversation_id, db_path=self.db_path)
            return [{"text": reply}]

        if intent == "reattempt":
            date_str = (extracted.get("date") or "").strip()
            slot = normalize_slot(extracted.get("slot"))
            if not date_str:
                offset = _extract_day_offset(text)
                if offset is not None:
                    date_str = (today_ist() + timedelta(days=offset)).isoformat()
            if not slot:
                slot = _extract_slot(text)
            if not date_str or not slot:
                msg = {
                    "en": "Sure! Please share both your preferred date (today to 3 days ahead, no Sundays) and slot (morning, afternoon, or evening).",
                    "hinglish": "Zaroor! Kripya date (aaj se 3 din tak, Sunday nahi) aur slot (morning, afternoon, ya evening) dono bata dijiye.",
                    "hi": "जरूर! कृपया तारीख (आज से 3 दिन तक, रविवार छोड़कर) और स्लॉट (सुबह, दोपहर या शाम) दोनों बताएं।",
                    "ta": "நிச்சயம்! தேதி (இன்றிலிருந்து 3 நாட்களுக்குள், ஞாயிறு தவிர) மற்றும் நேரம் (காலை, மதியம், மாலை) இரண்டையும் தெரிவிக்கவும்.",
                }.get(detected_lang, "Please share both your preferred date and slot (morning/afternoon/evening).")
                self._save_bot_reply(conversation_id, awb, msg, mask_ctx, conv)
                return [{"text": msg}]

            ok, err, _ = validate_reattempt_date(date_str)
            if not ok:
                allowed = ", ".join(d.isoformat() for d in valid_reattempt_dates())
                msg = f"{err} Available dates: {allowed}."
                self._save_bot_reply(conversation_id, awb, msg, mask_ctx, conv)
                return [{"text": msg}]

            payload = {"date": date_str, "slot": slot, "note": "Customer confirmed via NDR Rescue AI"}
            return self._ask_confirmation(conv, "reattempt", payload, detected_lang, mask_ctx)

        if intent == "address_update":
            line1 = mask_ctx.unmask_text((extracted.get("line1") or "").strip())
            landmark = mask_ctx.unmask_text((extracted.get("landmark") or "").strip())
            city = mask_ctx.unmask_text((extracted.get("city") or conv.get("customer_city") or "").strip())
            pincode = (extracted.get("pincode") or extract_pincode(text) or "").strip()
            # If the LLM left a placeholder or empty line1, recover from raw customer text
            if not line1 or "<ADDRESS_" in line1:
                line1 = re.sub(
                    r",?\s*(?:pin\s*code|pincode|பின்கோடு|पिनकोड)?\s*:?\s*[1-9]\d{5}\s*$",
                    "",
                    text.strip(),
                    flags=re.IGNORECASE,
                ).strip(" ,.")
            if not line1 or not pincode or len(pincode) != 6:
                if line1:
                    with db_tx(self.db_path) as conn:
                        conn.execute(
                            "UPDATE conversations SET pending_action_json = ?, updated_at = ? WHERE id = ?",
                            (
                                json_dumps({"action": "address_draft", "payload": {"line1": line1, "landmark": landmark, "city": city}}),
                                utc_now_iso(),
                                conversation_id,
                            ),
                        )
                msg = {
                    "en": "To update your address, please share your house/flat number, a nearby landmark, and the 6-digit pincode.",
                    "hinglish": "Address update karne ke liye kripya house/flat number, landmark aur 6-digit pincode bhej dijiye.",
                    "hi": "पता अपडेट करने के लिए कृपया मकान/फ्लैट नंबर, नजदीकी लैंडमार्क और 6 अंकों का पिनकोड भेजें।",
                    "ta": "முகவரியைப் புதுப்பிக்க வீடு/ஃப்ளாட் எண், அருகிலுள்ள அடையாளம் மற்றும் 6 இலக்க பின்கோடு அனுப்பவும்.",
                }.get(detected_lang, "Please share house/flat number, landmark, and 6-digit pincode.")
                self._save_bot_reply(conversation_id, awb, msg, mask_ctx, conv)
                return [{"text": msg}]

            # Live pincode serviceability check BEFORE confirmation/write-back
            try:
                pin_resp = await client.check_pincode(pincode)
                record_timeline(
                    awb,
                    "pincode_checked",
                    f"Checked pincode {pincode}",
                    conversation_id=conversation_id,
                    payload={"pincode": pincode, "serviceable": _check_serviceable(pin_resp)},
                    db_path=self.db_path,
                )
                if not _check_serviceable(pin_resp):
                    msg = {
                        "en": f"Sorry, pincode {pincode} is currently not serviceable. Please share an alternate serviceable pincode/address or we can arrange a return.",
                        "hinglish": f"Maaf kijiye, pincode {pincode} abhi serviceable nahi hai. Kripya koi aur pincode/address bhejein ya return confirm karein.",
                        "hi": f"क्षमा करें, पिनकोड {pincode} अभी सेवा में नहीं है। कृपया कोई अन्य पिनकोड/पता भेजें।",
                        "ta": f"மன்னிக்கவும், பின்கோடு {pincode} தற்போது சேவையில் இல்லை. வேறு முகவரி/பின்கோடு அனுப்பவும்.",
                    }.get(detected_lang, f"Sorry, pincode {pincode} is not serviceable. Please provide another address.")
                    self._save_bot_reply(conversation_id, awb, msg, mask_ctx, conv)
                    return [{"text": msg}]
                if not city and pin_resp.get("city"):
                    city = str(pin_resp["city"])
            except TMSError as exc:
                logger.warning("Pincode check failed for %s: %s", pincode, exc)

            payload = {"line1": line1, "landmark": landmark or "Near main road", "city": city or "India", "pincode": pincode}
            return self._ask_confirmation(conv, "address_update", payload, detected_lang, mask_ctx)

        if intent == "prepaid":
            return self._ask_confirmation(conv, "prepaid", {"mode": "prepaid"}, detected_lang, mask_ctx)

        if intent == "rto":
            reason = (extracted.get("reason") or "Customer refused delivery").strip()
            return self._ask_confirmation(conv, "rto", {"reason": reason}, detected_lang, mask_ctx)

        if not reply:
            reply = CANNED["off_topic"].get(detected_lang, CANNED["off_topic"]["en"]).format(
                brand=conv.get("brand") or "Dellivery", awb=awb
            )
        if contains_forbidden_promise(reply):
            reply = CANNED["no_promise"].get(detected_lang, CANNED["no_promise"]["en"])
        self._save_bot_reply(conversation_id, awb, reply, mask_ctx, conv)
        return [{"text": reply}]

    async def send_reminder_if_needed(self, conversation_id: str) -> list[dict[str, str]]:
        """Send exactly one reminder if awaiting reply and not opted out / taken over."""
        conv = get_conversation(conversation_id, db_path=self.db_path)
        if not conv:
            return []
        if conv.get("opted_out") or conv.get("human_takeover") or conv.get("status") != "awaiting_reply":
            return []
        if conv.get("reminder_sent"):
            # Bonus: trigger outbound voice call fallback before handing to ops desk
            await self.trigger_voice_call(conversation_id, reason="no_reply_after_reminder")
            with db_tx(self.db_path) as conn:
                conn.execute("UPDATE conversations SET status = 'escalated', updated_at = ? WHERE id = ?", (utc_now_iso(), conversation_id))
            record_timeline(conv["awb"], "escalated_to_ops", "No reply after 1 reminder; outbound voice call triggered and handed to ops desk", conversation_id=conversation_id, db_path=self.db_path)
            return []

        lang = conv.get("detected_language") or conv.get("preferred_language") or "en"
        text = CANNED["reminder"].get(lang, CANNED["reminder"]["en"]).format(brand=conv.get("brand") or "Dellivery", awb=conv["awb"])
        mask_ctx = PIIMaskContext()
        self._save_bot_reply(conversation_id, conv["awb"], text, mask_ctx, conv)
        with db_tx(self.db_path) as conn:
            conn.execute("UPDATE conversations SET reminder_sent = 1, updated_at = ? WHERE id = ?", (utc_now_iso(), conversation_id))
        record_timeline(conv["awb"], "reminder_sent", "Sent single follow-up reminder", conversation_id=conversation_id, db_path=self.db_path)
        return [{"text": text}]

    async def trigger_voice_call(self, conversation_id: str, *, reason: str = "manual_ops") -> dict[str, Any]:
        """Place an outbound voice call fallback (mock or Twilio) and log it on the timeline."""
        conv = get_conversation(conversation_id, db_path=self.db_path)
        if not conv:
            raise KeyError(f"Conversation '{conversation_id}' not found")
        if conv.get("opted_out") or is_opted_out(conv["awb"], conv.get("customer_phone"), db_path=self.db_path):
            raise PermissionError("Customer has opted out (STOP). Outbound voice calls are blocked.")

        lang = conv.get("detected_language") or conv.get("preferred_language") or "en"
        result = await self.voice_caller.place_call(
            to_phone=conv.get("customer_phone") or "",
            name=conv.get("customer_name") or "Customer",
            brand=conv.get("brand") or "Dellivery",
            awb=conv["awb"],
            language=lang,
        )
        saved = record_voice_call(
            conversation_id=conversation_id,
            awb=conv["awb"],
            provider=result.provider,
            call_sid=result.call_sid,
            language=result.language,
            status=result.status,
            script=result.script,
            db_path=self.db_path,
        )
        record_timeline(
            conv["awb"],
            "voice_call_initiated",
            f"Outbound voice call {result.status} ({result.provider}, {result.language}, reason={reason})",
            conversation_id=conversation_id,
            payload={"call_sid": result.call_sid, "provider": result.provider, "status": result.status, "reason": reason},
            db_path=self.db_path,
        )
        return saved

    async def _understand_turn(
        self,
        conv: dict[str, Any],
        text: str,
        lang: str,
        mask_ctx: PIIMaskContext,
        brand_cfg: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.llm.configured:
            return _rule_based_extract(text, conv, lang)

        cfg = brand_cfg or get_brand_config(conv.get("brand"), db_path=self.db_path)
        history = get_messages(conv["id"], db_path=self.db_path)[-6:]
        masked_hist = [
            f"{m['role']}: {m.get('masked_text') or mask_ctx.mask_text(m['text'], known_name=conv.get('customer_name'), known_phone=conv.get('customer_phone'), known_address=conv.get('customer_address'))}"
            for m in history
        ]
        allowed_dates = [d.isoformat() for d in valid_reattempt_dates()]
        user_prompt = (
            f"Brand: {conv.get('brand')}\n"
            f"Brand tone: {cfg.get('tone', 'friendly')}\n"
            f"Brand allowed actions: {cfg.get('allowed_actions')}\n"
            f"Brand supported languages: {cfg.get('languages')}\n"
            f"Reason code: {conv.get('reason_code')}\n"
            f"Detected language: {lang}\n"
            f"Today (IST): {today_ist().isoformat()}\n"
            f"Allowed reattempt dates (no Sundays): {allowed_dates}\n"
            f"City hint: {conv.get('customer_city') or ''}\n"
            f"Conversation history (PII masked):\n" + "\n".join(masked_hist)
        )
        try:
            resp = await self.llm.generate_json(SYSTEM_PROMPT, user_prompt)
            with db_tx(self.db_path) as conn:
                conn.execute(
                    """
                    UPDATE conversations
                    SET total_input_tokens = total_input_tokens + ?,
                        total_output_tokens = total_output_tokens + ?,
                        estimated_cost_inr = estimated_cost_inr + ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (resp.input_tokens, resp.output_tokens, resp.cost_inr, utc_now_iso(), conv["id"]),
                )
            record_timeline(
                conv["awb"],
                "llm_decision",
                f"Gemini ({self.llm.model}) classified intent='{resp.data.get('intent')}' ({resp.input_tokens}+{resp.output_tokens} tok, ₹{resp.cost_inr:.4f})",
                conversation_id=conv["id"],
                payload={
                    "provider": resp.provider,
                    "model": self.llm.model,
                    "intent": resp.data.get("intent"),
                    "input_tokens": resp.input_tokens,
                    "output_tokens": resp.output_tokens,
                    "cost_inr": resp.cost_inr,
                },
                db_path=self.db_path,
            )
            return resp.data or _rule_based_extract(text, conv, lang)
        except Exception as exc:
            logger.warning("LLM failed (%s); falling back to rule-based extractor", exc)
            record_timeline(
                conv["awb"],
                "llm_fallback",
                f"Gemini call failed ({type(exc).__name__}); used rule-based fallback",
                conversation_id=conv["id"],
                payload={"error": str(exc)[:180]},
                db_path=self.db_path,
            )
            return _rule_based_extract(text, conv, lang)

    def _ask_confirmation(
        self,
        conv: dict[str, Any],
        action: str,
        payload: dict[str, Any],
        lang: str,
        mask_ctx: PIIMaskContext,
    ) -> list[dict[str, str]]:
        conv_id = conv["id"]
        awb = conv["awb"]
        with db_tx(self.db_path) as conn:
            conn.execute(
                "UPDATE conversations SET stage = 'confirming', pending_action_json = ?, detected_language = ?, updated_at = ? WHERE id = ?",
                (json_dumps({"action": action, "payload": payload}), lang, utc_now_iso(), conv_id),
            )
        msg = _confirmation_message(action, payload, lang, awb)
        self._save_bot_reply(conv_id, awb, msg, mask_ctx, conv)
        record_timeline(awb, "awaiting_confirmation", f"Asking customer to confirm {action}", conversation_id=conv_id, payload=mask_dict_for_log(payload), db_path=self.db_path)
        return [{"text": msg}]

    async def _execute_writeback(
        self,
        conv: dict[str, Any],
        client: TMSClient,
        action: str,
        payload: dict[str, Any],
        lang: str,
        mask_ctx: PIIMaskContext,
    ) -> list[dict[str, str]]:
        conv_id = conv["id"]
        awb = conv["awb"]
        record_timeline(awb, "tms_write_started", f"Writing {action} to TMS", conversation_id=conv_id, payload=mask_dict_for_log(payload), db_path=self.db_path)

        try:
            if action == "reattempt":
                result = await client.schedule_reattempt(awb, payload["date"], payload["slot"], payload.get("note", ""))
            elif action == "address_update":
                result = await client.update_address(awb, payload["line1"], payload["landmark"], payload["city"], payload["pincode"])
            elif action == "prepaid":
                result = await client.switch_to_prepaid(awb)
            elif action == "rto":
                result = await client.mark_rto(awb, payload.get("reason", "Customer refused delivery"))
            else:
                raise ValueError(f"Unsupported write-back action: {action}")
        except TMSError as exc:
            record_timeline(awb, "tms_write_failed", f"TMS write failed for {action}: {exc}", conversation_id=conv_id, db_path=self.db_path)
            with db_tx(self.db_path) as conn:
                conn.execute("UPDATE conversations SET status = 'escalated', updated_at = ? WHERE id = ?", (utc_now_iso(), conv_id))
            err_msg = "Sorry, we hit a temporary system issue updating your delivery. Our ops team has been notified and will complete this shortly."
            self._save_bot_reply(conv_id, awb, err_msg, mask_ctx, conv)
            return [{"text": err_msg}]

        now = utc_now_iso()
        with db_tx(self.db_path) as conn:
            conn.execute(
                """
                UPDATE conversations
                SET status = 'resolved',
                    stage = 'closed',
                    resolved_action = ?,
                    resolved_payload_json = ?,
                    pending_action_json = NULL,
                    resolved_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (action, json_dumps(payload), now, now, conv_id),
            )
        record_timeline(
            awb,
            "tms_write_succeeded",
            f"TMS updated ({action}, dedup={result.get('deduplicated', False)})",
            conversation_id=conv_id,
            payload={"idempotency_key": result.get("idempotency_key"), "deduplicated": result.get("deduplicated", False)},
            db_path=self.db_path,
        )
        msg = _success_message(action, payload, lang, awb)
        self._save_bot_reply(conv_id, awb, msg, mask_ctx, conv)
        return [{"text": msg}]

    async def _execute_opt_out(
        self,
        conv: dict[str, Any],
        client: TMSClient,
        lang: str,
        mask_ctx: PIIMaskContext,
    ) -> list[dict[str, str]]:
        conv_id = conv["id"]
        awb = conv["awb"]
        mark_opted_out(awb, conv.get("customer_phone"), db_path=self.db_path)
        try:
            await client.opt_out(awb)
            record_timeline(awb, "opt_out", "Customer opted out (STOP); TMS opt-out recorded", conversation_id=conv_id, db_path=self.db_path)
        except TMSError as exc:
            record_timeline(awb, "opt_out_tms_error", f"Opted out locally; TMS opt-out call failed: {exc}", conversation_id=conv_id, db_path=self.db_path)
        reply = CANNED["opt_out"].get(lang, CANNED["opt_out"]["en"])
        self._save_bot_reply(conv_id, awb, reply, mask_ctx, conv)
        return [{"text": reply}]

    def _save_bot_reply(
        self,
        conversation_id: str,
        awb: str,
        text: str,
        mask_ctx: PIIMaskContext,
        conv: dict[str, Any],
    ) -> None:
        safe_text = text
        if contains_forbidden_promise(safe_text):
            lang = conv.get("detected_language") or "en"
            safe_text = CANNED["no_promise"].get(lang, CANNED["no_promise"]["en"])
        brand_cfg = get_brand_config(conv.get("brand"), db_path=self.db_path)
        lang = conv.get("detected_language") or conv.get("preferred_language") or "en"
        safe_text = apply_tone(safe_text, brand_cfg.get("tone"), lang)
        masked = mask_ctx.mask_text(
            safe_text,
            known_name=conv.get("customer_name"),
            known_phone=conv.get("customer_phone"),
            known_address=conv.get("customer_address"),
        )
        add_message(conversation_id, "assistant", safe_text, masked_text=masked, db_path=self.db_path)
