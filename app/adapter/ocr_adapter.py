from __future__ import annotations

import os
from typing import Dict, Protocol, Type


class OCRAdapter(Protocol):
    """Protocol for OCR adapters."""

    def extract(self, file_path: str) -> Dict[str, object]:
        """Run OCR against the provided file and return the normalized payload."""
        raise NotImplementedError


def get_adapter(name: str) -> OCRAdapter:
    """Return an OCR adapter instance for the requested engine name."""
    normalized = (name or "").strip().lower()
    if normalized == "tesseract":
        from .tesseract_adapter import TesseractAdapter

        lang = os.getenv("TESS_LANG", "jpn+eng")
        config = os.getenv("TESS_CONFIG", "--oem 1 --psm 6")
        try:
            return TesseractAdapter(lang=lang, config=config)
        except TypeError:
            adapter = TesseractAdapter()
            if hasattr(adapter, "lang"):
                adapter.lang = lang
            if hasattr(adapter, "config"):
                adapter.config = config
            return adapter
    if normalized == "llm":
        from .llm_adapter import LlmAdapter

        return LlmAdapter()
    raise ValueError(f"OCR adapter '{name}' is not supported")

def get_adapter_from_env():
    """Return adapter instance based on OCR_ENGINE env var (default: tesseract)."""
    import os
    return get_adapter(os.getenv("OCR_ENGINE", "tesseract"))
