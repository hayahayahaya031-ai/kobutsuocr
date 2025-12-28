from dataclasses import dataclass


@dataclass
class PartnerMaster:
    name: str = ""
    partner_type: str = ""  # "法人" or "個人"
    license_no: str = ""    # 古物商許諾番号（必要なら空OK）
