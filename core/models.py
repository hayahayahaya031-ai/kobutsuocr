from dataclasses import dataclass

@dataclass
class PurchaseItem:
    name: str
    qty: int
    price: int
    model: str
    features: str

@dataclass
class PurchaseShared:
    date: str
    supplier_name: str
    supplier_address: str
    permit_number: str
    supplier_attr: str  # e.g. "business" or "individual"
    fee: int
    shipping: int
    split_count: int

@dataclass
class SalesItem:
    name: str
    qty: int
    price: int
    model: str
    features: str

@dataclass
class SalesShared:
    date: str
    buyer_name: str
    buyer_address: str
    platform: str  # which marketplace
    price: int = 0
    fee: int = 0
    shipping: int = 0
    txn_id: str = ""
    row_no: int = 0
