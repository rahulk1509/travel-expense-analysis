"""Optional LLM extraction of bill fields from OCR text (off by default).

Two optional architectures were discussed:

1. Fine-tune an OCR model through OpenRouter. OpenRouter routes chat/LLM
   completions; it does not offer OCR model fine-tuning. Improving the local
   reader means more parsing rules or a locally trained OCR model.
2. OCR text (as JSON) -> LLM -> structured JSON -> website. This module is
   that path.

Privacy: enabling this sends bill text off this machine. The default is off,
and the local regex reader in ``ocr.py`` remains the source of truth for
anything it can fill. The LLM only fills fields that are still empty after
the local pass, and its values are marked as OCR suggestions exactly like
local reads.

Environment variables:
    LLM_EXTRACTION=1           turn the path on
    OPENROUTER_API_KEY=...     required when on
    OPENROUTER_MODEL=...       model id (default: openrouter/auto)
    OPENROUTER_URL=...         endpoint override (default below)
"""

import datetime as dt
import json
import logging
import os
from decimal import Decimal, InvalidOperation

import requests

from .models import MAX_MONEY
from .ocr import gstin_checksum_valid

logger = logging.getLogger(__name__)

DEFAULT_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "openrouter/auto"
TIMEOUT_SECONDS = 20

SYSTEM_PROMPT = (
    "You extract fields from OCR text of an Indian travel bill. "
    "Return ONLY a JSON object with these keys: "
    '"date" (YYYY-MM-DD or null), "amount" (number or null), '
    '"vendor" (string or null), "gst" (15-character GSTIN or null). '
    "Do not guess a value that is not printed in the text. "
    "The amount is the grand total the customer pays."
)


def is_enabled():
    """True only when the opt-in switch and an API key are both present."""
    return (
        os.environ.get("LLM_EXTRACTION", "0") == "1"
        and bool(os.environ.get("OPENROUTER_API_KEY"))
    )


def _clean(data):
    """Validate the model's JSON before any value reaches the database."""
    if not isinstance(data, dict):
        return {}
    out = {}

    raw_date = data.get("date")
    if isinstance(raw_date, str) and raw_date.strip():
        try:
            parsed = dt.date.fromisoformat(raw_date.strip()[:10])
            if 2000 <= parsed.year <= 2100:
                out["date"] = parsed
        except ValueError:
            pass

    raw_amount = data.get("amount")
    if raw_amount is not None and not isinstance(raw_amount, bool):
        try:
            amount = Decimal(str(raw_amount).replace(",", "").strip())
            amount = amount.quantize(Decimal("0.01"))
            if Decimal("0") <= amount <= MAX_MONEY:
                out["amount"] = amount
        except (InvalidOperation, ValueError):
            pass

    raw_vendor = data.get("vendor")
    if isinstance(raw_vendor, str) and raw_vendor.strip():
        out["vendor"] = raw_vendor.strip()[:150]

    raw_gst = data.get("gst")
    if isinstance(raw_gst, str):
        gst = raw_gst.strip().upper().replace(" ", "")
        if gstin_checksum_valid(gst):
            out["gst"] = gst

    return out


def _request_payload(text, model):
    return {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            # OCR text is sent as JSON so the model sees clear field boundaries.
            {"role": "user", "content": json.dumps({"ocr_text": text})},
        ],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }


def extract_with_llm(text):
    """Ask the configured LLM for bill fields; return a cleaned dict or None.

    Never raises: a network error, bad JSON or an invalid value is logged and
    the caller keeps the local OCR result.
    """
    if not is_enabled() or not text:
        return None

    url = os.environ.get("OPENROUTER_URL", DEFAULT_URL)
    model = os.environ.get("OPENROUTER_MODEL", DEFAULT_MODEL)
    headers = {
        "Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}",
        "Content-Type": "application/json",
    }

    try:
        response = requests.post(
            url,
            headers=headers,
            json=_request_payload(text, model),
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        data = json.loads(content)
    except Exception as exc:  # network, HTTP, bad envelope or bad JSON
        logger.warning("LLM extraction failed (%s); keeping local OCR result", exc)
        return None

    return _clean(data)
