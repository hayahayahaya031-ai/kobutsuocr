"""Tesseract OCR adapter (minimal PoC).
Returns a common JSON dict; saving is handled by pipeline.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Dict, List
import os

from PIL import Image
import pytesseract


class TesseractAdapter:
    def __init__(self, *, lang: str | None = None, config: str | None = None):
        self.lang = lang or os.getenv("TESS_LANG", "jpn+eng")
        self.config = config or os.getenv("TESS_CONFIG", "--oem 1 --psm 6")

    def _page_blocks(self, img: Image.Image) -> List[Dict[str, Any]]:
        data = pytesseract.image_to_data(
            img,
            output_type=pytesseract.Output.DICT,
            lang=self.lang,
            config=self.config,
        )
        blocks: List[Dict[str, Any]] = []
        for i in range(len(data["text"])):
            txt = (data["text"][i] or "").strip()
            if not txt:
                continue
            try:
                conf = float(data.get("conf", [None])[i])
                if conf < 0:
                    conf = None
            except Exception:
                conf = None
            blocks.append({
                "bbox": [int(data["left"][i]), int(data["top"][i]), int(data["width"][i]), int(data["height"][i])],
                "text": txt,
                "confidence": conf,
            })
        return blocks

    def extract(self, file_path: str) -> Dict[str, Any]:
        """Run OCR against a single-page image and return common JSON."""
        img = Image.open(file_path)
        page_text = pytesseract.image_to_string(img, lang=self.lang, config=self.config)
        blocks = self._page_blocks(img)
        file_id = f"{uuid.uuid4()}"
        now = dt.datetime.utcnow().replace(microsecond=0).isoformat() + "Z"
        return {
            "file_id": file_id,
            "source_file": file_path,
            "engine": "tesseract",
            "created_at": now,
            "pages": [{"page_number": 1, "text": page_text, "blocks": blocks}],
            "raw_text": page_text,
        }
