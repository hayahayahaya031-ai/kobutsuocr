import json
from pathlib import Path
from typing import Dict

_I18N_PATH = Path(__file__).resolve().parent.parent / "config" / "i18n.json"

try:
    _data: Dict[str, str] = json.loads(_I18N_PATH.read_text(encoding="utf-8-sig"))
except Exception:
    _data = {}


def get_text(key: str) -> str:
    """Return localized text for the given key, or the key itself if missing."""
    return _data.get(key, key)
