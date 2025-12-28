from dataclasses import dataclass


@dataclass
class AppSettings:
    openai_api_key: str = ""
    spreadsheet_id: str = ""
    service_account_json_path: str = ""
