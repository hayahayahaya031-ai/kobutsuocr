# app_core/sales_ocr.py
from datetime import datetime, date
import re
from typing import Any, Dict

from app.adapter import sales_ocr as _adapter
from app_core.pdf_utils import ensure_image_path
from datetime import datetime, date


def _normalize_date(dt: Any) -> str:
    """
    Normalize various date formats to 'YYYY-MM-DD' (no time part).

    Accepts for example:
      - '2025-11-06'
      - '2025/11/06'
      - '2025-11-06 16:25'
      - '2025年11月6日 16:25'
      - '20251106'
      - '202511061625'
      - '20251161625'  # ← 今ここ
      - datetime / date objects
    """
    if dt is None:
        return ""

    # datetime / date object
    if isinstance(dt, (datetime, date)):
        return dt.strftime("%Y-%m-%d")

    s = str(dt).strip()
    if not s:
        return ""

    # 数字だけの場合は、先頭8桁を YYYYMMDD として解釈する
    # 例: 20251161625 -> 2025-11-16
    if s.isdigit() and len(s) >= 8:
        y = int(s[0:4])
        m = int(s[4:6])
        d = int(s[6:8])
        try:
            return f"{y:04d}-{m:02d}-{d:02d}"
        except ValueError:
            # 変な数字だった場合は後続のパースにフォールバック
            pass

    # よくある書式を総当たりでパース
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

    # どうしても解釈できなければ元文字列を返す
    return s



def _clean_buyer_name(name: str) -> str:
    if not name:
        return ""
    honorifics = ["様", "さん", "殿", "御中", "様方"]
    for h in honorifics:
        if name.endswith(h):
            name = name[: -len(h)]
    return name.strip()


def ocr_to_sales_form(raw_ocr_data: Dict[str, Any]) -> Dict[str, Any]:
    form = _adapter.ocr_to_sales_form(raw_ocr_data)
    date_data = form.get("date", {}) or {}
    date_val = date_data.get("main", "")
    date_candidates = date_data.get("candidates", []) if isinstance(date_data, dict) else []
    form["date"] = {
        "main": _normalize_date(date_val),
        "candidates": [_normalize_date(c) for c in (date_candidates or [])],
    }
    buyer_data = form.get("buyer_name", {}) or {}
    buyer_main = buyer_data.get("main", "")
    buyer_candidates = buyer_data.get("candidates", []) if isinstance(buyer_data, dict) else []
    form["buyer_name"] = {
        "main": _clean_buyer_name(buyer_main),
        "candidates": [_clean_buyer_name(c) for c in (buyer_candidates or [])],
    }
    return form


def run_sales_ocr(image_path: str) -> Dict[str, Any]:
    resolved_path = ensure_image_path(image_path)
    return _adapter.run_sales_ocr(resolved_path)


__all__ = ["ocr_to_sales_form", "run_sales_ocr"]
