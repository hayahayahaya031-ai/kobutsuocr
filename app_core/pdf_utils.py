import tempfile
from typing import Any


def _is_pdf(file_path: Any) -> bool:
    return isinstance(file_path, str) and file_path.lower().endswith(".pdf")


def convert_pdf_to_png(file_path: str) -> str:
    print("[DEBUG] PDF detected, converting to PNG:", file_path)
    try:
        from pdf2image import convert_from_path
    except Exception as exc:  # pragma: no cover - dependency may be missing in some envs
        raise RuntimeError("Failed to convert PDF to PNG") from exc

    try:
        pages = convert_from_path(file_path, dpi=300)
        if not pages:
            raise RuntimeError("Failed to convert PDF to PNG")

        tmp_png = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        pages[0].save(tmp_png.name, "PNG")
        image_path = tmp_png.name
        print("[DEBUG] Converted PDF → PNG:", image_path)
        return image_path
    except Exception as exc:
        raise RuntimeError("Failed to convert PDF to PNG") from exc


def ensure_image_path(file_path: str) -> str:
    if _is_pdf(file_path):
        return convert_pdf_to_png(file_path)
    return file_path
