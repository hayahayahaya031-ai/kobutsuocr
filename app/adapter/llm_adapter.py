from __future__ import annotations

import base64
import json
import os
import re
from typing import Any, Dict, List, Optional

from openai import OpenAI

PURCHASE_PROMPT = (
    "You are an accounting data extractor.\n"
    "The receipt is in JAPANESE. Work in 'shakyo mode' (写経モード):\n"
    "- For Japanese text fields, COPY what you see instead of translating or paraphrasing.\n"
    "Read the provided purchase receipt image and return ONLY a JSON object "
    "wrapped in ```json ... ``` fences with this schema:\n"
    "{\n"
    '  "supplier_name": string | null,\n'
    '  "supplier_address": string | null,\n'
    '  "purchase_date": string | null,\n'
    '  "purchase_amount": number | null,\n'
    '  "tax_rate": number | null,\n'
    '  "items": [\n'
    '    {\n'
    '      "name": string | null,\n'
    '      "qty": number | null,\n'
    '      "unit_price": number | null,\n'
    '      "line_total": number | null,\n'
    '      "serial": string | null,\n'
    '      "features": string | null\n'
    "    }\n"
    "  ],\n"
    '  "fee_amount": number | null,\n'
    '  "shipping_amount": number | null,\n'
    '  "raw_amounts": [number, ...]\n'
    "}\n"
    "Rules:\n"
    "- The receipt is in JAPANESE. Do NOT translate Japanese text into English.\n"
    "- For supplier_name and supplier_address, copy the Japanese text exactly as printed "
    "(kanji/kana/latin, including 株式会社 / 有限会社, etc.). Do not expand or shorten company types.\n"
    "- For items[].name / items[].serial / items[].features, also copy the text exactly as printed "
    "without paraphrasing or 'cleaning up' the wording.\n"
    "- If some characters are unreadable, you may keep that part as-is or replace only the unreadable characters "
    "with '□', but never guess new words.\n"
    "- Do NOT invent addresses, company names, or item names. If you cannot read them, use null.\n"
    "- Everything must be valid JSON (no comments, no trailing commas) and wrapped in ```json ... ``` fences.\n"
    "- All monetary amounts must be numeric (no currency symbols or commas).\n"
    "- raw_amounts: include every monetary amount you see (totals, unit prices, shipping, fee, tax amounts, etc.).\n"
    "- Prefer per-line prices in items (unit_price/line_total). Use the grand total ONLY in purchase_amount.\n"
    "- If a value cannot be found, set it to null."
)


SALES_PROMPT = (
    "You are an accounting data extractor.\n"
    "The receipt is in JAPANESE. Work in 'shakyo mode' (写経モード):\n"
    "- For Japanese text fields, COPY what you see instead of translating or paraphrasing.\n"
    "Read the provided SALES receipt image and return ONLY a JSON object "
    "wrapped in ```json ... ``` fences with this schema:\n"
    "{\n"
    '  "sale_date": string | null,\n'
    '  "sale_price": number | null,\n'
    '  "fee": number | null,\n'
    '  "shipping": number | null,\n'
    '  "transaction_id": string | null,\n'
    '  "buyer_name": string | null,\n'
    '  "buyer_addr": string | null,\n'
    '  "platform": string | null,\n'
    '  "items": [\n'
    '    {\n'
    '      "name": string | null,\n'
    '      "qty": number | null,\n'
    '      "price": number | null,\n'
    '      "model": string | null,\n'
    '      "features": string | null\n'
    "    }\n"
    "  ],\n"
    '  "raw_amounts": [number, ...]\n'
    "}\n"
    "Rules:\n"
    "- The receipt is in JAPANESE. Do NOT translate Japanese text into English.\n"
    "- For buyer_name and buyer_addr, copy the Japanese text exactly as printed "
    "(kanji/kana/latin). Do not normalize or translate.\n"
    "- For platform and items[].name / items[].model / items[].features, also copy what you see as-is "
    "without changing wording or language.\n"
    "- If some characters are unreadable, you may keep that part as-is or replace only the unreadable characters "
    "with '□', but never guess new words.\n"
    "- Do NOT invent buyer names, addresses, or platform names. If you cannot read them, use null.\n"
    "- Everything must be valid JSON (no comments, no trailing commas) and wrapped in ```json ... ``` fences.\n"
    "- All monetary amounts must be numeric (no currency symbols or commas).\n"
    "- raw_amounts: include every monetary amount you see (totals, unit prices, shipping, fee, tax amounts, etc.).\n"
    "- If a value cannot be found, set it to null."
)



