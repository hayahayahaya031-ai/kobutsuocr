from __future__ import annotations

import json 

from typing import Any, Dict, List, Tuple

from app.adapter.ocr_adapter import get_adapter
from app_core.pdf_utils import ensure_image_path
from core.models import PurchaseItem, PurchaseShared
from typing import Any, Dict, List, Tuple, Set



def _first_value(data: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in data:
            value = data[key]
            if value not in (None, ""):
                return value
    return None


def _coerce_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or isinstance(value, bool):
            return default
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str):
            cleaned = "".join(ch for ch in value if ch.isdigit() or ch in {".", "-", "+"})
            if not cleaned:
                return default
            return int(float(cleaned))
    except Exception:
        return default
    return default


def _extract_shared_block(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    if isinstance(raw.get("shared"), dict):
        return raw["shared"]
    if isinstance(raw.get("header"), dict):
        return raw["header"]
    return {k: v for k, v in raw.items() if not isinstance(v, list)}


def _merge_shared_blocks(blocks: List[Dict[str, Any]]) -> Dict[str, Any]:
    merged: Dict[str, Any] = {}
    for block in blocks:
        for key, value in block.items():
            if key not in merged or merged[key] in (None, ""):
                if value not in (None, ""):
                    merged[key] = value
    return merged


def _has_item_like_fields(data: Dict[str, Any]) -> bool:
    item_keys = {
        "name",
        "item",
        "item_name",
        "title",
        "description",
        "model",
        "serial",
        "price",
        "purchase_amount",
    }
    return any(key in data and data[key] not in (None, "") for key in item_keys)


def _build_item(data: Dict[str, Any]) -> PurchaseItem:
    name = _first_value(data, "name", "item", "item_name", "title", "description")
    qty = _coerce_int(_first_value(data, "qty", "quantity", "count", "units"), default=1)
    qty = qty if qty > 0 else 1
    price = _coerce_int(
        _first_value(
            data,
            "price",
            "unit_price",
            "base_price",
            "cost",
            "amount",
            "total",
            "purchase_amount",
        )
    )
    model = _first_value(data, "model", "serial", "serial_number", "sn", "sku", "code")
    features = _first_value(data, "features", "notes", "detail", "comment", "description", "extra")
    return PurchaseItem(
        name=name or "",
        qty=qty,
        price=price,
        model=model or "",
        features=features or "",
    )


def _parse_items(raw: Any) -> List[PurchaseItem]:
    payloads: List[Any] = []
    if isinstance(raw, dict):
        if isinstance(raw.get("items"), list):
            payloads = raw["items"]
        elif isinstance(raw.get("lines"), list):
            payloads = raw["lines"]
        elif isinstance(raw.get("entries"), list):
            payloads = raw["entries"]
        elif _has_item_like_fields(raw):
            payloads = [raw]
    items: List[PurchaseItem] = []
    for payload in payloads:
        if isinstance(payload, dict):
            items.append(_build_item(payload))
    return items


def _build_shared(data: Dict[str, Any], item_count: int) -> PurchaseShared:
    date = _first_value(data, "date", "purchase_date", "order_date", "issue_date")
    supplier_name = _first_value(data, "supplier_name", "vendor", "store", "merchant")
    supplier_address = _first_value(data, "supplier_address", "address", "vendor_address", "store_address")
    permit_number = _first_value(data, "permit_number", "permit_no", "license", "license_no", "permit")
    supplier_attr = _first_value(data, "supplier_attr", "supplier_type", "vendor_type", "classification")

    fee = _coerce_int(_first_value(data, "fee", "fees", "handling_fee", "fee_amount"))
    shipping = _coerce_int(_first_value(data, "shipping", "delivery_fee", "postage", "shipping_amount"))
    split_count = item_count if item_count > 0 else 1
    provided_split = _coerce_int(_first_value(data, "split_count", "item_count"), default=split_count)
    if provided_split > 0:
        split_count = provided_split

    shared = PurchaseShared(
        date=str(date) if date is not None else "",
        supplier_name=str(supplier_name) if supplier_name is not None else "",
        supplier_address=str(supplier_address) if supplier_address is not None else "",
        permit_number=str(permit_number) if permit_number is not None else "",
        supplier_attr=str(supplier_attr) if supplier_attr is not None else "",
        fee=fee,
        shipping=shipping,
        split_count=split_count,
    )

    for attr_name in ("id_type", "id_dob", "id_number", "verified_at"):
        value = _first_value(data, attr_name, attr_name.replace("id_", "id "), attr_name.replace("_", " "))
        if value not in (None, ""):
            setattr(shared, attr_name, str(value))
    return shared


from typing import Any, Dict, List, Tuple
from app.adapter.ocr_adapter import get_adapter


def run_purchase_ocr(paths: List[str]) -> Dict[str, Any]:
    """Run OCR for purchase slips and normalize into form data."""
    if not paths:
        return {"shared": {}, "items": []}

    adapter = get_adapter("llm")

    raw_results: List[Any] = []
    for path in paths:
        # 1枚ずつOCRを回す
        image_path = ensure_image_path(path)
        raw = adapter.extract(image_path)

        # デバッグ用ログ（必要なければ消してOK）
        print("DEBUG RAW OCR (type):", type(raw))
        print("DEBUG RAW OCR (raw):", repr(raw)[:500])

        raw_results.append(raw)

    # ★ここがポイント：ファイルパスではなく、OCR結果を渡す
    return ocr_to_purchase_form(raw_results)









def run_purchase_ocr(paths: List[str]) -> Dict[str, Any]:
    """
    Run OCR for purchase slips and return a dict that the Qt UI can consume.

    This is the main entry point that the UI側から呼び出すことを想定している。
    It will:
      1) Call the OCR adapter for each path.
      2) Print raw debug output to the console.
      3) Normalize the result into {"shared": {...}, "items": [...] }.
    """
    if not paths:
        return {"shared": {}, "items": []}

    # For now we always use the LLM-based OCR adapter.
    adapter = get_adapter("llm")

    raw_results: List[Any] = []

    def _extract_raw_text(value: Any) -> str:
        if isinstance(value, dict):
            for key in ("raw_text", "text", "raw", "parsed"):
                candidate = value.get(key)
                if isinstance(candidate, str) and candidate.strip():
                    return candidate
        if isinstance(value, str):
            return value
        return ""

    for path in paths:
        image_path = ensure_image_path(path)
        raw = adapter.extract(image_path)
        raw_text = _extract_raw_text(raw)

        # Debug before parsing
        print("DEBUG RAW OCR (type):", type(raw))
        if raw_text:
            snippet = raw_text[:500].replace("\n", "\\n")
            print("DEBUG RAW OCR (raw_text):", snippet)

        # If the OCR adapter returned JSON as a string, try to parse it.
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
                print("DEBUG RAW OCR (parsed type):", type(parsed))
                raw = parsed
            except json.JSONDecodeError:
                print("WARN: OCR result is a non-JSON string; wrapping as raw_text.")
                raw = {"raw_text": raw}

        if isinstance(raw, dict) and raw_text:
            raw.setdefault("raw_text", raw_text)

        raw_results.append(raw)

    data = ocr_to_purchase_form(raw_results)

    print("DEBUG OCR DATA:", data)
    return data


def ocr_to_purchase_form(raw_results: List[Any]) -> Dict[str, Any]:
    """
    Normalize various OCR outputs into a Qt-friendly form:

        {"shared": {...}, "items": [...]}

    Supported shapes:
      - list[dict]  (flat items)
      - single dict
      - dict with "shared" / "items"
      - dict with top-level fields + "parsed" JSON string
      - JSON strings for any of the above
      - list[str] of image paths (UIから直接渡されるケース)
    Any unsupported elements are ignored (only warn) instead of raising.
    """
    # UI から「画像パスのリスト」がそのまま渡ってきた場合、
    # ここで LLM OCR を実行して raw_results を置き換える。
    if raw_results and all(isinstance(p, str) for p in raw_results):
        adapter = get_adapter("llm")
        resolved: List[Any] = []

        for path in raw_results:
            image_path = ensure_image_path(path)
            raw = adapter.extract(image_path)
            print("DEBUG RAW OCR (type):", type(raw))
            print("DEBUG RAW OCR (raw):", repr(raw)[:500])
            resolved.append(raw)

        raw_results = resolved

    shared: Dict[str, str] = {
        "date": "",
        "supplier_name": "",
        "supplier_address": "",
        "permit_number": "",
        "supplier_attr": "",
        "purchase_fee": "",
        "purchase_shipping": "",
    }
    items: List[Dict[str, Any]] = []
    raw_texts: List[str] = []

    amount_candidates: set[float] = set()

    fee_total: int = 0
    shipping_total: int = 0

    def collect_number(value: Any) -> None:
        """If value looks like a numeric amount, add it to amount_candidates."""
        nonlocal amount_candidates

        # そのまま数値
        if isinstance(value, (int, float)):
            f = float(value)

        # 文字列なら数字っぽい部分だけパース（±も許可）
        elif isinstance(value, str):
            text = value.strip()

            # 通貨記号や「円」をざっくり除去
            if text.startswith("¥"):
                text = text[1:].strip()
            if text.endswith("円"):
                text = text[:-1].strip()

            # カンマを削除
            text = text.replace(",", "")

            # 先頭の + / - は許可し、それ以外の変な文字があれば捨てる
            if not text:
                return
            # 先頭以外に出てくる + / - は弾く
            head, tail = text[0], text[1:]
            valid_chars = "0123456789."
            if head not in valid_chars + "+-":
                return
            if any(c not in valid_chars for c in tail):
                return

            try:
                f = float(text)
            except Exception:
                return

        else:
            return

        # 0 だけはノイズなので捨てる。プラスもマイナスも候補に入れる
        if f != 0:
            amount_candidates.add(f)

    def merge_shared(src: Dict[str, Any]) -> None:
        """Merge shared fields if they are not already filled."""
        def pick(*keys: str) -> str:
            for k in keys:
                v = src.get(k)
                if isinstance(v, str) and v:
                    return v
            return ""

        if not shared["date"]:
            shared["date"] = pick("purchase_date", "date")

        if not shared["supplier_name"]:
            shared["supplier_name"] = pick("supplier_name")

        if not shared["supplier_address"]:
            shared["supplier_address"] = pick("supplier_address")

        if not shared["permit_number"]:
            shared["permit_number"] = pick("permit_number")

        if not shared["supplier_attr"]:
            shared["supplier_attr"] = pick("supplier_attr")

    def add_item(src: Dict[str, Any]) -> None:
        """Normalize a single item dict into the Items table schema."""
        def g(*keys: str, default: Any = "") -> Any:
            for k in keys:
                if k in src and src[k] not in (None, ""):
                    return src[k]
            return default

        price = g("unit_price", "price", "line_total", "purchase_amount", default="")
        qty_raw = g("qty", default=1)


        try:
            if price not in ("", None):
                value = float(str(price).replace(",", ""))
                if value > 0:
                    amount_candidates.add(value)
        except Exception:
            pass
        try:
            qty = int(qty_raw)
        except Exception:
            qty = 1

        item: Dict[str, Any] = {
            "name": g("name", "item_name", default=""),
            "qty": qty,
            "price": price,
            "model": g("serial", "model", "serial_number", default=""),
            "features": g("features", default=""),
        }
        items.append(item)

    def strip_code_fence(text: str) -> str:
        """Strip ```...``` code fences and optional language tag."""
        cleaned = text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            cleaned = "\n".join(lines)
        return cleaned

    def handle_any(obj: Any) -> None:
        """
        Recursively handle:
          - JSON strings
          - dict with/without shared/items/parsed
          - lists of the above
        """
        # ★ fee / shipping をここで蓄える
        nonlocal fee_total, shipping_total

        # JSON string → まずパースを試す
        if isinstance(obj, str):
            if obj.strip():
                raw_texts.append(obj)
            try:
                parsed = json.loads(strip_code_fence(obj))
            except json.JSONDecodeError:
                print("WARN: ignore OCR string item:", repr(obj)[:200])
                return
            return handle_any(parsed)

        # dict
        if isinstance(obj, dict):
            raw_text = obj.get("raw_text")
            if isinstance(raw_text, str) and raw_text.strip():
                raw_texts.append(raw_text)
            # この dict に含まれる値を金額候補としてチェック
            for v in obj.values():
                collect_number(v)

            # ★ fee / shipping っぽいキーがあればここで拾う（マイナスもそのまま採用）
            for k in ("fee", "fee_amount", "fees", "handling_fee"):
                val = obj.get(k)
                if val not in (None, ""):
                    # 既に何か入っていれば default に fee_total を渡すので、
                    # パースに失敗したときは前の値を維持
                    fee_total = _coerce_int(val, fee_total)

            for k in ("shipping", "shipping_amount", "delivery_fee", "postage"):
                val = obj.get(k)
                if val not in (None, ""):
                    shipping_total = _coerce_int(val, shipping_total)

            # 1) parsed JSON を持っている場合は、まずそっちを優先
            parsed_field = obj.get("parsed")
            if isinstance(parsed_field, str):
                try:
                    parsed_json = json.loads(strip_code_fence(parsed_field))
                    # 外側の shared 情報も拾っておく
                    merge_shared(obj)
                    print("DEBUG PARSED JSON:", json.dumps(parsed_json, ensure_ascii=False))
                    return handle_any(parsed_json)
                except json.JSONDecodeError:
                    print("WARN: failed to parse 'parsed' field as JSON")

            # 2) すでに {"shared": {...}, "items": [...]} 形式
            if "shared" in obj or "items" in obj:
                shared_part = obj.get("shared")
                if isinstance(shared_part, dict):
                    merge_shared(shared_part)
                else:
                    merge_shared(obj)

                items_part = obj.get("items") or []
                if isinstance(items_part, list):
                    for it in items_part:
                        handle_any(it)
                elif isinstance(items_part, dict):
                    handle_any(items_part)
                return

            # 3) 単純な item dict とみなす
            add_item(obj)
            return

        # list → 中身を再帰処理
        if isinstance(obj, list):
            for el in obj:
                collect_number(el)
                handle_any(el)
            return

        # その他の型は無視（警告だけ）
        print("WARN: Unexpected OCR item type:", type(obj))

    # Top-level results
    for result in raw_results:
        handle_any(result)

    sorted_amounts = sorted(amount_candidates)

    shared["purchase_fee"] = fee_total
    shared["purchase_shipping"] = shipping_total

    return {
        "shared": shared,
        "items": items,
        "amount_candidates": sorted_amounts,
        "raw_text": raw_texts[0] if raw_texts else "",
    }
