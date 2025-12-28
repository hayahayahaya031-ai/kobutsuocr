import sys
import os
from pprint import pprint

# 実行環境に合わせてパスを設定
# Assuming the script is run from the project root (e.g., dev/kobutu)
# and app_core is a subdirectory.
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

# 必要な関数をインポート
try:
    from app_core.sales_ocr import run_sales_ocr
except ImportError as e:
    print("FATAL ERROR: Failed to import run_sales_ocr.")
    print(f"Check if app_core/sales_ocr.py exists and is correctly structured. Error: {e}")
    sys.exit(1)

# --- Test Execution ---
print("--- Starting Sales OCR Dummy Data Test ---")

# run_sales_ocrをダミーパスで実行
# image_pathはダミー関数なので適当な文字列でOK
try:
    extracted_data = run_sales_ocr("dummy/path/to/receipt.jpg")
    print("\n✅ Test Success: Data Structure Output:")
    pprint(extracted_data)
except Exception as e:
    print(f"\n❌ Test Failed: An exception occurred during run_sales_ocr execution.")
    print(f"Error: {e}")

print("\n--- Test Finished ---")