class LLMAdapter:
    def __init__(self) -> None:
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        self.client = OpenAI(api_key=api_key)
        self.model = os.environ.get("LLM_MODEL", "gpt-4o-mini")

    def _coerce_int(self, value: Any) -> Optional[int]:
        try:
            if value is None or isinstance(value, bool):
                return None
            if isinstance(value, (int, float)):
                return int(value)
            if isinstance(value, str):
                digits = "".join(ch for ch in value if ch.isdigit() or ch in {".", "-", "+"})
                if not digits:
                    return None
                return int(float(digits))
        except Exception:
            return None
        return None

    def _png_to_data_url(self, png_path: str) -> str:
        with open(png_path, "rb") as fh:
            b64 = base64.b64encode(fh.read()).decode("utf-8")
        return f"data:image/png;base64,{b64}"

    def extract(self, png_path: str, *, mode: str = "purchase") -> Dict[str, Any]:
        """
        Run OCR via LLM and return normalized JSON (purchase or sales).
        """
        img_data_url = self._png_to_data_url(png_path)
        prompt = PURCHASE_PROMPT if mode == "purchase" else SALES_PROMPT
        resp = self.client.responses.create(
            model=self.model,
            input=[
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": prompt},
                        {"type": "input_image", "image_url": img_data_url},
                    ],
                }
            ],
            temperature=0,
            max_output_tokens=600,
        )
        text = (getattr(resp, "output_text", "") or "").strip()
        if os.environ.get("DEBUG_LLM") == "1":
            dbg_path = os.path.join("app", "storage", "llm_debug.txt")
            try:
                with open(dbg_path, "a", encoding="utf-8") as fh:
                    fh.write("\n=== RAW ===\n")
                    fh.write(text + "\n")
            except Exception:
                pass

        if mode == "sales":
            return self._parse_sales_response(text, png_path)

        out: Dict[str, Any] = {
            "supplier_name": None,
            "supplier_address": None,
            "purchase_date": None,
            "purchase_amount": None,
            "tax_rate": None,
            "items": [],
            "fee_amount": None,
            "shipping_amount": None,
            "raw_amounts": [],
            "parsed": text,
        }
        try:
            json_str = text
            fenced_match = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
            if fenced_match:
                json_str = fenced_match.group(1).strip()

            parsed = json.loads(json_str)
            if isinstance(parsed, dict):
                out["supplier_name"] = parsed.get("supplier_name")
                out["supplier_address"] = parsed.get("supplier_address")
                out["purchase_date"] = parsed.get("purchase_date")
                out["purchase_amount"] = self._coerce_int(parsed.get("purchase_amount"))
                out["tax_rate"] = self._coerce_int(parsed.get("tax_rate"))
                out["fee_amount"] = self._coerce_int(parsed.get("fee_amount"))
                out["shipping_amount"] = self._coerce_int(parsed.get("shipping_amount"))

                raw_amounts: List[Any] = parsed.get("raw_amounts") or []
                normalized_amounts: List[int] = []
                for amt in raw_amounts:
                    coerced = self._coerce_int(amt)
                    if coerced is not None:
                        normalized_amounts.append(coerced)
                out["raw_amounts"] = normalized_amounts

                items: List[Dict[str, Any]] = []
                raw_items = parsed.get("items")
                if isinstance(raw_items, list) and raw_items:
                    for raw_item in raw_items:
                        if not isinstance(raw_item, dict):
                            continue
                        unit_price = self._coerce_int(raw_item.get("unit_price"))
                        line_total = self._coerce_int(raw_item.get("line_total"))
                        price_value = unit_price if unit_price not in (None, 0) else line_total
                        item_payload: Dict[str, Any] = {
                            "name": raw_item.get("name"),
                            "qty": self._coerce_int(raw_item.get("qty")) or 1,
                            "unit_price": unit_price,
                            "line_total": line_total,
                            "price": price_value if price_value is not None else 0,
                            "model": raw_item.get("serial") or raw_item.get("model"),
                            "features": raw_item.get("features") or raw_item.get("description"),
                        }
                        items.append(item_payload)
                else:
                    legacy_name = parsed.get("item_name") or ""
                    legacy_price = self._coerce_int(parsed.get("purchase_amount"))
                    items.append(
                        {
                            "name": legacy_name,
                            "qty": 1,
                            "unit_price": legacy_price,
                            "line_total": legacy_price,
                            "price": legacy_price or 0,
                            "model": parsed.get("serial"),
                            "features": "",
                        }
                    )
                out["items"] = items
                out["parsed"] = text
            else:
                out["parsed"] = text
        except Exception:
            out["parsed"] = text

        out.setdefault("engine", "llm")
        out.setdefault("raw_text", png_path)
        return out

    def _parse_sales_response(self, text: str, png_path: str) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "sale_date": None,
            "sale_price": None,
            "fee": None,
            "shipping": None,
            "transaction_id": None,
            "buyer_name": None,
            "buyer_addr": None,
            "platform": None,
            "items": [],
            "raw_amounts": [],
            "parsed": text,
        }
        try:
            json_str = text
            fenced_match = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL | re.IGNORECASE)
            if fenced_match:
                json_str = fenced_match.group(1).strip()

            parsed = json.loads(json_str)
            if isinstance(parsed, dict):
                out["sale_date"] = parsed.get("sale_date")
                out["sale_price"] = self._coerce_int(parsed.get("sale_price"))
                out["fee"] = self._coerce_int(parsed.get("fee"))
                out["shipping"] = self._coerce_int(parsed.get("shipping"))
                out["transaction_id"] = parsed.get("transaction_id")
                out["buyer_name"] = parsed.get("buyer_name")
                out["buyer_addr"] = parsed.get("buyer_addr")
                out["platform"] = parsed.get("platform")

                raw_amounts: List[Any] = parsed.get("raw_amounts") or []
                normalized_amounts: List[int] = []
                for amt in raw_amounts:
                    coerced = self._coerce_int(amt)
                    if coerced is not None:
                        normalized_amounts.append(coerced)
                out["raw_amounts"] = normalized_amounts

                items: List[Dict[str, Any]] = []
                raw_items = parsed.get("items")
                if isinstance(raw_items, list) and raw_items:
                    for raw_item in raw_items:
                        if not isinstance(raw_item, dict):
                            continue
                        price_value = self._coerce_int(raw_item.get("price"))
                        qty_value = self._coerce_int(raw_item.get("qty")) or 1
                        item_payload: Dict[str, Any] = {
                            "name": raw_item.get("name"),
                            "qty": qty_value,
                            "price": price_value if price_value is not None else 0,
                            "model": raw_item.get("model") or raw_item.get("serial"),
                            "features": raw_item.get("features") or raw_item.get("description"),
                        }
                        items.append(item_payload)
                out["items"] = items
                out["parsed"] = text
            else:
                out["parsed"] = text
        except Exception:
            out["parsed"] = text

        out.setdefault("engine", "llm")
        out.setdefault("raw_text", png_path)
        print("[llm_adapter] sales listing:", out)
        return out


