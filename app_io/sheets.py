from typing import List, Dict, Any
import gspread
from gspread.exceptions import GSpreadException
from google.auth.transport.requests import Request
from google.oauth2 import service_account

from app_io.env import get_gs_credentials_path
from app_io import google_oauth
from google.oauth2.credentials import Credentials

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


def _get_client() -> gspread.Client:
    creds = _get_user_credentials()
    if not creds:
        creds = _get_service_account_credentials()
    if not creds:
        raise RuntimeError("No Google credentials available. Please connect Google or configure a service account.")
    return gspread.authorize(creds)


def _get_user_credentials() -> Credentials | None:
    creds = google_oauth.load_user_credentials(SCOPES)
    if not creds:
        return None
    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            google_oauth.save_user_credentials(creds)
        except Exception:
            return None
    if creds.valid:
        return creds
    return None


def _get_service_account_credentials() -> Credentials | None:
    try:
        creds_path = get_gs_credentials_path()
    except Exception:
        return None
    try:
        return service_account.Credentials.from_service_account_file(creds_path, scopes=SCOPES)
    except Exception:
        return None

def get_sheets_client() -> gspread.Client:
    return _get_client()


def append_rows(spreadsheet_id: str, rows: List[Dict[str, Any]]) -> None:
    """
    Append the given row dicts to the first worksheet of the Google Sheet.

    Each dict in `rows` uses column header strings as keys.
    The function reads the header row (row 1) from the sheet and orders values
    to match that header before appending.
    """
    if not rows:
        return

    try:
        client = _get_client()
        sh = client.open_by_key(spreadsheet_id)
        ws = sh.sheet1

        header = ws.row_values(1)
        if not header:
            raise RuntimeError("Sheet has no header row (row 1).")

        values: List[List[Any]] = []
        for row_dict in rows:
            ordered = [row_dict.get(col_name, "") for col_name in header]
            values.append(ordered)

        ws.append_rows(values, value_input_option="USER_ENTERED")
        print(f"Appended {len(values)} rows to spreadsheet {spreadsheet_id}")

    except (GSpreadException, Exception) as exc:
        raise RuntimeError(f"Failed to append rows to Google Sheets: {exc}") from exc


def upsert_rows_at(spreadsheet_id: str, start_row: int, rows: List[Dict[str, Any]]) -> None:
    """
    Overwrite sheet rows starting at start_row (1-based data row index).
    start_row == 1 corresponds to the first data row below the header,
    i.e. worksheet row 2, because header is row 1.
    """
    if start_row <= 0:
        append_rows(spreadsheet_id, rows)
        return
    if not rows:
        return

    try:
        client = _get_client()
        sh = client.open_by_key(spreadsheet_id)
        ws = sh.sheet1

        header = ws.row_values(1)
        if not header:
            raise RuntimeError("Sheet has no header row (row 1).")

        values: List[List[Any]] = []
        sheet_row = 1 + start_row

        for idx, new_row_dict in enumerate(rows):
            target_row_index = sheet_row + idx
            existing_values = ws.row_values(target_row_index)
            existing_row_dict: Dict[str, Any] = {}
            for col_idx, col_name in enumerate(header):
                existing_row_dict[col_name] = existing_values[col_idx] if col_idx < len(existing_values) else ""

            merged = existing_row_dict.copy()
            for key, value in new_row_dict.items():
                if value is not None and value != "":
                    merged[key] = value

            ordered = [merged.get(col_name, "") for col_name in header]
            values.append(ordered)

        ws.update(f"A{sheet_row}", values, value_input_option="USER_ENTERED")
        print(f"Updated {len(values)} rows starting at {sheet_row} in spreadsheet {spreadsheet_id}")
    except (GSpreadException, Exception) as exc:
        raise RuntimeError(f"Failed to upsert rows to Google Sheets: {exc}") from exc
