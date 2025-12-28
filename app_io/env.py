import os
from pathlib import Path
from typing import Dict, Optional
from app_io.settings_store import load_settings

ROOT_DIR = Path(__file__).resolve().parents[1]
DOTENV_PATH = ROOT_DIR / ".env"

_ENV_CACHE: Dict[str, str] = {}

def load_dotenv() -> None:
    """
    Load simple KEY=VALUE pairs from the .env file into _ENV_CACHE.
    Lines starting with '#' or blank lines are ignored.
    Values are stripped of surrounding whitespace.
    """
    global _ENV_CACHE
    if _ENV_CACHE:
        return
    if not DOTENV_PATH.exists():
        return
    data: Dict[str, str] = {}
    with DOTENV_PATH.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            data[key.strip()] = value.strip()
    _ENV_CACHE = data

def get_config(key: str, default: Optional[str] = None) -> Optional[str]:
    """
    Get a configuration value from environment variables or .env.
    Environment variables take precedence over .env.
    """
    val = os.getenv(key)
    if val is not None:
        return val
    load_dotenv()
    if key in _ENV_CACHE:
        return _ENV_CACHE[key]
    return default

def load_env_file(filepath: str = ".env") -> None:
    """
    Simple .env file loader.
    Reads KEY=VALUE lines and sets them in os.environ.
    Ignores comments (#) and empty lines.
    """
    target_path = Path(filepath)
    if not target_path.is_absolute():
        target_path = ROOT_DIR / target_path

    if target_path == DOTENV_PATH:
        load_dotenv()
        for key, value in _ENV_CACHE.items():
            os.environ.setdefault(key, value)
        return

    if not target_path.exists():
        return

    with target_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                os.environ[key.strip()] = value.strip()

def get_openai_api_key() -> str:
    # Priority: UI settings(JSON) > env/.env
    s = load_settings()
    if getattr(s, "openai_api_key", ""):
        return s.openai_api_key
    return get_config("OPENAI_API_KEY", "") or ""


def get_spreadsheet_id() -> str:
    # Priority: UI settings(JSON) > env/.env
    s = load_settings()
    if getattr(s, "spreadsheet_id", ""):
        return s.spreadsheet_id
    return get_config("SPREADSHEET_ID", "") or ""



def get_gs_credentials_path() -> str:
    """
    Return the file path to the Google Sheets service account JSON.
    Priority: UI settings(JSON) > env/.env
    Raises RuntimeError if not set.
    """
    s = load_settings()
    path = getattr(s, "service_account_json_path", "") or ""

    if not path:
        path = get_config("GS_CREDENTIALS_PATH") or ""

    if not path:
        raise RuntimeError(
            "GS_CREDENTIALS_PATH is not set. Please configure it in Settings UI or .env."
        )
    return path