def get_adapter() -> LLMAdapter:
    return LLMAdapter()


# Maintain compatibility with previous import name.
LlmAdapter = LLMAdapter


def adapt_lson_to_listing(path: str) -> Optional[Dict[str, Any]]:
    """Backward-compatible adapter expected by app.io.writer."""
    try:
        if "load_lson" in globals() and "normalize_listing" in globals():
            data = globals()["load_lson"](path)  # type: ignore[call-arg]
            if data is None:
                return None
            return globals()["normalize_listing"](data)  # type: ignore[call-arg]
    except Exception:
        pass

    for alt_name in (
        "adapt_lson_to_listing_impl",
        "adapt_lson",
        "adapt_listing",
        "to_listing",
    ):
        fn = globals().get(alt_name)
        if callable(fn):
            try:
                return fn(path)  # type: ignore[misc]
            except Exception:
                continue

    try:
        from pathlib import Path

        p = Path(path)
        if not p.exists():
            return None
        with p.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return None

        def _parse_amount(value: Any) -> Optional[int]:
            if value is None:
                return None
            digits = "".join(ch for ch in str(value) if ch.isdigit())
            return int(digits) if digits else None

        out: Dict[str, Any] = {}
        out["supplier_name"] = data.get("supplier_name") or None
        out["purchase_date"] = data.get("purchase_date") or None
        out["purchase_amount"] = _parse_amount(data.get("purchase_amount"))
        out["item_name"] = data.get("item_name") or None
        out["serial"] = data.get("serial") or None
        out["tax_rate"] = data.get("tax_rate") or None
        out["engine"] = data.get("engine", "llm")
        out["raw_text"] = data.get("raw_text") or None
        out["file_id"] = data.get("file_id") or None
        return out
    except Exception:
        return None
