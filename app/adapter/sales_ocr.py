import json
import re
from typing import Any, Dict, List

from app.adapter.llm_adapter import LLMAdapter
from datetime import datetime, date

SALES_SYSTEM_PROMPT = """You are an accounting data extractor for SALES receipts.
Return ONLY a JSON object wrapped in ```json ... ``` fences with exactly these keys:
sale_date, sale_price, fee, shipping, transaction_id, buyer_name, buyer_addr, platform.
Monetary values must be numeric (no currency symbols or commas). Use YYYY-MM-DD for dates.
Do not include explanations or extra keys."""


def _strip_fences(payload: str) -> str:
    match = re.search(r"```json\s*(.*?)\s*```", payload, re.DOTALL | re.IGNORECASE)
    return match.group(1).strip() if match else payload


def _normalize_date(dt: Any) -> str:
    """
    Normalize various date formats to 'YYYY-MM-DD' (no time part).
    """
    if dt is None:
        return ""

    if isinstance(dt, (datetime, date)):
        return dt.strftime("%Y-%m-%d")

    s = str(dt).strip()
    if not s:
        return ""

    # 数字だけ抜き出す
    digits = re.sub(r"\D+", "", s)

    # 純数字パターンの処理
    if digits:
        try:
            if len(digits) == 8:
                # YYYYMMDD
                y = int(digits[0:4])
                m = int(digits[4:6])
                d = int(digits[6:8])
                return f"{y:04d}-{m:02d}-{d:02d}"

            elif len(digits) == 11:
                # YYYYMM D HHMM という崩れたパターン想定（例: 2025 11 6 16 25 -> 20251161625）
                y = int(digits[0:4])
                m = int(digits[4:6])
                d = int(digits[6:7])  # 日付は1桁だけ見る
                return f"{y:04d}-{m:02d}-{d:02d}"

            elif len(digits) >= 12:
                # YYYYMMDDHHMM... -> 先頭8桁を日付として扱う
                y = int(digits[0:4])
                m = int(digits[4:6])
                d = int(digits[6:8])
                return f"{y:04d}-{m:02d}-{d:02d}"
        except ValueError:
            # 数値としておかしければ、下のフォーマット総当たりにフォールバック
            pass

    # フォーマット付き文字列を総当たり
    for fmt in (
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%Y.%m.%d",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
        "%Y年%m月%d日",
        "%Y年%m月%d日 %H:%M",
    ):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue

    # どうしても解釈できなければ元文字列
    return s





def _clean_buyer_name(name: str) -> str:
    if not name:
        return ""
    honorifics = ["様", "さま", "サマ", "ｻﾏ", "殿"]
    for h in honorifics:
        if name.endswith(h):
            name = name[: -len(h)]
    return name.strip()


def _coerce_int(value: Any) -> Any:
    try:
        if value is None or value is True or value is False:
            return value
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str):
            digits = "".join(ch for ch in value if ch.isdigit() or ch in {".", "-", "+"})
            if not digits:
                return value
            return int(float(digits))
    except Exception:
        return value
    return value


def _is_number(value: Any) -> bool:
    coerced = _coerce_int(value)
    return isinstance(coerced, int)


def _to_candidate_field(value: Any, fallback_candidates: List[Any] | None = None) -> Dict[str, Any]:
    candidates = []
    if isinstance(fallback_candidates, list):
        candidates = fallback_candidates
    elif value not in (None, ""):
        candidates = [value]
    return {
        "main": value or "",
        "candidates": candidates,
    }


def _extract_all_candidates(data: Dict[str, Any], keys: List[str]) -> List[Any]:
    seen = set()
    values: List[Any] = []
    for key in keys:
        if key in data:
            val = data.get(key)
            if val in (None, ""):
                continue
            coerced = _coerce_int(val)
            if coerced not in seen:
                seen.add(coerced)
                values.append(coerced)
    return values


def ocr_to_sales_form(raw_ocr_data: Any) -> Dict[str, Any]:
    """
    Parses raw sales OCR data and maps it to the simplified Sales UI form fields.
    """
    data: Dict[str, Any]
    if isinstance(raw_ocr_data, str):
        try:
            data = json.loads(_strip_fences(raw_ocr_data))
        except Exception:
            data = {}
    elif isinstance(raw_ocr_data, dict):
        data = raw_ocr_data
    else:
        data = {}

    print("[sales_ocr] raw_ocr_data keys:", list(data.keys()))

    def first(*keys: str) -> Any:
        for key in keys:
            if key in data and data.get(key) not in (None, ""):
                return data.get(key)
        return None

    date_val = first("sale_date", "date", "sold_at", "transaction_date") or ""
    date_candidates = _extract_all_candidates(data, ["sale_date", "date", "sold_at", "transaction_date"])
    txn_val = first("transaction_id", "txn_id", "order_id") or ""
    raw_buyer_name = first("buyer_name", "customer_name") or ""
    buyer_name_val = _clean_buyer_name(raw_buyer_name)
    buyer_addr_val = first("buyer_address", "buyer_addr", "customer_address") or ""
    platform_val = first("platform", "marketplace") or ""

    total_price_main = _coerce_int(first("sale_price", "total_price", "price")) or 0
    fee_main = _coerce_int(first("fee", "fee_amount", "commission")) or 0
    shipping_main = _coerce_int(first("shipping", "shipping_amount", "postage")) or 0

    amounts: set[int] = set()
    for key in ["sale_price", "fee", "shipping"]:
        if key in data and _is_number(data[key]):
            amounts.add(int(_coerce_int(data[key])))
    for item in data.get("items", []) or []:
        if isinstance(item, dict) and _is_number(item.get("price")):
            amounts.add(int(_coerce_int(item.get("price"))))
    for amt in data.get("raw_amounts", []) or []:
        if _is_number(amt):
            amounts.add(int(_coerce_int(amt)))
    amount_candidates = sorted(amounts)
    if amount_candidates:
        total_price_main = max(amount_candidates)

    return {
        "date": _to_candidate_field(_normalize_date(date_val), [_normalize_date(c) for c in date_candidates]),
        "total_price": _to_candidate_field(total_price_main, amount_candidates),
        "fee": _to_candidate_field(fee_main, amount_candidates),
        "shipping": _to_candidate_field(shipping_main, amount_candidates),
        "transaction_id": _to_candidate_field(txn_val, [txn_val]),
        "buyer_name": _to_candidate_field(buyer_name_val, [_clean_buyer_name(raw_buyer_name)]),
        "buyer_address": _to_candidate_field(buyer_addr_val, [buyer_addr_val]),
        "platform": _to_candidate_field(platform_val, [platform_val]),
    }


def run_sales_ocr(image_path: str) -> Dict[str, Any]:
    """
    Runs OCR process on the sales receipt image and extracts data via LLM/Vision API.
    Returns UI-friendly dict.
    """
    print("[sales_ocr] REAL pipeline called for:", image_path)
    print("[sales_ocr] starting OCR + LLM pipeline")
    adapter = LLMAdapter()
    if hasattr(adapter, "process_image"):
        raw_text = adapter.process_image(image_path, SALES_SYSTEM_PROMPT)  # type: ignore[attr-defined]
    else:
        raw_text = adapter.extract(image_path, mode="sales")  # type: ignore[attr-defined]

    if isinstance(raw_text, dict):
        raw_json = raw_text
    else:
        try:
            raw_json = json.loads(_strip_fences(raw_text))
        except Exception:
            raw_json = {}

    print("[sales_ocr] llm_extracted:", raw_json)

    listing = ocr_to_sales_form(raw_json)
    print(f"[sales_ocr] listing created: {listing}")
    return listing
