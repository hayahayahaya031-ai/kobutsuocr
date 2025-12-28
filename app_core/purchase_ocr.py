from typing import Any, Dict, List

from core.ocr_purchase import ocr_to_purchase_form as _ocr_to_purchase_form
from core.ocr_purchase import run_purchase_ocr as _run_purchase_ocr


def run_purchase_ocr(paths: List[str]) -> Dict[str, Any]:
    return _run_purchase_ocr(paths)


def ocr_to_purchase_form(raw_results: List[Any]) -> Dict[str, Any]:
    return _ocr_to_purchase_form(raw_results)


__all__ = ["ocr_to_purchase_form", "run_purchase_ocr"]
