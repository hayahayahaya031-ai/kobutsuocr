from typing import List, Dict, Any
from datetime import date, datetime
from .models import PurchaseShared, PurchaseItem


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
    if diff > 0:
        for i in range(min(diff, len(raw))):
            raw[i] += 1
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


def build_purchase_rows(
    shared: PurchaseShared,
    items: List[PurchaseItem],
    bulk_mode: bool = False,
) -> List[Dict[str, Any]]:
    """
    Given shared purchase info and a list of items,
    return a list of dicts representing rows to append to a Google Sheet.

    Each row dict uses Japanese column headers matching the sheet.
    Fee and shipping are apportioned equally across non-empty items (remainders distributed from the first item).
    """
    rows: List[Dict[str, Any]] = []

    # Filter out completely empty items
    active_items = [
        item
        for item in items
        if any([item.name, item.qty, item.price, item.model, item.features])
    ]
    if not active_items:
        return rows

    # Debug: what totals and items are we seeing?
    print("[DEBUG] purchase shared.fee =", shared.fee)
    print("[DEBUG] purchase shared.shipping =", shared.shipping)

    # Equal allocation across active items (ignore price)
    prices = [1 for _ in active_items]

    # Safe int conversion (handles "", None etc.)
    def _safe_int(value: Any) -> int:
        try:
            return int(value)
        except Exception:
            return 0

    fee_total = _safe_int(getattr(shared, "fee", 0))
    shipping_total = _safe_int(getattr(shared, "shipping", 0))

    fee_per_item = _allocate_amount_per_item(fee_total, prices)
    shipping_per_item = _allocate_amount_per_item(shipping_total, prices)

    print("[DEBUG] fee_per_item =", fee_per_item)
    print("[DEBUG] shipping_per_item =", shipping_per_item)

    for idx, item in enumerate(active_items):
        row_fee = fee_per_item[idx] if idx < len(fee_per_item) else 0
        row_shipping = shipping_per_item[idx] if idx < len(shipping_per_item) else 0

        item_price = _safe_int(item.price)
        item_qty = _safe_int(getattr(item, "qty", 0))
        if bulk_mode:
            # In bulk mode, unit price already includes fee/shipping.
            purchase_cost = item_price * item_qty
        else:
            purchase_cost = item_price + row_fee + row_shipping

        row: Dict[str, Any] = {
            "状態": "在庫",
            "在庫ID": "",
            "品名": item.name,
            "数量": item.qty,
            "シリアル番号": item.model,
            "特徴": item.features,
            "仕入日": fmt_date_slash(shared.date),
            "仕入金額": purchase_cost,
            "仕入先名": shared.supplier_name,
            "仕入先住所": shared.supplier_address,
            "古物商許諾番号": shared.permit_number,
            "仕入先属性": shared.supplier_attr,
            "販売日": "",
            "販売金額": "",

            # ★ 仕入れ時は O・P 列（手数料・送料）を絶対に埋めない
            "手数料": "",
            "送料": "",

            "取引ID（プラットフォーム）": "",
            "購入者名称": "",
            "購入者住所": "",
            "粗利益": "",
            "販売プラットフォーム": "",
            "備考": "",
            "本人確認書類の種類": "",
            "仕入先生年月日": "",
            "本人確認書類番号": "",
            "確認日": "",
        }
        rows.append(row)

    return rows


