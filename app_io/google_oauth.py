import json
import os
from pathlib import Path
from typing import Optional, Sequence

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow


def get_appdata_dir() -> Path:
    base = os.getenv("APPDATA")
    if base:
        return Path(base) / "KobutsuLedger"
    return Path.home() / ".kobutsu_ledger"


def token_path() -> Path:
    return get_appdata_dir() / "token.json"


def load_user_credentials(scopes: Sequence[str]) -> Optional[Credentials]:
    t_path = token_path()
    if not t_path.exists():
        return None
    try:
        creds = Credentials.from_authorized_user_file(str(t_path), scopes)
        return creds
    except Exception:
        return None


def save_user_credentials(creds: Credentials) -> None:
    get_appdata_dir().mkdir(parents=True, exist_ok=True)
    data = json.loads(creds.to_json())
    token_path().write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def run_oauth_flow(client_secrets_path: str, scopes: Sequence[str]) -> Credentials:
    flow = InstalledAppFlow.from_client_secrets_file(client_secrets_path, scopes=scopes)
    creds = flow.run_local_server(port=0)
    save_user_credentials(creds)
    return creds


def revoke_and_delete_token() -> None:
    t_path = token_path()
    if t_path.exists():
        try:
            # Best-effort revoke
            creds = Credentials.from_authorized_user_file(str(t_path))
            if creds and creds.refresh_token:
                creds.revoke(Request())
        except Exception:
            pass
        try:
            t_path.unlink(missing_ok=True)
        except Exception:
            pass
