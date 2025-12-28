"""AI extractor (LLM) for sales fields.
Env: OPENAI_API_KEY, optional OPENAI_BASE (default https://api.openai.com)
Input: OCR text (already Japanese). Output: dict with sale_date, sale_price, fee, shipping.
"""
from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_SYS = """
You are an extraction engine for Japanese sales receipts.
Return ONLY a JSON object wrapped in triple backticks with info string json (```json ... ```).
The JSON must contain exactly these keys: sale_date, sale_price, fee, shipping, transaction_id, buyer_name, buyer_addr, platform.
- Use null when a value is missing.
- sale_date must be YYYY-MM-DD when possible.
- Monetary values must be numbers with no commas or currency symbols.
- Do not include any extra keys, text, or explanation.
"""
_USR_TPL = "Text:\n```\n{txt}\n```"

_AMT = re.compile(r"[¥￥]?\s*([1-9][\d,\.\uFF0E]*)")


def _to_int(token: str) -> Optional[int]:
    cleaned = (
        token.replace("\u00a5", "")
        .replace("\uffe5", "")
        .replace("\\", "")
        .replace(",", "")
        .replace(".", "")
        .replace("\uff0e", "")
        .strip()
    )
    return int(cleaned) if cleaned.isdigit() else None


def _grab_after(label_regex: str, text: str, window: int = 120) -> Optional[int]:
    """Pick the first amount immediately after the label (cross-line aware)."""
    match = re.search(label_regex, text)
    if not match:
        return None
    segment = text[match.end() : match.end() + window]
    amt_match = _AMT.search(segment)
    return _to_int(amt_match.group(1)) if amt_match else None


def _norm_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    token = str(value)
    token = (
        token.replace("\\", "")
        .replace("\u00a5", "")
        .replace("\uffe5", "")
        .replace(",", "")
        .replace(".", "")
        .replace("\uff0e", "")
        .strip()
    )
    return int(token) if token.isdigit() else None


def _norm_date(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    normalized = value.replace("年", "-").replace("月", "-").replace("日", " ")
    match = re.search(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})", normalized)
    if not match:
        return None
    year, month, day = match.groups()
    return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"


def _norm_str(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _norm_list(value: Any, *, as_int: bool = False) -> list:
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        if as_int:
            val = _norm_int(item)
            if val is not None:
                out.append(val)
        else:
            text = _norm_str(item)
            if text:
                out.append(text)
    seen = set()
    dedup: list = []
    for item in out:
        if item in seen:
            continue
        seen.add(item)
        dedup.append(item)
    return dedup


def _strip_fences(payload: str) -> str:
    match = re.search(r"```json\s*(.*?)\s*```", payload, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else payload


def ai_extract_from_text(ocr_text: str) -> Optional[Dict[str, Any]]:
    api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        logger.warning("[AI] skip: missing OPENAI_API_KEY")
        return None

    base = os.getenv("OPENAI_BASE", "https://api.openai.com").rstrip("/")
    url = f"{base}/v1/chat/completions"
    body = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": _SYS},
            {"role": "user", "content": _USR_TPL.format(txt=ocr_text[:8000])},
        ],
        "temperature": 0,
    }
    req = urllib.request.Request(
        url=url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "ignore")
        logger.warning("[AI] HTTP %s: %s", getattr(exc, "code", "?"), detail)
        return None
    except Exception as exc:
        logger.warning("[AI] request failed: %s", exc)
        return None

    content = payload.get("choices", [{}])[0].get("message", {}).get("content", "{}") or "{}"
    try:
        data = json.loads(_strip_fences(content))
    except json.JSONDecodeError:
        data = {}
    normalized = {
        "sale_date": _norm_date(data.get("sale_date")) or "",
        "sale_price": _norm_int(data.get("sale_price")),
        "fee": _norm_int(data.get("fee")),
        "shipping": _norm_int(data.get("shipping")),
        "buyer_name": _norm_str(data.get("buyer_name")),
        "buyer_addr": _norm_str(data.get("buyer_addr")),
        "platform": _norm_str(data.get("platform")),
        "transaction_id": _norm_str(data.get("transaction_id")),
    }
    print("[sales_ocr] llm_extracted:", normalized)
    return normalized


def hybrid_extract_from_text(ocr_text: str) -> Optional[Dict[str, Any]]:
    """
    1) Try the heuristic parser first (label-aware, stable for known formats)
    2) Fill only missing fields with the AI extraction
    3) Finally enforce label-near rules to correct any AI mix-ups
    """
    sp_amount_near_labels = None
    sp_first_date = None
    SP_ALT_PRICE = SP_ALT_FEE = SP_ALT_SHIP = SP_ALT_DT = None
    try:
        from app.postprocess.sales_parser import (
            parse_marketplace_to_sales_json,
            _amount_near_labels as sp_amount_near_labels,
            _first_date as sp_first_date,
            ALT_PRICE as SP_ALT_PRICE,
            ALT_FEE as SP_ALT_FEE,
            ALT_SHIP as SP_ALT_SHIP,
            ALT_DT as SP_ALT_DT,
        )

        heuristic = parse_marketplace_to_sales_json(ocr_text) or {}
    except Exception:
        heuristic = {}

    ai_data = ai_extract_from_text(ocr_text) or {}
    merged: Dict[str, Any] = {
        "sale_date": heuristic.get("sale_date") or ai_data.get("sale_date") or "",
        "sale_price": heuristic.get("sale_price") or ai_data.get("sale_price"),
        "fee": heuristic.get("fee") or ai_data.get("fee"),
        "shipping": heuristic.get("shipping") or ai_data.get("shipping"),
        "buyer_name": ai_data.get("buyer_name", ""),
        "buyer_addr": ai_data.get("buyer_addr", ""),
        "platform": ai_data.get("platform", ""),
        "transaction_id": heuristic.get("transaction_id") or ai_data.get("transaction_id") or "",
    }

    try:
        price_label = r"(?:商品代金|販売金額)\s*"
        fee_label = r"(?:販売手数料|手数料)\s*"
        ship_label = r"(?:配送料|送料)\s*"
        price_fix = _grab_after(price_label, ocr_text)
        fee_fix = _grab_after(fee_label, ocr_text)
        ship_fix = _grab_after(ship_label, ocr_text)

        if price_fix is None and sp_amount_near_labels and SP_ALT_PRICE:
            price_fix = sp_amount_near_labels(ocr_text, SP_ALT_PRICE, lookahead=4)
        if fee_fix is None and sp_amount_near_labels and SP_ALT_FEE:
            fee_fix = sp_amount_near_labels(ocr_text, SP_ALT_FEE, lookahead=3)
        if ship_fix is None and sp_amount_near_labels and SP_ALT_SHIP:
            ship_fix = sp_amount_near_labels(ocr_text, SP_ALT_SHIP, lookahead=3)

        if price_fix is not None:
            merged["sale_price"] = price_fix
        if fee_fix is not None:
            merged["fee"] = fee_fix
        if ship_fix is not None:
            merged["shipping"] = ship_fix
        if not merged.get("sale_date") and sp_first_date:
            date_source = ocr_text
            if SP_ALT_DT:
                for label in SP_ALT_DT:
                    idx = ocr_text.find(label)
                    if idx >= 0:
                        date_source = ocr_text[idx : idx + 64]
                        break
            merged["sale_date"] = sp_first_date(date_source)
    except Exception:
        pass

    return merged
