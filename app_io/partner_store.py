import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List

from core.partner_master import PartnerMaster

ROOT_DIR = Path(__file__).resolve().parents[1]
PARTNERS_PATH = ROOT_DIR / "config" / "partners.json"

_PARTNERS_CACHE: List[PartnerMaster] | None = None
_PLATFORMS_CACHE: List[str] | None = None


def load_partners_config() -> Dict[str, Any]:
    if not PARTNERS_PATH.exists():
        return {"partners": [], "sales_platforms": []}
    try:
        raw = json.loads(PARTNERS_PATH.read_text(encoding="utf-8-sig"))
    except Exception:
        return {"partners": [], "sales_platforms": []}
    if isinstance(raw, list):
        return {"partners": raw, "sales_platforms": []}
    if isinstance(raw, dict):
        sales_platforms = raw.get("sales_platforms", [])
        if isinstance(sales_platforms, str):
            sales_platforms = [sales_platforms]
        if not isinstance(sales_platforms, list):
            sales_platforms = []
        return {
            "partners": raw.get("partners", []),
            "sales_platforms": sales_platforms,
            **{k: v for k, v in raw.items() if k not in ("partners", "sales_platforms")},
        }
    return {"partners": [], "sales_platforms": []}


def _write_config(data: Dict[str, Any]) -> None:
    PARTNERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    PARTNERS_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8-sig",
    )


def load_partners() -> List[PartnerMaster]:
    global _PARTNERS_CACHE, _PLATFORMS_CACHE
    if _PARTNERS_CACHE is not None:
        return _PARTNERS_CACHE

    raw = load_partners_config()
    items: List[PartnerMaster] = []
    for x in raw.get("partners", []) if isinstance(raw.get("partners", []), list) else []:
        items.append(
            PartnerMaster(
                name=str(x.get("name", "")).strip(),
                partner_type=str(x.get("partner_type", "")).strip(),
                license_no=str(x.get("license_no", "")).strip(),
            )
        )

    _PARTNERS_CACHE = [p for p in items if p.name]
    _PLATFORMS_CACHE = [str(p).strip() for p in raw.get("sales_platforms", []) if str(p).strip()]
    return _PARTNERS_CACHE


def load_sales_platforms() -> List[str]:
    global _PLATFORMS_CACHE
    if _PLATFORMS_CACHE is not None:
        return _PLATFORMS_CACHE
    _ = load_partners()
    return _PLATFORMS_CACHE or []


def save_partners(partners: List[PartnerMaster]) -> None:
    global _PARTNERS_CACHE, _PLATFORMS_CACHE
    raw = load_partners_config()
    raw["partners"] = [asdict(p) for p in partners if p.name.strip()]
    raw["sales_platforms"] = raw.get("sales_platforms", _PLATFORMS_CACHE or [])
    _write_config(raw)
    _PARTNERS_CACHE = None


def save_sales_platforms(platforms: List[str]) -> None:
    global _PARTNERS_CACHE, _PLATFORMS_CACHE
    raw = load_partners_config()
    seen: set[str] = set()
    ordered: List[str] = []
    for p in platforms:
        val = str(p).strip()
        if not val or val in seen:
            continue
        seen.add(val)
        ordered.append(val)
    raw["sales_platforms"] = ordered
    _write_config(raw)
    _PLATFORMS_CACHE = None


def save_partners_config(partners: List[PartnerMaster], platforms: List[str]) -> None:
    global _PARTNERS_CACHE, _PLATFORMS_CACHE
    raw = load_partners_config()
    raw["partners"] = [asdict(p) for p in partners if p.name.strip()]
    seen: set[str] = set()
    ordered: List[str] = []
    for p in platforms:
        val = str(p).strip()
        if not val or val in seen:
            continue
        seen.add(val)
        ordered.append(val)
    raw["sales_platforms"] = ordered
    _write_config(raw)
    _PARTNERS_CACHE = None
    _PLATFORMS_CACHE = None


def invalidate_cache() -> None:
    global _PARTNERS_CACHE, _PLATFORMS_CACHE
    _PARTNERS_CACHE = None
    _PLATFORMS_CACHE = None
