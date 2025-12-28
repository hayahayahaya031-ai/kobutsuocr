import json
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict

from core.settings import AppSettings


BASE_DIR = Path(__file__).resolve().parents[1]
SETTINGS_PATH = BASE_DIR / "config" / "app_settings.json"


def _load_raw() -> Dict[str, Any]:
    if not SETTINGS_PATH.exists():
        return {}
    try:
        text = SETTINGS_PATH.read_text(encoding="utf-8")
        return json.loads(text)
    except Exception:
        # If file is broken, ignore and return empty settings.
        return {}


def load_settings() -> AppSettings:
    raw = _load_raw()

    # Backward compatibility:
    # - Old keys: purchase_spreadsheet_id / sales_spreadsheet_id
    # - New key: spreadsheet_id
    spreadsheet_id = raw.get("spreadsheet_id", "") or ""
    if not spreadsheet_id:
        spreadsheet_id = raw.get("sales_spreadsheet_id", "") or raw.get("purchase_spreadsheet_id", "") or ""

    return AppSettings(
        openai_api_key=raw.get("openai_api_key", ""),
        spreadsheet_id=spreadsheet_id,
        service_account_json_path=raw.get("service_account_json_path", ""),
    )



def save_settings(settings: AppSettings) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    data = asdict(settings)
    text = json.dumps(data, ensure_ascii=False, indent=2)
    SETTINGS_PATH.write_text(text, encoding="utf-8")
