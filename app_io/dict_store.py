import json
from pathlib import Path
from typing import Any, Dict

ROOT_DIR = Path(__file__).resolve().parents[1]
DICT_SALES_PATH = ROOT_DIR / "config" / "dict_sales.json"
DICT_PURCHASE_PATH = ROOT_DIR / "config" / "dict_purchase.json"

_CACHE: Dict[str, Dict[str, Any]] = {}


def _default_purchase() -> Dict[str, Any]:
    return {
        "supplier_name_choices": [],
        "supplier_address_choices": [],
        "item_name_words": [],
        "item_name_choices": [],
        "normalize": {
            "supplier_name": {},
            "supplier_address": {},
            "item_name": {},
        },
    }

def _default_sales() -> Dict[str, Any]:
    return {
        "platform_choices": [],
        "normalize": {"platform": {}},
    }


def load_sales_dict() -> Dict[str, Any]:
    if "sales" in _CACHE:
        return _CACHE["sales"]

    sales_data = _default_sales()
    _CACHE["sales"] = sales_data

    if DICT_SALES_PATH.exists():
        try:
            data = json.loads(DICT_SALES_PATH.read_text(encoding="utf-8-sig"))
            _CACHE["sales"].update(data)
        except Exception:
            pass
    return _CACHE["sales"]


def save_sales_dict(data: Dict[str, Any]) -> None:
    DICT_SALES_PATH.parent.mkdir(parents=True, exist_ok=True)
    DICT_SALES_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _CACHE["sales"] = data


def load_purchase_dict() -> Dict[str, Any]:
    if "purchase" in _CACHE:
        return _CACHE["purchase"]

    purchase_data = _default_purchase()
    _CACHE["purchase"] = purchase_data

    if DICT_PURCHASE_PATH.exists():
        try:
            data = json.loads(DICT_PURCHASE_PATH.read_text(encoding="utf-8-sig"))
            _CACHE["purchase"].update(data)
        except Exception:
            pass
    words = _CACHE["purchase"].get("item_name_words") or []
    if not words:
        legacy = _CACHE["purchase"].get("item_name_choices") or []
        if legacy:
            _CACHE["purchase"]["item_name_words"] = legacy
    return _CACHE["purchase"]


def save_purchase_dict(data: Dict[str, Any]) -> None:
    DICT_PURCHASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    DICT_PURCHASE_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    _CACHE["purchase"] = data


def invalidate_cache() -> None:
    _CACHE.clear()
