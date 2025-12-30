from typing import List, Dict, Any
from datetime import date, datetime
from .models import SalesShared, SalesItem


def _allocate_amount_per_item(total: int, prices: list[int]) -> list[int]:
    """Allocate total amount across items proportionally to prices."""
    if total <= 0 or not prices:
        return [0 for _ in prices]

    total_price = sum(max(p, 0) for p in prices)
    if total_price <= 0:
        result = [0 for _ in prices]
        result[0] = total
        return result

    raw = []
    running_sum = 0
    for p in prices:
        share = int(total * max(p, 0) / total_price)
        raw.append(share)
        running_sum += share

    diff = total - running_sum
    if raw:
        raw[-1] += diff
    return raw


def _empty_if_zero(value: int) -> Any:
    """Return '' if value is 0, otherwise the original int."""
    return "" if value == 0 else value


def fmt_date_slash(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y/%m/%d")
    text = str(value).strip() if value is not None else ""
    if not text:
        return ""
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        return text.replace("-", "/")
    return text


def build_sales_rows(shared: SalesShared, items: List[SalesItem]) -> List[Dict[str, Any]]:
    """
    Given shared sales info and a list of items,
    return a list of dicts representing rows to append to a Google Sheet.

    Output rows use Japanese column headers to match the sheet.
    """
    rows = []
    prices = [int(getattr(item, "price", 0)) for item in items]
    fee_per_item = _allocate_amount_per_item(getattr(shared, "fee", 0), prices)
    shipping_per_item = _allocate_amount_per_item(getattr(shared, "shipping", 0), prices)

    for idx, item in enumerate(items):
        row_fee = fee_per_item[idx] if idx < len(fee_per_item) else 0
        row_shipping = shipping_per_item[idx] if idx < len(shipping_per_item) else 0
        row = {
            "状態": "販売済み",
            "在庫ID": "",
            "品名": item.name,
            "数量": item.qty,
            "シリアル番号": item.model,
            "特徴": item.features,
            "仕入日": "",
            "仕入金額": "",
            "仕入先名": "",
            "仕入先住所": "",
            "古物商許諾番号": "",
            "仕入先属性": "",
            "販売日": fmt_date_slash(shared.date),
            "販売金額": item.price,
            "手数料": _empty_if_zero(row_fee),
            "送料": _empty_if_zero(row_shipping),
            "取引ID（プラットフォーム）": shared.txn_id,
            "購入者名称": shared.buyer_name,
            "購入者住所": shared.buyer_address,
            "粗利益": "",
            "販売プラットフォーム": shared.platform,
            "備考": "",
            "本人確認書類の種類": "",
            "仕入先生年月日": "",
            "本人確認書類番号": "",
            "確認日": ""
        }
        rows.append(row)
    return rows
