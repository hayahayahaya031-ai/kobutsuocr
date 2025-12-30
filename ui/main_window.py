from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QTabWidget,
    QLineEdit, QSpinBox, QTableWidget, QTableWidgetItem,
    QPushButton, QFormLayout, QGroupBox, QHeaderView, QMessageBox, QFileDialog,
    QComboBox, QLabel, QLayout, QPlainTextEdit, QSizePolicy, QApplication, QAbstractItemView,
    QCheckBox, QCompleter
)

from PySide6.QtCore import Signal, Qt, QSignalBlocker
from typing import List, Tuple, Dict, Any
import json
from pathlib import Path
import sys
import platform
import traceback
from core.models import PurchaseShared, PurchaseItem, SalesShared, SalesItem
from core.settings import AppSettings
from core.partner_master import PartnerMaster
from core.purchase import build_purchase_rows
from core.sales import build_sales_rows
import app_io.env as env
import app_io.sheets as sheets
from core.ocr_purchase import run_purchase_ocr
from app.adapter.sales_ocr import run_sales_ocr
from app_io.i18n import get_text
from app_io.settings_store import load_settings, save_settings
from app_io.dict_store import (
    load_purchase_dict,
    save_purchase_dict,
)
from app_io.partner_store import (
    load_partners,
    save_partners,
    load_sales_platforms,
    save_sales_platforms,
    save_partners_config,
    invalidate_cache,
)
import app_io.sheets as sheets
import re
from datetime import datetime
import gspread
from gspread.exceptions import GSpreadException

def normalize_date(date_str: str) -> str:
    if not date_str:
        return ""

    # 1) 2025-11-06T16:25:00 → 2025-11-06
    try:
        if "T" in date_str:
            return date_str.split("T")[0]
    except:
        pass

    # 2) 2025年11月6日 16:25 → 2025-11-06
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", date_str)
    if m:
        y, mo, d = m.groups()
        return f"{y}-{int(mo):02d}-{int(d):02d}"

    # 3) 20251106 → 2025-11-06
    if re.fullmatch(r"\d{8}", date_str):
        return f"{date_str[0:4]}-{date_str[4:6]}-{date_str[6:8]}"

    # 4) fallback
    return date_str

def normalize_text(value: str, mapping: Dict[str, str]) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    lower_map = {str(k).strip().lower(): v for k, v in (mapping or {}).items()}
    key = text.lower()
    if key in lower_map:
        return str(lower_map[key]).strip()
    return text

def normalize_date_str(value: str) -> str:
    text = str(value).strip() if value is not None else ""
    if not text:
        return ""
    m = re.match(r"^(\d{4})[/-](\d{1,2})[/-](\d{1,2})$", text)
    if m:
        y, mo, d = m.groups()
        return f"{int(y)}/{int(mo)}/{int(d)}"
    m = re.match(r"^(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日$", text)
    if m:
        y, mo, d = m.groups()
        return f"{int(y)}/{int(mo)}/{int(d)}"
    return text

def extract_date_candidates(raw_text: str, default_year: int | None = None) -> list[str]:
    if not raw_text:
        return []

    full_year_patterns = [
        r"\b(\d{4})[/-](\d{1,2})[/-](\d{1,2})\b",
        r"\b(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\b",
        r"\b(\d{4})[/-](\d{1,2})[/-](\d{1,2})\s+\d{1,2}:\d{2}\b",
    ]
    no_year_patterns = [
        r"\b(\d{1,2})[/-](\d{1,2})\b",
        r"\b(\d{1,2})\s*月\s*(\d{1,2})\s*日\b",
    ]

    year_known: list[tuple[int, int, int]] = []
    inferred: list[tuple[int, int, int]] = []

    for pat in full_year_patterns:
        for match in re.finditer(pat, raw_text):
            y, mo, d = match.groups()
            try:
                year_known.append((int(y), int(mo), int(d)))
            except Exception:
                continue

    def _most_common_year(values: list[tuple[int, int, int]]) -> int | None:
        if not values:
            return None
        counts: dict[int, int] = {}
        for y, _, _ in values:
            counts[y] = counts.get(y, 0) + 1
        return max(counts.items(), key=lambda kv: kv[1])[0]

    inferred_year = _most_common_year(year_known)
    if inferred_year is None:
        inferred_year = default_year or datetime.now().year

    for pat in no_year_patterns:
        for match in re.finditer(pat, raw_text):
            mo, d = match.groups()
            try:
                month = int(mo)
                day = int(d)
            except Exception:
                continue
            inferred.append((inferred_year, month, day))

    def normalize_tuples(items: list[tuple[int, int, int]]) -> list[str]:
        normalized = []
        for y, mo, d in items:
            if 1 <= mo <= 12 and 1 <= d <= 31:
                normalized.append(f"{y}/{mo}/{d}")
        return normalized

    year_known_norm = normalize_tuples(year_known)
    inferred_norm = normalize_tuples(inferred)

    year_known_sorted = _sort_dates_desc(_dedupe_preserve(year_known_norm))
    inferred_sorted = _sort_dates_desc(_dedupe_preserve(inferred_norm))
    return _dedupe_preserve(year_known_sorted + inferred_sorted)

def _dedupe_preserve(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        val = str(item).strip()
        if val and val not in seen:
            seen.add(val)
            result.append(val)
    return result

def _sort_dates_desc(candidates: list[str]) -> list[str]:
    def key(val: str) -> tuple[int, int, int]:
        m = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})$", val)
        if not m:
            return (0, 0, 0)
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return sorted(candidates, key=key, reverse=True)

def apply_substitution(text: str, mapping: Dict[str, str]) -> str:
    if text is None:
        return ""
    result = str(text)
    if not result:
        return result
    keys = sorted((mapping or {}).keys(), key=lambda k: len(str(k)), reverse=True)
    for src in keys:
        if src is None:
            continue
        dst = mapping.get(src)
        result = result.replace(str(src), "" if dst is None else str(dst))
    return result

class DictionaryTab(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._purchase = load_purchase_dict()

        layout = QVBoxLayout(self)
        self.tab_widget = QTabWidget()

        self._build_purchase_tab()

        layout.addWidget(self.tab_widget)

        save_button = QPushButton(get_text("dict_save_btn"))
        save_button.clicked.connect(self._on_save_clicked)
        layout.addWidget(save_button)

    def _build_purchase_tab(self) -> None:
        tab = QWidget()
        tab_layout = QVBoxLayout(tab)

        choices_group = QGroupBox(get_text("dict_group_choices_title"))
        choices_layout = QFormLayout(choices_group)
        self.p_supplier_name_edit = QPlainTextEdit()
        self.p_supplier_name_edit.setPlainText(
            "\n".join(self._purchase.get("supplier_name_choices", []))
        )
        self.p_supplier_address_edit = QPlainTextEdit()
        self.p_supplier_address_edit.setPlainText(
            "\n".join(self._purchase.get("supplier_address_choices", []))
        )
        self.p_item_name_edit = QPlainTextEdit()
        item_words = self._purchase.get("item_name_words") or self._purchase.get("item_name_choices", [])
        self.p_item_name_edit.setPlainText("\n".join(item_words))
        choices_layout.addRow(
            get_text("dict_supplier_name_choices_label"),
            self.p_supplier_name_edit,
        )
        choices_layout.addRow(
            get_text("dict_supplier_address_choices_label"),
            self.p_supplier_address_edit,
        )
        choices_layout.addRow(
            get_text("dict_item_name_choices_label"),
            self.p_item_name_edit,
        )
        tab_layout.addWidget(choices_group)

        normalize_group = QGroupBox(get_text("dict_group_normalize_title"))
        normalize_layout = QVBoxLayout(normalize_group)

        self.p_supplier_name_table = self._create_table_widget()
        self._populate_table(
            self.p_supplier_name_table,
            (self._purchase.get("normalize") or {}).get("supplier_name", {}),
        )
        normalize_layout.addLayout(
            self._make_table_block(
                get_text("dict_supplier_name_normalize_title"),
                self.p_supplier_name_table,
            )
        )

        self.p_supplier_address_table = self._create_table_widget()
        self._populate_table(
            self.p_supplier_address_table,
            (self._purchase.get("normalize") or {}).get("supplier_address", {}),
        )
        normalize_layout.addLayout(
            self._make_table_block(
                get_text("dict_supplier_address_normalize_title"),
                self.p_supplier_address_table,
            )
        )

        self.p_item_name_table = self._create_table_widget()
        self._populate_table(
            self.p_item_name_table,
            (self._purchase.get("normalize") or {}).get("item_name", {}),
        )
        normalize_layout.addLayout(
            self._make_table_block(
                get_text("dict_item_name_normalize_title"),
                self.p_item_name_table,
            )
        )

        tab_layout.addWidget(normalize_group)
        self.tab_widget.addTab(tab, get_text("purchase_dict_tab_title"))

    def _create_table_widget(self) -> QTableWidget:
        table = QTableWidget()
        table.setColumnCount(2)
        table.setHorizontalHeaderLabels(
            [
                get_text("dict_col_from"),
                get_text("dict_col_to"),
            ]
        )
        table.horizontalHeader().setStretchLastSection(True)
        return table

    def _populate_table(self, table: QTableWidget, mapping: Dict[str, Any]) -> None:
        for frm, to in (mapping or {}).items():
            row = table.rowCount()
            table.insertRow(row)
            table.setItem(row, 0, QTableWidgetItem(str(frm)))
            table.setItem(row, 1, QTableWidgetItem(str(to)))

    def _make_table_block(
        self, title: str, table: QTableWidget
    ) -> QVBoxLayout:
        block = QVBoxLayout()
        block.addWidget(QLabel(title))
        block.addWidget(table)
        btns = QHBoxLayout()
        add_btn = QPushButton(get_text("dict_add_row_btn"))
        remove_btn = QPushButton(get_text("dict_remove_selected_btn"))
        add_btn.clicked.connect(lambda _=False, t=table: self._add_row(t))
        remove_btn.clicked.connect(
            lambda _=False, t=table: self._remove_selected(t)
        )
        btns.addWidget(add_btn)
        btns.addWidget(remove_btn)
        btns.addStretch()
        block.addLayout(btns)
        return block

    def _add_row(self, table: QTableWidget) -> None:
        table.insertRow(table.rowCount())

    def _remove_selected(self, table: QTableWidget) -> None:
        rows = {idx.row() for idx in table.selectionModel().selectedRows()}
        for row in sorted(rows, reverse=True):
            table.removeRow(row)

    def _collect_table(self, table: QTableWidget) -> Dict[str, str]:
        result: Dict[str, str] = {}
        for row in range(table.rowCount()):
            from_item = table.item(row, 0)
            to_item = table.item(row, 1)
            from_val = from_item.text().strip() if from_item else ""
            to_val = to_item.text().strip() if to_item else ""
            if from_val and to_val:
                result[from_val] = to_val
        return result

    def _on_save_clicked(self) -> None:
        item_words = [
            line.strip()
            for line in self.p_item_name_edit.toPlainText().splitlines()
            if line.strip()
        ]
        purchase_data = {
            "supplier_name_choices": [
                line.strip()
                for line in self.p_supplier_name_edit.toPlainText().splitlines()
                if line.strip()
            ],
            "supplier_address_choices": [
                line.strip()
                for line in self.p_supplier_address_edit.toPlainText().splitlines()
                if line.strip()
            ],
            "item_name_words": item_words,
            "item_name_choices": item_words,
            "normalize": {
                "supplier_name": self._collect_table(self.p_supplier_name_table),
                "supplier_address": self._collect_table(
                    self.p_supplier_address_table
                ),
                "item_name": self._collect_table(self.p_item_name_table),
            },
        }
        self._purchase = purchase_data
        save_purchase_dict(purchase_data)
        QMessageBox.information(self, "Saved", get_text("dict_saved_msg"))


class PartnersTab(QWidget):
    partners_updated = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._data = load_partners()
        self._platforms = load_sales_platforms()
        self._type_choices = ["", "法人", "個人"]

        layout = QVBoxLayout(self)

        self.table = QTableWidget()
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(
            [
                get_text("partners_col_name"),
                get_text("partners_col_type"),
                get_text("partners_col_license_no"),
            ]
        )
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)

        btn_row = QHBoxLayout()
        add_btn = QPushButton(get_text("partners_add_row_btn"))
        remove_btn = QPushButton(get_text("partners_remove_selected_btn"))
        add_btn.clicked.connect(self._add_row)
        remove_btn.clicked.connect(self._remove_selected)
        btn_row.addWidget(add_btn)
        btn_row.addWidget(remove_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        save_btn = QPushButton(get_text("partners_save_btn"))
        save_btn.clicked.connect(self._on_save_clicked)
        layout.addWidget(save_btn)

        platform_group = QGroupBox(get_text("partners_sales_platforms_group_title"))
        platform_layout = QVBoxLayout(platform_group)
        self.platform_table = QTableWidget()
        self.platform_table.setColumnCount(1)
        self.platform_table.setHorizontalHeaderLabels(
            [get_text("partners_sales_platforms_col_platform")]
        )
        self.platform_table.horizontalHeader().setStretchLastSection(True)
        platform_layout.addWidget(self.platform_table)

        plat_btn_row = QHBoxLayout()
        plat_add = QPushButton(get_text("partners_add_row_btn"))
        plat_remove = QPushButton(get_text("partners_remove_selected_btn"))
        plat_save = QPushButton(get_text("partners_sales_platforms_save_btn"))
        plat_add.clicked.connect(self._add_platform_row)
        plat_remove.clicked.connect(self._remove_selected_platform)
        plat_save.clicked.connect(self._on_save_platforms_clicked)
        plat_btn_row.addWidget(plat_add)
        plat_btn_row.addWidget(plat_remove)
        plat_btn_row.addWidget(plat_save)
        plat_btn_row.addStretch()
        platform_layout.addLayout(plat_btn_row)
        layout.addWidget(platform_group)

        self._populate_table()
        self._populate_platform_table()

    def _populate_table(self) -> None:
        for partner in self._data:
            self._add_row(partner)

    def _add_row(self, partner: PartnerMaster | None = None) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)

        name_item = QTableWidgetItem(partner.name if partner else "")
        self.table.setItem(row, 0, name_item)

        combo = QComboBox()
        combo.addItems(self._type_choices)
        current_type = partner.partner_type if partner else ""
        display_type = self._to_display_type(current_type)
        if display_type in self._type_choices:
            combo.setCurrentText(display_type)
        else:
            combo.setCurrentIndex(0)
        self.table.setCellWidget(row, 1, combo)

        license_item = QTableWidgetItem(partner.license_no if partner else "")
        self.table.setItem(row, 2, license_item)

    def _remove_selected(self) -> None:
        rows = {idx.row() for idx in self.table.selectionModel().selectedRows()}
        for row in sorted(rows, reverse=True):
            self.table.removeRow(row)

    def _collect_partners(self) -> List[PartnerMaster]:
        partners: List[PartnerMaster] = []
        for row in range(self.table.rowCount()):
            name_item = self.table.item(row, 0)
            license_item = self.table.item(row, 2)
            combo_widget = self.table.cellWidget(row, 1)

            name_val = name_item.text().strip() if name_item else ""
            if not name_val:
                continue

            type_val = ""
            if isinstance(combo_widget, QComboBox):
                candidate = combo_widget.currentText().strip()
                type_val = self._to_internal_type(candidate)

            license_val = license_item.text().strip() if license_item else ""

            partners.append(
                PartnerMaster(
                    name=name_val,
                    partner_type=type_val,
                    license_no=license_val,
                )
            )
        return partners

    def _on_save_clicked(self) -> None:
        platforms = self._collect_platforms_from_table()
        partners = self._collect_partners()
        save_partners_config(partners, platforms)
        invalidate_cache()
        self.partners_updated.emit()
        window = self.window()
        if hasattr(window, "sales_tab"):
            refresh = getattr(window.sales_tab, "_refresh_sales_platform_candidates", None)
            if callable(refresh):
                refresh()
        QMessageBox.information(self, "Saved", get_text("partners_saved_msg"))

    def _to_display_type(self, value: str) -> str:
        if value == "法人":
            return get_text("partners_type_corporate")
        if value == "個人":
            return get_text("partners_type_individual")
        return value

    def _to_internal_type(self, display: str) -> str:
        if display in ("法人", "個人"):
            return display
        if display == get_text("partners_type_corporate"):
            return "法人"
        if display == get_text("partners_type_individual"):
            return "個人"
        return ""

    def _populate_platform_table(self) -> None:
        self.platform_table.setRowCount(0)
        if not self._platforms:
            self._add_platform_row("")
            return
        for name in self._platforms:
            self._add_platform_row(name)

    def _add_platform_row(self, name: str | None = None) -> None:
        row = self.platform_table.rowCount()
        self.platform_table.insertRow(row)
        self.platform_table.setItem(row, 0, QTableWidgetItem(name or ""))

    def _remove_selected_platform(self) -> None:
        rows = {idx.row() for idx in self.platform_table.selectionModel().selectedRows()}
        for row in sorted(rows, reverse=True):
            self.platform_table.removeRow(row)

    def _collect_platforms(self) -> list[str]:
        platforms: list[str] = []
        seen: set[str] = set()
        model = self.platform_table.model()
        for row in range(self.platform_table.rowCount()):
            val = ""
            item = self.platform_table.item(row, 0)
            if item:
                val = item.text()
            else:
                widget = self.platform_table.cellWidget(row, 0)
                if isinstance(widget, QLineEdit):
                    val = widget.text()
                else:
                    idx = model.index(row, 0)
                    val = model.data(idx, Qt.EditRole) or model.data(idx, Qt.DisplayRole) or ""
            val = str(val).strip()
            if val and val not in seen:
                platforms.append(val)
                seen.add(val)
        return platforms

    def _on_save_platforms_clicked(self) -> None:
        platforms = self._collect_platforms_from_table()
        print(f"DEBUG sales_platforms collected: {platforms}")
        save_sales_platforms(platforms)
        invalidate_cache()
        self.partners_updated.emit()
        window = self.window()
        if hasattr(window, "sales_tab"):
            refresh = getattr(window.sales_tab, "_refresh_sales_platform_candidates", None)
            if callable(refresh):
                refresh()
        QMessageBox.information(self, "Saved", get_text("partners_saved_msg"))

    def _commit_platform_edits(self) -> None:
        self.platform_table.clearFocus()
        QApplication.processEvents()
        if self.platform_table.state() == QAbstractItemView.EditingState:
            item = self.platform_table.currentItem()
            if item:
                self.platform_table.closePersistentEditor(item)
        editor = QApplication.focusWidget()
        if isinstance(editor, QLineEdit):
            idx = self.platform_table.currentIndex()
            if idx.isValid():
                self.platform_table.model().setData(idx, editor.text(), Qt.EditRole)

    def _collect_platforms_from_table(self) -> list[str]:
        self._commit_platform_edits()
        return self._collect_platforms()


class SettingsTab(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._settings = load_settings()
        self._root_dir = Path(__file__).resolve().parents[1]
        self._sheets_scopes = ["https://www.googleapis.com/auth/spreadsheets"]

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.api_key_edit = QLineEdit(self._settings.openai_api_key)
        self.api_key_edit.setEchoMode(QLineEdit.Password)
        self.api_key_toggle = QPushButton(get_text("settings_show_btn"))
        self.api_key_toggle.setCheckable(True)
        self.api_key_toggle.toggled.connect(self._toggle_api_key_visibility)
        api_row = QHBoxLayout()
        api_row.addWidget(self.api_key_edit)
        api_row.addWidget(self.api_key_toggle)

        self.sheet_id_edit = QLineEdit(
            self._normalize_spreadsheet_id(self._settings.spreadsheet_id)
        )
        self.sheet_status = QLabel()
        sheet_row = QHBoxLayout()
        sheet_row.addWidget(self.sheet_id_edit, 1)
        sheet_row.addWidget(self.sheet_status)

        self.sa_path_edit = QLineEdit(self._settings.service_account_json_path)
        self.sa_browse_btn = QPushButton(get_text("settings_browse_btn"))
        self.sa_browse_btn.clicked.connect(self._on_browse_service_account)
        self.sa_status = QLabel()
        self.sa_email_label = QLabel()
        self.sa_email_label.setText("")
        sa_row = QHBoxLayout()
        sa_row.addWidget(self.sa_path_edit, 1)
        sa_row.addWidget(self.sa_browse_btn)
        sa_row.addWidget(self.sa_status)
        sa_row.addWidget(self.sa_email_label)

        form.addRow("OpenAI API key", api_row)
        form.addRow("Spreadsheet ID", sheet_row)
        form.addRow("Service account JSON", sa_row)

        layout.addLayout(form)

        test_row = QHBoxLayout()
        self.btn_test_service = QPushButton(get_text("settings_test_connection_btn"))
        self.btn_test_service.clicked.connect(self._on_test_google)
        test_row.addStretch()
        test_row.addWidget(self.btn_test_service)
        layout.addLayout(test_row)

        debug_row = QHBoxLayout()
        self.btn_debug_report = QPushButton("Debug Report")
        self.btn_debug_report.clicked.connect(self._on_debug_report_clicked)
        debug_row.addStretch()
        debug_row.addWidget(self.btn_debug_report)
        layout.addLayout(debug_row)

        save_button = QPushButton(get_text("settings_save_btn"))
        save_button.clicked.connect(self._on_save_clicked)
        layout.addWidget(save_button)

        self.sheet_id_edit.textChanged.connect(self._on_sheet_id_changed)
        self.sa_path_edit.textChanged.connect(self._on_sa_path_changed)
        self._on_sheet_id_changed(self.sheet_id_edit.text())
        self._on_sa_path_changed(self.sa_path_edit.text())

    def _on_save_clicked(self) -> None:
        sheet_id = self._normalize_spreadsheet_id(self.sheet_id_edit.text().strip())
        self.sheet_id_edit.setText(sheet_id)
        sa_path = self.sa_path_edit.text().strip()

        if not sheet_id:
            QMessageBox.critical(self, "Error", "Spreadsheet ID is required.")
            return

        if not sa_path:
            QMessageBox.critical(self, "Error", "Service account JSON path is required.")
            return

        path_obj = Path(sa_path)
        if not path_obj.exists():
            QMessageBox.critical(self, "Error", "Service account JSON file not found.")
            return

        if not self._is_valid_service_account(path_obj):
            QMessageBox.critical(self, "Error", "Service account JSON is invalid.")
            return

        settings = AppSettings(
            openai_api_key=self.api_key_edit.text().strip(),
            spreadsheet_id=sheet_id,
            service_account_json_path=sa_path,
        )
        save_settings(settings)
        QMessageBox.information(self, "Saved", "Settings saved.")

    def _toggle_api_key_visibility(self, checked: bool) -> None:
        self.api_key_edit.setEchoMode(
            QLineEdit.Normal if checked else QLineEdit.Password
        )
        self.api_key_toggle.setText(
            get_text("settings_hide_btn") if checked else get_text("settings_show_btn")
        )

    def _normalize_spreadsheet_id(self, text: str) -> str:
        if not text:
            return ""
        text = text.strip()
        if "docs.google.com" in text:
            match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", text)
            if match:
                return match.group(1)
        return text

    def _on_sheet_id_changed(self, text: str) -> None:
        normalized = self._normalize_spreadsheet_id(text)
        if normalized != text:
            self.sheet_id_edit.blockSignals(True)
            self.sheet_id_edit.setText(normalized)
            self.sheet_id_edit.blockSignals(False)
        self._update_sheet_status(normalized)

    def _on_sa_path_changed(self, text: str) -> None:
        self._update_sa_status(text.strip())

    def _on_browse_service_account(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Service Account JSON", "", "JSON Files (*.json)"
        )
        if not path:
            return
        self.sa_path_edit.setText(path)

    def _on_browse_client_secrets(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Select OAuth client secrets JSON", "", "JSON Files (*.json)"
        )
        if path:
            self.client_secrets_edit.setText(path)

    def _update_sheet_status(self, value: str) -> None:
        if not value:
            self.sheet_status.setText(get_text("settings_status_empty"))
        else:
            self.sheet_status.setText(get_text("settings_status_ok"))

    def _update_sa_status(self, path_str: str) -> None:
        if not path_str:
            self.sa_status.setText(get_text("settings_status_empty"))
            self.sa_email_label.setText("")
            return
        path = Path(path_str)
        if not path.exists():
            self.sa_status.setText(get_text("settings_status_not_found"))
            self.sa_email_label.setText("")
            return
        email = self._is_valid_service_account(path)
        if email:
            self.sa_status.setText(get_text("settings_status_ok"))
            self.sa_email_label.setText(
                get_text("settings_share_target").format(email=email)
            )
        else:
            self.sa_status.setText("Invalid")
            self.sa_email_label.setText("")

    def _is_valid_service_account(self, path: Path) -> str:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and data.get("client_email"):
                return str(data.get("client_email"))
            return ""
        except Exception:
            return ""

    def _on_test_google(self) -> None:
        sheet_id = self._normalize_spreadsheet_id(self.sheet_id_edit.text().strip()) or env.get_spreadsheet_id()
        if not sheet_id:
            QMessageBox.warning(self, "Error", "Spreadsheet ID is not configured.")
            return
        sa_path = self.sa_path_edit.text().strip()
        if not sa_path:
            QMessageBox.critical(self, "Error", "Service account JSON path is required.")
            return
        path_obj = Path(sa_path)
        if not path_obj.exists():
            QMessageBox.critical(self, "Error", "Service account JSON file not found.")
            return
        client_email = ""
        try:
            data = json.loads(path_obj.read_text(encoding="utf-8-sig"))
            client_email = data.get("client_email", "")
            if not client_email:
                QMessageBox.critical(self, "Error", "Service account JSON is invalid.")
                return
        except Exception:
            QMessageBox.critical(self, "Error", "Service account JSON is invalid.")
            return

        try:
            client = gspread.service_account(filename=str(path_obj))
            sh = client.open_by_key(sheet_id)
            _ = sh.title
            QMessageBox.information(self, "Success", "Service account can access the spreadsheet.")
        except GSpreadException as exc:
            msg = str(exc)
            hint = ""
            if "403" in msg or "Permission denied" in msg:
                hint = f"Share your spreadsheet with the service account email (editor permission): {client_email}"
            QMessageBox.critical(self, "Error", f"Failed to access Google Sheets: {msg}\n{hint}")
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"Failed to access Google Sheets: {exc}")

    def _on_debug_report_clicked(self) -> None:
        try:
            main = self.window()
            if not hasattr(main, "_write_debug_report"):
                raise RuntimeError("Main window has no _write_debug_report()")
            path = main._write_debug_report()
            QMessageBox.information(self, "Debug Report", f"Saved:\n{path}")
        except Exception:
            import traceback
            QMessageBox.critical(self, "Debug Report", traceback.format_exc())



class PurchaseTab(QWidget):
    def __init__(self):
        super().__init__()
        self._partners = load_partners()
        self._dict_purchase = load_purchase_dict()
        self._last_ocr_raw: Dict[str, Any] | None = None
        self._last_ocr_normalized: Dict[str, Any] | None = None
        self._bulk_purchase_mode = False
        self._bulk_applying = False
        self._ui_applying = False
        self.init_ui()
        self._connect_signals()

    def init_ui(self):
        layout = QVBoxLayout(self)

        ocr_row = QHBoxLayout()
        self.btn_purchase_ocr = QPushButton(get_text("purchase_import_btn"))
        self.btn_purchase_clear = QPushButton(get_text("btn_clear_all"))
        ocr_row.addWidget(self.btn_purchase_ocr)
        ocr_row.addWidget(self.btn_purchase_clear)
        ocr_row.addStretch()
        layout.addLayout(ocr_row)

        # --- Shared Fields ---
        shared_group = QGroupBox(get_text("purchase_shared_group_title"))
        shared_layout = QFormLayout()

        self.date_edit = QComboBox()
        self.date_edit.setEditable(True)
        if self.date_edit.lineEdit() is not None:
            self.date_edit.lineEdit().setPlaceholderText("YYYY/M/D")
        supplier_name_row = QWidget()
        supplier_name_layout = QHBoxLayout(supplier_name_row)
        supplier_name_layout.setContentsMargins(0, 0, 0, 0)
        self.supplier_combo = QComboBox()
        self.supplier_combo.setEditable(True)
        self.supplier_name_edit = QLineEdit()
        supplier_name_layout.addWidget(self.supplier_combo, 1)
        supplier_name_layout.addWidget(self.supplier_name_edit, 2)
        self.supplier_address_edit = QLineEdit()
        self.license_no_combo = QComboBox()
        self.license_no_combo.setEditable(False)
        self.partner_type_combo = QComboBox()
        self.partner_type_combo.setEditable(False)
        self.partner_type_combo.addItems(["", "法人", "個人"])
        self.reload_partners()

        fee_row_widget = QWidget()
        fee_row_layout = QHBoxLayout(fee_row_widget)
        fee_row_layout.setContentsMargins(0, 0, 0, 0)
        self.purchase_fee_edit = QLineEdit()
        self.purchase_fee_combo = QComboBox()
        self.purchase_fee_combo.setEditable(False)
        self.purchase_fee_combo.currentTextChanged.connect(self._on_purchase_fee_choice_changed)
        fee_row_layout.addWidget(self.purchase_fee_edit)
        fee_row_layout.addWidget(self.purchase_fee_combo)

        shipping_row_widget = QWidget()
        shipping_row_layout = QHBoxLayout(shipping_row_widget)
        shipping_row_layout.setContentsMargins(0, 0, 0, 0)
        self.purchase_shipping_edit = QLineEdit()
        self.purchase_shipping_combo = QComboBox()
        self.purchase_shipping_combo.setEditable(False)
        self.purchase_shipping_combo.currentTextChanged.connect(self._on_purchase_shipping_choice_changed)
        shipping_row_layout.addWidget(self.purchase_shipping_edit)
        shipping_row_layout.addWidget(self.purchase_shipping_combo)

        self.split_count_spin = QSpinBox()
        self.split_count_spin.setRange(1, 100)
        self.split_count_spin.setValue(1)
        self.split_count_spin.valueChanged.connect(self.update_item_table_rows)
        self.bulk_purchase_mode_checkbox = QCheckBox("まとめ仕入れモード")
        self.bulk_shipping_combo = QComboBox()
        self.bulk_shipping_combo.setEditable(True)
        self.bulk_fee_combo = QComboBox()
        self.bulk_fee_combo.setEditable(True)
        self.bulk_item_subtotal_combo = QComboBox()
        self.bulk_item_subtotal_combo.setEditable(True)
        self.purchase_total_amount_edit = QLineEdit()
        self.purchase_total_amount_edit.setReadOnly(True)

        shared_layout.addRow(get_text("purchase_date_label") + ":", self.date_edit)
        shared_layout.addRow(get_text("purchase_supplier_name_label") + ":", supplier_name_row)
        shared_layout.addRow(get_text("purchase_supplier_address_label") + ":", self.supplier_address_edit)
        shared_layout.addRow(get_text("purchase_permit_number_label") + ":", self.license_no_combo)
        shared_layout.addRow(get_text("purchase_supplier_attr_label") + ":", self.partner_type_combo)
        shared_layout.addRow(get_text("purchase_fee_label") + ":", fee_row_widget)
        shared_layout.addRow(get_text("purchase_shipping_label") + ":", shipping_row_widget)
        shared_layout.addRow(get_text("purchase_split_count_label") + ":", self.split_count_spin)
        shared_layout.addRow(self.bulk_purchase_mode_checkbox)
        shared_layout.addRow(get_text("bulk_shipping_label") + ":", self.bulk_shipping_combo)
        shared_layout.addRow(get_text("bulk_fee_label") + ":", self.bulk_fee_combo)
        shared_layout.addRow(get_text("bulk_item_subtotal_label") + ":", self.bulk_item_subtotal_combo)
        shared_layout.addRow(get_text("bulk_total_amount_label") + ":", self.purchase_total_amount_edit)

        shared_group.setLayout(shared_layout)
        layout.addWidget(shared_group)

        # --- Items Table ---
        items_group = QGroupBox(get_text("purchase_items_group_title"))
        items_layout = QVBoxLayout()
        self.items_table = QTableWidget()
        self.items_table.setColumnCount(5)
        self.items_table.setHorizontalHeaderLabels([
            get_text("purchase_table_col_name"),
            get_text("purchase_table_col_qty"),
            get_text("purchase_table_col_price"),
            get_text("purchase_table_col_model"),
            get_text("purchase_table_col_features"),
        ])
        header = self.items_table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.setSectionResizeMode(3, QHeaderView.Interactive)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        self.items_table.setColumnWidth(1, 60)
        self.items_table.setColumnWidth(2, 90)
        items_layout.addWidget(self.items_table)

        name_price_row = QHBoxLayout()
        name_price_row.setContentsMargins(0, 0, 0, 0)
        name_price_row.setSpacing(8)

        self.item_name_combo = QComboBox()
        self.item_name_combo.setEditable(False)
        self.item_price_combo = QComboBox()
        self.item_price_combo.setEditable(False)
        self._populate_purchase_dict_choices()

        name_price_row.addWidget(QLabel(get_text("purchase_name_candidates_label")))
        name_price_row.addWidget(self.item_name_combo, 1)
        name_price_row.addWidget(QLabel(get_text("purchase_price_candidates_label")))
        name_price_row.addWidget(self.item_price_combo, 1)

        self.item_name_combo.currentTextChanged.connect(self._on_item_name_choice_changed)
        self.item_price_combo.currentTextChanged.connect(self._on_item_price_choice_changed)
        self.items_table.itemSelectionChanged.connect(self._on_items_selection_changed)

        items_layout.addLayout(name_price_row)
        items_group.setLayout(items_layout)
        layout.addWidget(items_group)

        # Initialize table rows
        self.update_item_table_rows()

        # --- Actions ---
        btn_layout = QHBoxLayout()
        self.append_btn = QPushButton(get_text("purchase_append_btn"))
        # self.append_btn.clicked.connect(self._on_append_clicked)  # Disabled: method does not exist
        btn_layout.addWidget(self.append_btn)
        layout.addLayout(btn_layout)

    def _connect_signals(self) -> None:
        self.btn_purchase_ocr.clicked.connect(self._on_purchase_ocr_clicked)
        self.btn_purchase_clear.clicked.connect(self._on_clear_all_clicked)
        self.append_btn.clicked.connect(self.on_append)
        self.supplier_combo.currentTextChanged.connect(self._on_partner_selected)
        self.bulk_purchase_mode_checkbox.toggled.connect(
            self._on_bulk_purchase_mode_changed
        )
        self.bulk_purchase_mode_checkbox.toggled.connect(self._apply_bulk_allocation)
        self.purchase_total_amount_edit.textChanged.connect(self._apply_bulk_unit_prices)
        self.bulk_shipping_combo.currentTextChanged.connect(self._on_bulk_amount_changed)
        self.bulk_fee_combo.currentTextChanged.connect(self._on_bulk_amount_changed)
        self.bulk_item_subtotal_combo.currentTextChanged.connect(self._on_bulk_amount_changed)
        self.items_table.itemChanged.connect(self._on_purchase_item_changed)
        self.items_table.model().rowsInserted.connect(self._on_items_rows_changed)
        self.items_table.model().rowsRemoved.connect(self._on_items_rows_changed)
        self._on_bulk_purchase_mode_changed(False)

    def _on_clear_all_clicked(self) -> None:
        result = QMessageBox.question(
            self,
            get_text("dlg_confirm"),
            get_text("msg_clear_all_confirm"),
            QMessageBox.Yes | QMessageBox.No,
        )
        if result != QMessageBox.Yes:
            return
        self.clear_all_inputs()

    def clear_all_inputs(self) -> None:
        blockers = []
        widget_names = (
            "date_edit",
            "supplier_combo",
            "supplier_name_edit",
            "supplier_address_edit",
            "license_no_combo",
            "partner_type_combo",
            "purchase_fee_edit",
            "purchase_fee_combo",
            "purchase_shipping_edit",
            "purchase_shipping_combo",
            "split_count_spin",
            "bulk_purchase_mode_checkbox",
            "bulk_shipping_combo",
            "bulk_fee_combo",
            "bulk_item_subtotal_combo",
            "purchase_total_amount_edit",
            "item_name_combo",
            "item_price_combo",
            "items_table",
        )
        for name in widget_names:
            widget = getattr(self, name, None)
            if widget is not None:
                blockers.append(QSignalBlocker(widget))

        date_edit = getattr(self, "date_edit", None)
        if isinstance(date_edit, QComboBox):
            date_edit.setCurrentIndex(-1)
            date_edit.setCurrentText("")
        elif isinstance(date_edit, QLineEdit):
            date_edit.setText("")

        supplier_combo = getattr(self, "supplier_combo", None)
        if isinstance(supplier_combo, QComboBox):
            supplier_combo.setCurrentText("")
        supplier_name_edit = getattr(self, "supplier_name_edit", None)
        if isinstance(supplier_name_edit, QLineEdit):
            supplier_name_edit.setText("")
        supplier_address_edit = getattr(self, "supplier_address_edit", None)
        if isinstance(supplier_address_edit, QLineEdit):
            supplier_address_edit.setText("")
        license_no_combo = getattr(self, "license_no_combo", None)
        if isinstance(license_no_combo, QComboBox):
            license_no_combo.setCurrentIndex(0)
        partner_type_combo = getattr(self, "partner_type_combo", None)
        if isinstance(partner_type_combo, QComboBox):
            partner_type_combo.setCurrentIndex(0)

        purchase_fee_edit = getattr(self, "purchase_fee_edit", None)
        if isinstance(purchase_fee_edit, QLineEdit):
            purchase_fee_edit.setText("0")
        purchase_shipping_edit = getattr(self, "purchase_shipping_edit", None)
        if isinstance(purchase_shipping_edit, QLineEdit):
            purchase_shipping_edit.setText("0")
        purchase_fee_combo = getattr(self, "purchase_fee_combo", None)
        if isinstance(purchase_fee_combo, QComboBox):
            purchase_fee_combo.setCurrentIndex(-1)
        purchase_shipping_combo = getattr(self, "purchase_shipping_combo", None)
        if isinstance(purchase_shipping_combo, QComboBox):
            purchase_shipping_combo.setCurrentIndex(-1)

        split_count_spin = getattr(self, "split_count_spin", None)
        if isinstance(split_count_spin, QSpinBox):
            split_count_spin.setValue(1)
        bulk_checkbox = getattr(self, "bulk_purchase_mode_checkbox", None)
        if isinstance(bulk_checkbox, QCheckBox):
            bulk_checkbox.setChecked(False)
        self._bulk_purchase_mode = False

        total_edit = getattr(self, "purchase_total_amount_edit", None)
        if isinstance(total_edit, QLineEdit):
            total_edit.setText("0")
        bulk_shipping_combo = getattr(self, "bulk_shipping_combo", None)
        if isinstance(bulk_shipping_combo, QComboBox):
            bulk_shipping_combo.setCurrentText("0")
        bulk_fee_combo = getattr(self, "bulk_fee_combo", None)
        if isinstance(bulk_fee_combo, QComboBox):
            bulk_fee_combo.setCurrentText("0")
        bulk_item_subtotal_combo = getattr(self, "bulk_item_subtotal_combo", None)
        if isinstance(bulk_item_subtotal_combo, QComboBox):
            bulk_item_subtotal_combo.setCurrentText("0")

        item_name_combo = getattr(self, "item_name_combo", None)
        if isinstance(item_name_combo, QComboBox):
            item_name_combo.setCurrentIndex(-1)
        item_price_combo = getattr(self, "item_price_combo", None)
        if isinstance(item_price_combo, QComboBox):
            item_price_combo.setCurrentIndex(-1)

        items_table = getattr(self, "items_table", None)
        if isinstance(items_table, QTableWidget):
            items_table.setRowCount(0)
            items_table.setRowCount(1)
            items_table.setItem(0, 0, QTableWidgetItem(""))
            items_table.setItem(0, 1, QTableWidgetItem("1"))
            items_table.setItem(0, 2, QTableWidgetItem("0"))
            items_table.setItem(0, 3, QTableWidgetItem(""))
            items_table.setItem(0, 4, QTableWidgetItem(""))

        self._last_ocr_raw = None
        self._last_ocr_normalized = None
    def _on_purchase_item_changed(self, item):
        """Sanitize numeric cells (qty/price) and keep table data consistent."""
        if self._ui_applying:
            return
        if self._bulk_applying:
            return
        if item is None:
            return

        col = item.column()

        # Expected columns: 0=name, 1=qty, 2=price, 3=model, 4=features
        if col not in (1, 2):
            return

        raw = (item.text() or "").strip()

        # Allow empty -> 0
        if raw == "":
            normalized = "0"
        else:
            # Remove commas, currency symbols, spaces, etc. Keep digits and a leading '-'.
            s = raw.replace(",", "")
            cleaned = []
            for i, ch in enumerate(s):
                if ch.isdigit():
                    cleaned.append(ch)
                elif ch == "-" and i == 0:
                    cleaned.append(ch)
            normalized = "".join(cleaned)
            if normalized in ("", "-"):
                normalized = "0"

        if raw == normalized:
            return

        # Avoid recursive signals while editing
        try:
            from PySide6.QtCore import QSignalBlocker
            with QSignalBlocker(self.items_table):
                item.setText(normalized)
        except Exception:
            item.setText(normalized)

        if self._bulk_purchase_mode and col == 1:
            self._apply_bulk_unit_prices()

    def _on_bulk_purchase_mode_changed(self, checked: bool) -> None:
        self.purchase_total_amount_edit.setVisible(checked)
        self.bulk_shipping_combo.setVisible(checked)
        self.bulk_fee_combo.setVisible(checked)
        self.bulk_item_subtotal_combo.setVisible(checked)
        self.set_bulk_purchase_mode(bool(checked))

    def set_bulk_purchase_mode(self, enabled: bool) -> None:
        self._bulk_purchase_mode = bool(enabled)
        if self._bulk_purchase_mode:
            self._recalc_bulk_total()
            self._ensure_bulk_row_count()
            self._apply_bulk_unit_prices()

    def _populate_partner_combo(self) -> None:
        names = [p.name for p in self._partners if p.name]
        self.supplier_combo.clear()
        self.supplier_combo.addItem("")
        for name in names:
            self.supplier_combo.addItem(name)
        license_values = list(
            {p.license_no for p in self._partners if p.license_no}
        )
        self.license_no_combo.clear()
        self.license_no_combo.addItem("")
        for lic in license_values:
            self.license_no_combo.addItem(lic)

    def _on_partner_selected(self, text: str) -> None:
        self.supplier_name_edit.setText(text)
        self._apply_partner_defaults_by_name(text)

    def reload_partners(self) -> None:
        current_text = self.supplier_combo.currentText()
        current_license = self.license_no_combo.currentText()
        self._partners = load_partners()
        self._populate_partner_combo()
        self.supplier_combo.setCurrentText(current_text)
        self.license_no_combo.setCurrentText(current_license)

    def _apply_partner_defaults_by_name(self, name: str) -> None:
        partner = next((p for p in self._partners if p.name == name), None)
        if not partner:
            self.partner_type_combo.setCurrentIndex(0)
            self.license_no_combo.setCurrentIndex(0)
            return
        self.partner_type_combo.setCurrentText(partner.partner_type)
        self.license_no_combo.setCurrentText(partner.license_no)

    def _populate_purchase_dict_choices(self) -> None:
        names = self._get_item_name_words()
        if names:
            self.item_name_combo.clear()
            self.item_name_combo.addItems([""] + [str(n) for n in names])

    def _get_item_name_words(self) -> list[str]:
        words = self._dict_purchase.get("item_name_words") or self._dict_purchase.get("item_name_choices") or []
        cleaned: list[str] = []
        seen: set[str] = set()
        for word in words:
            val = str(word).strip()
            if val and val not in seen:
                cleaned.append(val)
                seen.add(val)
        return cleaned

    def update_item_table_rows(self):
        count = self.split_count_spin.value()
        if self._bulk_purchase_mode:
            self._ensure_bulk_row_count()
            self._apply_bulk_unit_prices()
            return
        self.items_table.setRowCount(count)

    def _sync_split_count_with_rows(self) -> None:
        if self._bulk_purchase_mode:
            return
        split_count_spin = getattr(self, "split_count_spin", None)
        if not isinstance(split_count_spin, QSpinBox):
            return
        row_count = self.items_table.rowCount()
        if split_count_spin.value() == row_count:
            return
        with QSignalBlocker(split_count_spin):
            split_count_spin.setValue(row_count)

    def _collect_date_candidates(self, data: Dict[str, Any]) -> list[str]:
        def from_field(value: Any) -> list[str]:
            if isinstance(value, dict):
                raw = []
                main_val = value.get("main")
                if main_val not in (None, ""):
                    raw.append(str(main_val))
                candidates = value.get("candidates") or []
                if isinstance(candidates, (list, tuple, set)):
                    raw.extend([str(c) for c in candidates if c not in (None, "")])
                return raw
            if value not in (None, ""):
                return [str(value)]
            return []

        candidates: list[str] = []
        shared = data.get("shared") or {}
        for key in ("date", "purchase_date", "issue_date", "order_date", "transaction_date"):
            candidates += from_field(shared.get(key))
            candidates += from_field(data.get(key))

        raw_text = (
            data.get("raw_text")
            or data.get("text")
            or data.get("raw")
            or shared.get("raw_text")
        )
        if not raw_text and isinstance(getattr(self, "_last_ocr_raw", None), dict):
            raw_text = (
                self._last_ocr_raw.get("raw_text")
                or self._last_ocr_raw.get("text")
                or self._last_ocr_raw.get("raw")
            )
        if isinstance(raw_text, str):
            candidates += extract_date_candidates(raw_text)

        normalized = [normalize_date_str(c) for c in candidates if c not in (None, "")]
        unique = _dedupe_preserve(normalized)
        return _sort_dates_desc(unique)

    def _apply_date_candidates(
        self,
        combo: QComboBox,
        candidates: list[str],
        preferred: str | None = None,
    ) -> None:
        preferred_norm = normalize_date_str(preferred or "")
        issue_pref = ""
        if isinstance(getattr(self, "_last_ocr_raw", None), dict):
            raw_text = (
                self._last_ocr_raw.get("raw_text")
                or self._last_ocr_raw.get("text")
                or self._last_ocr_raw.get("raw")
            )
            if isinstance(raw_text, str):
                match = re.search(
                    r"発行日\s*[:：]\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日",
                    raw_text,
                )
                if match:
                    y, mo, d = match.groups()
                    issue_pref = f"{int(y)}/{int(mo)}/{int(d)}"
        with QSignalBlocker(combo):
            combo.clear()
            combo.addItems(candidates or [""])
            if issue_pref:
                idx = combo.findText(issue_pref)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
                elif candidates:
                    combo.setCurrentIndex(0)
            elif preferred_norm:
                idx = combo.findText(preferred_norm)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
                elif candidates:
                    combo.setCurrentIndex(0)
            elif candidates:
                combo.setCurrentIndex(0)

    def _on_items_rows_changed(self) -> None:
        if self._bulk_purchase_mode:
            self._ensure_bulk_row_count()
            self._apply_bulk_unit_prices()
            return
        self._sync_split_count_with_rows()

    def read_form(self) -> Tuple[PurchaseShared, List[PurchaseItem]]:
        try:
            fee_value = int(self.purchase_fee_edit.text()) if self.purchase_fee_edit.text() else 0
        except ValueError:
            fee_value = 0
        try:
            shipping_value = int(self.purchase_shipping_edit.text()) if self.purchase_shipping_edit.text() else 0
        except ValueError:
            shipping_value = 0

        shared = PurchaseShared(
            date=self.date_edit.currentText(),
            supplier_name=self.supplier_combo.currentText()
            or self.supplier_name_edit.text(),
            supplier_address=self.supplier_address_edit.text(),
            permit_number=self.license_no_combo.currentText(),
            supplier_attr=self.partner_type_combo.currentText(),
            fee=fee_value,
            shipping=shipping_value,
            split_count=self.split_count_spin.value()
        )

        items = []
        for row in range(self.items_table.rowCount()):
            name_widget = self.items_table.cellWidget(row, 0)
            name_item = self.items_table.item(row, 0)
            qty_item = self.items_table.item(row, 1)
            price_widget = self.items_table.cellWidget(row, 2)
            price_item = self.items_table.item(row, 2)
            model_widget = self.items_table.cellWidget(row, 3)
            model_item = self.items_table.item(row, 3)
            feat_item = self.items_table.item(row, 4)

            if isinstance(name_widget, QComboBox):
                name = name_widget.currentText()
            else:
                name = name_item.text() if name_item else ""
            try:
                qty = int(qty_item.text()) if qty_item and qty_item.text() else 0
            except ValueError:
                qty = 0
            try:
                if isinstance(price_widget, QComboBox):
                    price_str = price_widget.currentText()
                else:
                    price_str = price_item.text() if price_item else "0"
                price = int(price_str) if price_str else 0
            except ValueError:
                price = 0
            if isinstance(model_widget, QComboBox):
                model = model_widget.currentText()
            else:
                model = model_item.text() if model_item else ""
            features = feat_item.text() if feat_item else ""

            items.append(PurchaseItem(name, qty, price, model, features))

        return shared, items

    def on_append(self):
        shared, items = self.read_form()
        rows = build_purchase_rows(shared, items, bulk_mode=self._bulk_purchase_mode)
        sheet_id = env.get_spreadsheet_id()

        if not sheet_id:
            QMessageBox.warning(self, "Error", "Please provide a Spreadsheet ID.")
            return

        try:
            sheets.append_rows(sheet_id, rows)
            QMessageBox.information(self, "Success", "Rows appended to Google Sheet.")
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    # Remaining PurchaseTab helper methods omitted for brevity but should mirror previous implementation
    def _on_purchase_ocr_clicked(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            get_text("ocr_import_btn"),
            "",
            "Images (*.png *.jpg *.jpeg *.pdf)",
        )
        if not file_path:
            return

        try:
            self.reload_partners()
            print("[purchase_ocr] starting OCR for:", file_path)
            data = run_purchase_ocr([file_path])
            print("[purchase_ocr] listing created:", data)
            self._last_ocr_raw = json.loads(json.dumps(data, ensure_ascii=False))
            raw_name = (data.get("shared") or {}).get("supplier_name", "")
            raw_addr = (data.get("shared") or {}).get("supplier_address", "")
            norm_name = normalize_text(
                raw_name, (self._dict_purchase.get("normalize") or {}).get("supplier_name", {})
            )
            norm_addr = normalize_text(
                raw_addr, (self._dict_purchase.get("normalize") or {}).get("supplier_address", {})
            )
            print(f"DEBUG Purchase normalize supplier_name: raw={raw_name} normalized={norm_name}")
            print(f"DEBUG Purchase normalize supplier_address: raw={raw_addr} normalized={norm_addr}")
            print("[PURCHASE_OCR] handler executed")
        except Exception as exc:
            QMessageBox.critical(self, "OCR Error", f"Purchase OCR failed:\n{exc}")
            return

        date_candidates = self._collect_date_candidates(data)
        self._ui_applying = True
        try:
            with QSignalBlocker(self.items_table), QSignalBlocker(self.purchase_total_amount_edit):
                self._set_purchase_ui_values(data)
                self._sync_split_count_with_rows()
                self._fill_bulk_fields(data)
                self._apply_date_candidates(self.date_edit, date_candidates, self.date_edit.currentText())
        finally:
            self._ui_applying = False
        self._apply_bulk_unit_prices()

    def _set_purchase_ui_values(self, data: Dict[str, Any]) -> None:
        shared = data.get("shared", {}) or {}
        amount_candidates = data.get("amount_candidates") or []

        def set_line(widget: QWidget, value: Any) -> None:
            text = str(value) if value not in (None, "") else ""
            if isinstance(widget, QComboBox):
                widget.setCurrentText(text)
            elif isinstance(widget, QLineEdit):
                widget.setText(text)

        set_line(self.date_edit, normalize_date_str(shared.get("date", "")))
        self.reload_partners()
        supplier_val = normalize_text(
            shared.get("supplier_name", ""), (self._dict_purchase.get("normalize") or {}).get("supplier_name", {})
        )
        self.supplier_combo.setCurrentText(str(supplier_val))
        self.supplier_name_edit.setText(str(supplier_val))
        self._apply_partner_defaults_by_name(str(supplier_val))
        normalized_address = normalize_text(
            shared.get("supplier_address", ""), (self._dict_purchase.get("normalize") or {}).get("supplier_address", {})
        )
        set_line(self.supplier_address_edit, normalized_address)
        self.license_no_combo.setCurrentText(str(shared.get("permit_number", "")))
        self.partner_type_combo.setCurrentText(str(shared.get("supplier_attr", "")))

        def set_amount(edit: QLineEdit, combo: QComboBox, value: Any) -> None:
            main_val = value if value not in (None, "") else ""
            items = [str(main_val)] if main_val != "" else [""]
            items += [str(c) for c in amount_candidates if str(c) != str(main_val)]
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(items)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
            edit.setText(str(main_val) if main_val != "" else "")

        set_amount(self.purchase_fee_edit, self.purchase_fee_combo, shared.get("purchase_fee", ""))
        set_amount(self.purchase_shipping_edit, self.purchase_shipping_combo, shared.get("purchase_shipping", ""))

        items = data.get("items", []) or []
        self.items_table.setRowCount(len(items))
        for row, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            name_data = item.get("name", {})
            item_name_map = (self._dict_purchase.get("normalize") or {}).get("item_name", {})
            if isinstance(name_data, dict) and "main" in name_data:
                main_val = apply_substitution(name_data.get("main", ""), item_name_map)
                candidates = name_data.get("candidates") or []
                if isinstance(candidates, (list, tuple, set)):
                    candidates = [apply_substitution(c, item_name_map) for c in candidates]
                name_data = {
                    **name_data,
                    "main": main_val,
                    "candidates": candidates,
                }
            else:
                name_data = apply_substitution(name_data, item_name_map)
            self._set_item_combo(row, 0, name_data)
            self.items_table.setItem(row, 1, QTableWidgetItem(str(item.get("qty", 1))))
            self._set_item_combo(row, 2, item.get("price", {}))
            self._set_item_combo(row, 3, item.get("model", {}))
            self.items_table.setItem(row, 4, QTableWidgetItem(str(item.get("features", ""))))

        self._fill_bulk_fields(data)

        self._last_ocr_normalized = {
            "shared": {
                "date": self.date_edit.currentText(),
                "supplier_name": self.supplier_combo.currentText() or self.supplier_name_edit.text(),
                "supplier_address": self.supplier_address_edit.text(),
                "permit_number": self.license_no_combo.currentText(),
                "supplier_attr": self.partner_type_combo.currentText(),
            },
            "items": [
                {
                    "name": self._get_item_text(row, 0),
                    "qty": self._get_item_text(row, 1),
                    "price": self._get_item_text(row, 2),
                    "model": self._get_item_text(row, 3),
                    "features": self._get_item_text(row, 4),
                }
                for row in range(self.items_table.rowCount())
            ],
        }

    def _on_purchase_fee_choice_changed(self, text: str) -> None:
        self.purchase_fee_edit.setText(text)

    def _on_purchase_shipping_choice_changed(self, text: str) -> None:
        self.purchase_shipping_edit.setText(text)

    def _on_items_selection_changed(self) -> None:
        pass

    def _on_item_name_choice_changed(self, text: str) -> None:
        pass

    def _on_item_price_choice_changed(self, text: str) -> None:
        pass

    def _set_item_combo(self, row: int, col: int, data: Any) -> None:
        """Set an editable combo box cell for Items table.

        data can be:
          - {"main": ..., "candidates": [...]}  # candidate-aware dict
          - plain str / int                     # simple value
          - None
        """
        combo = QComboBox(self.items_table)
        # ★ 全列、Name と同じく「候補＋直接編集OK」
        combo.setEditable(True)

        # --- normalize data ---
        if isinstance(data, dict):
            main_val = data.get("main")
            cands = data.get("candidates") or []
        else:
            main_val = data
            cands = []

        values: list[str] = []

        # Model 列（col == 3）のときだけ、先頭に空欄を入れる
        if col == 3:
            values.append("")

        if main_val not in (None, ""):
            values.append(str(main_val))

        for c in cands:
            s = str(c)
            if s and s not in values:
                values.append(s)

        if col == 0:
            for word in self._get_item_name_words():
                if word not in values:
                    values.append(word)

        # 何も無ければ空文字1つだけ
        if not values:
            values.append("")

        combo.addItems(values)

        # main_val があればそこにカーソルを合わせる（Model列は空欄からでもOK）
        if main_val not in (None, ""):
            idx = combo.findText(str(main_val))
            if idx >= 0:
                combo.setCurrentIndex(idx)

        if col == 0:
            completer = QCompleter(self._get_item_name_words(), combo)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
            combo.setCompleter(completer)

        self.items_table.setCellWidget(row, col, combo)

    def _get_item_text(self, row: int, col: int) -> str:
        widget = self.items_table.cellWidget(row, col)
        if isinstance(widget, QComboBox):
            return widget.currentText()
        item = self.items_table.item(row, col)
        return item.text() if item else ""

    def _to_int(self, v: Any) -> int | None:
        if v is None:
            return None
        if isinstance(v, (int, float)):
            return int(v)
        s = str(v).strip().replace(",", "")
        if not s:
            return None
        try:
            return int(float(s))
        except Exception:
            return None

    def _to_int0(self, v: Any) -> int:
        value = self._to_int(v)
        return value if value is not None else 0

    def _set_line_edit_int(self, edit: QLineEdit, value: int | None) -> None:
        if value is not None:
            edit.setText(str(value))

    def _populate_bulk_combo(
        self, combo: QComboBox, candidates: list[int], selected: int | None
    ) -> None:
        items: list[str] = []
        for val in candidates:
            text = str(val)
            if text not in items:
                items.append(text)
        selected_text = "" if selected is None else str(selected)
        if selected_text and selected_text not in items:
            items.insert(0, selected_text)
        if "0" not in items:
            items.insert(0, "0")
        with QSignalBlocker(combo):
            combo.clear()
            combo.addItems(items)
            if selected_text:
                combo.setCurrentText(selected_text)

    def _recalc_bulk_total(self) -> int:
        if not self._bulk_purchase_mode:
            return 0
        ship = self._to_int0(self.bulk_shipping_combo.currentText())
        fee = self._to_int0(self.bulk_fee_combo.currentText())
        subtotal = self._to_int0(self.bulk_item_subtotal_combo.currentText())
        total = ship + fee + subtotal
        self._ui_applying = True
        try:
            with QSignalBlocker(self.purchase_total_amount_edit):
                self.purchase_total_amount_edit.setText(str(total))
        finally:
            self._ui_applying = False
        return total

    def _on_bulk_amount_changed(self) -> None:
        if not self._bulk_purchase_mode or self._ui_applying:
            return
        self._recalc_bulk_total()
        self._apply_bulk_unit_prices()

    def _fill_bulk_fields(self, form: dict | None) -> None:
        bulk_on = self.bulk_purchase_mode_checkbox.isChecked()
        print("[PURCHASE_OCR] bulk_on=", bulk_on)
        if not bulk_on:
            return
        form_dict = form if isinstance(form, dict) else {}
        print("[PURCHASE_OCR] form_keys=", sorted(list(form_dict.keys())) if isinstance(form_dict, dict) else type(form_dict))

        def pick_value(keys: list[str]):
            for k in keys:
                v = form_dict.get(k)
                if v not in (None, ""):
                    return v
            return None

        total_keys = [
            "total_price",
            "total_amount",
            "grand_total",
            "total",
            "amount_total",
            "purchase_total",
            "purchase_amount",
        ]
        shipping_keys = [
            "shipping_total",
            "shipping",
            "postage",
            "shipping_amount",
            "purchase_shipping",
        ]
        fee_keys = [
            "fee_total",
            "fee",
            "commission",
            "fee_amount",
            "purchase_fee",
        ]

        total_val = pick_value(total_keys)
        shipping_val = pick_value(shipping_keys)
        fee_val = pick_value(fee_keys)

        ship = self._to_int(shipping_val)
        if ship is None:
            ship = self._to_int(self.purchase_shipping_edit.text()) or 0
        fee = self._to_int(fee_val)
        if fee is None:
            fee = self._to_int(self.purchase_fee_edit.text()) or 0

        total = self._to_int(total_val)

        raw_candidates = form_dict.get("amount_candidates") or []
        candidates: list[int] = []
        for val in raw_candidates:
            conv = self._to_int(val)
            if conv is not None and conv not in candidates:
                candidates.append(conv)

        item_subtotal = None
        if total is not None:
            item_subtotal = total - ship - fee
        elif candidates:
            item_subtotal = max(candidates)

        print("[PURCHASE_OCR] picked total/ship/fee/subtotal=", total, ship, fee, item_subtotal)
        print("[PURCHASE_OCR] bulk widgets=", self.purchase_total_amount_edit, self.bulk_shipping_combo, self.bulk_fee_combo, self.bulk_item_subtotal_combo)

        self._populate_bulk_combo(self.bulk_shipping_combo, candidates, ship)
        self._populate_bulk_combo(self.bulk_fee_combo, candidates, fee)
        self._populate_bulk_combo(self.bulk_item_subtotal_combo, candidates, item_subtotal)

        self._recalc_bulk_total()

    def _col_index_by_header(self, label: str) -> int | None:
        for col in range(self.items_table.columnCount()):
            header_item = self.items_table.horizontalHeaderItem(col)
            if header_item and header_item.text() == label:
                return col
        return None

    def _split_with_remainder(self, total: int, n: int) -> list[int]:
        if n <= 0:
            return []
        base = total // n
        rem = total % n
        values = [base] * n
        for i in range(rem):
            values[i] += 1
        return values

    def _apply_bulk_allocation(self) -> None:
        self._apply_bulk_unit_prices()

    def _ensure_bulk_row_count(self) -> None:
        if not self._bulk_purchase_mode:
            return
        split_count = self.split_count_spin.value()
        if split_count <= 0:
            return
        current = self.items_table.rowCount()
        if current < split_count:
            for _ in range(split_count - current):
                self.items_table.insertRow(self.items_table.rowCount())
        elif current > split_count:
            for row in range(current - 1, split_count - 1, -1):
                self.items_table.removeRow(row)

    def _apply_bulk_unit_prices(self) -> None:
        if not self._bulk_purchase_mode:
            return
        if self._ui_applying:
            return
        if self._bulk_applying:
            return
        self._bulk_applying = True
        try:
            split_count = self.split_count_spin.value()
            if split_count <= 0:
                return
            total = self._to_int0(self.purchase_total_amount_edit.text())
            if total <= 0:
                return
            self._ensure_bulk_row_count()
            base = total // split_count
            rem = total % split_count
            self._ui_applying = True
            with QSignalBlocker(self.items_table), QSignalBlocker(self.purchase_total_amount_edit):
                for row in range(split_count):
                    self.items_table.setItem(row, 1, QTableWidgetItem("1"))
                    row_price = base + (1 if row < rem else 0)
                    self.items_table.setItem(row, 2, QTableWidgetItem(str(row_price)))
        finally:
            self._ui_applying = False
            self._bulk_applying = False

# === Items テーブルの列幅調整 ===
        from PySide6.QtWidgets import QHeaderView

        header = self.items_table.horizontalHeader()
        header.setStretchLastSection(False)

        # Name（広く）
        header.setSectionResizeMode(0, QHeaderView.Stretch)

        # Qty（最小限）
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)

        # Price（最小限）
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)

        header.setSectionResizeMode(3, QHeaderView.Stretch)   # Model
        header.setSectionResizeMode(4, QHeaderView.Stretch)   # Features

class SalesTab(QWidget):
    """
    Simplified Sales tab with candidate-aware fields and no item inputs.
    Ensures total_price and candidate fields map correctly from OCR data.
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._platforms = load_sales_platforms()
        self._last_ocr_raw: Dict[str, Any] | None = None
        self._last_ocr_normalized: Dict[str, Any] | None = None
        self._setup_ui_elements()
        self._setup_layout()
        self._connect_signals()
        self._refresh_sales_platform_candidates()

    # ---------- UI Helpers ----------
    def _create_candidate_row(self) -> tuple[QComboBox, QLineEdit, QWidget]:
        combo = QComboBox()
        combo.setEditable(False)

        line_edit = QLineEdit()
        line_edit.setReadOnly(True)
        line_edit.setVisible(False)  # ★ これを追加：右の入力欄をUIから消す

        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(6)
        row_layout.addWidget(combo, 2)
        row_layout.addWidget(line_edit, 1)
        return combo, line_edit, row_widget

    def _setup_ui_elements(self) -> None:
        # Config
        self.sales_row_spin = QSpinBox()
        self.sales_row_spin.setRange(0, 1_000_000)
        self.sales_row_spin.setValue(0)

        # Candidate fields
        self.s_date_candidate_combo, self.s_date_main_input, self.s_date_row = self._create_candidate_row()
        self.txn_id_candidate_combo, self.txn_id_main_input, self.txn_id_row = self._create_candidate_row()
        self.buyer_name_candidate_combo, self.buyer_name_main_input, self.buyer_name_row = self._create_candidate_row()
        self.buyer_address_candidate_combo, self.buyer_address_main_input, self.buyer_address_row = self._create_candidate_row()
        self.platform_candidate_combo, self.platform_main_input, self.platform_row = self._create_candidate_row()

        # Numeric fields with candidates
        self.s_price_input = QComboBox()
        self.s_price_input.setEditable(False)
        self.s_fee_input = QComboBox()
        self.s_fee_input.setEditable(False)
        self.s_shipping_input = QComboBox()
        self.s_shipping_input.setEditable(False)

        # Buttons
        self.btn_sales_ocr = QPushButton(get_text("ocr_import_btn"))
        self.append_btn = QPushButton(get_text("append_btn"))

        # Sales タブ：プルダウン＋直接入力（二刀流）
        self.s_date_candidate_combo.setEditable(True)
        self.txn_id_candidate_combo.setEditable(True)
        self.buyer_name_candidate_combo.setEditable(True)
        self.buyer_address_candidate_combo.setEditable(True)

        self.s_price_input.setEditable(True)
        self.s_fee_input.setEditable(True)
        self.s_shipping_input.setEditable(True)
        self.platform_candidate_combo.setEditable(False)

    def _setup_layout(self) -> None:
        main_layout = QVBoxLayout(self)

        # Config Section
        config_group = QGroupBox(get_text("config_group_title"))
        config_group.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        config_layout = QFormLayout(config_group)
        config_layout.addRow(get_text("row_no_label"), self.sales_row_spin)
        main_layout.addWidget(config_group)

        # OCR Button Row
        ocr_row = QHBoxLayout()
        ocr_row.addWidget(self.btn_sales_ocr)
        ocr_row.addStretch()
        main_layout.addLayout(ocr_row)

        # Shared Info Section
        shared_info_box = QGroupBox(get_text("sales_info_group_title"))
        shared_layout = QFormLayout(shared_info_box)
        shared_layout.addRow(get_text("date_label") + ":", self.s_date_row)
        shared_layout.addRow(get_text("txn_id_label") + ":", self.txn_id_row)
        shared_layout.addRow(get_text("buyer_name_label") + ":", self.buyer_name_row)
        shared_layout.addRow(get_text("buyer_address_label") + ":", self.buyer_address_row)
        shared_layout.addRow(get_text("platform_label") + ":", self.platform_row)
        shared_layout.addRow(get_text("total_price_label") + ":", self.s_price_input)
        shared_layout.addRow(get_text("fee_label") + ":", self.s_fee_input)
        shared_layout.addRow(get_text("shipping_label") + ":", self.s_shipping_input)
        main_layout.addWidget(shared_info_box, 1)

        # Append Button Row
        btn_row = QHBoxLayout()
        btn_row.addWidget(self.append_btn)
        main_layout.addLayout(btn_row)

    def _connect_signals(self) -> None:
        self.btn_sales_ocr.clicked.connect(self._on_ocr_import_clicked)
        self.append_btn.clicked.connect(self.on_append)
        # No platform change handler needed; dropdown-only.

    def _refresh_sales_platform_candidates(self) -> None:
        platforms = load_sales_platforms() or []
        cleaned = []
        for p in platforms:
            val = str(p).strip()
            if val:
                cleaned.append(val)
        self._platforms = cleaned

        combos = []
        for attr in ("sales_platform_combo", "platform_combo", "s_platform_input", "platform_candidate_combo"):
            combo = getattr(self, attr, None)
            if isinstance(combo, QComboBox):
                combos.append(combo)

        for combo in combos:
            current = combo.currentText()
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItem("")
                combo.addItems(cleaned)
                if current:
                    combo.setCurrentText(current)

    def reload_platforms(self) -> None:
        self._refresh_sales_platform_candidates()

    def _set_candidate_fields(self, combo: QComboBox, line_edit: QLineEdit, data: Dict[str, Any]) -> None:
        """Set candidate combo and line_edit using data in {"main": "...", "candidates": [...]} format."""
        main_val = ""
        candidates: list[str] = []

        if isinstance(data, dict):
            main_val = str(data.get("main") or "")
            raw_cands = data.get("candidates") or []
            if isinstance(raw_cands, (list, tuple, set)):
                candidates = [str(c) for c in raw_cands if c is not None]
        elif data not in (None, ""):
            main_val = str(data)
            candidates = [main_val]

        combo.blockSignals(True)
        combo.clear()
        if candidates:
            for cand in candidates:
                combo.addItem(str(cand))
        else:
            combo.addItem("")

        line_edit.setText(main_val)
        if main_val:
            idx = combo.findText(main_val)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    def _collect_date_candidates(self, data: Dict[str, Any]) -> list[str]:
        def from_field(value: Any) -> list[str]:
            if isinstance(value, dict):
                raw = []
                main_val = value.get("main")
                if main_val not in (None, ""):
                    raw.append(str(main_val))
                candidates = value.get("candidates") or []
                if isinstance(candidates, (list, tuple, set)):
                    raw.extend([str(c) for c in candidates if c not in (None, "")])
                return raw
            if value not in (None, ""):
                return [str(value)]
            return []

        candidates: list[str] = []
        for key in ("date", "issue_date", "order_date", "transaction_date"):
            candidates += from_field(data.get(key))

        raw_text = data.get("raw_text") or data.get("text") or data.get("raw")
        if not raw_text and isinstance(getattr(self, "_last_ocr_raw", None), dict):
            raw_text = (
                self._last_ocr_raw.get("raw_text")
                or self._last_ocr_raw.get("text")
                or self._last_ocr_raw.get("raw")
            )
        if isinstance(raw_text, str):
            candidates += extract_date_candidates(raw_text)

        normalized = [normalize_date_str(c) for c in candidates if c not in (None, "")]
        unique = _dedupe_preserve(normalized)
        return _sort_dates_desc(unique)

    def _apply_date_candidates(
        self,
        combo: QComboBox,
        candidates: list[str],
        preferred: str | None = None,
    ) -> None:
        preferred_norm = normalize_date_str(preferred or "")
        with QSignalBlocker(combo):
            combo.clear()
            combo.addItems(candidates or [""])
            if preferred_norm:
                idx = combo.findText(preferred_norm)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
                elif candidates:
                    combo.setCurrentIndex(0)
            elif candidates:
                combo.setCurrentIndex(0)

    def _on_ocr_import_clicked(self):
        file_path, _ = QFileDialog.getOpenFileName(self, get_text("ocr_import_btn"), "", "Images (*.png *.jpg *.jpeg *.pdf)")
        if not file_path:
            return

        try:
            data = run_sales_ocr(file_path)
            self._last_ocr_raw = json.loads(json.dumps(data, ensure_ascii=False))
        except Exception as e:
            QMessageBox.critical(self, "OCR Error", f"OCR failed: {e}")
            return

        self._set_sales_ui_values(data)

    def _set_sales_ui_values(self, data: Dict[str, Any]) -> None:
        print("DEBUG SalesTab._set_sales_ui_values data keys:", list(data.keys()))
        print(f"DEBUG: Sales Data Keys: {list(data.keys())}")
        print(f"DEBUG: Sales Data: {data}")

        date_candidates = self._collect_date_candidates(data)
        self._set_candidate_fields(self.s_date_candidate_combo, self.s_date_main_input, data.get("date", {}))
        self._apply_date_candidates(self.s_date_candidate_combo, date_candidates, self.s_date_candidate_combo.currentText())
        self._set_candidate_fields(self.txn_id_candidate_combo, self.txn_id_main_input, data.get("transaction_id", {}))
        self._set_candidate_fields(self.buyer_name_candidate_combo, self.buyer_name_main_input, data.get("buyer_name", {}))
        self._set_candidate_fields(self.buyer_address_candidate_combo, self.buyer_address_main_input, data.get("buyer_address", {}))

        def _set_numeric_combo(combo: QComboBox, field: Dict[str, Any], label: str) -> None:
            print(f"DEBUG: Setting {label} with value={field}")
            main_val = ""
            candidates: list[Any] = []
            if isinstance(field, dict):
                main_val = field.get("main", "")
                candidates = field.get("candidates") or []
            values = [str(main_val)] + [str(c) for c in candidates if str(c) != str(main_val)]
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(values)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)

        _set_numeric_combo(self.s_price_input, data.get("total_price", {}), "total_price")
        _set_numeric_combo(self.s_fee_input, data.get("fee", {}), "fee")
        _set_numeric_combo(self.s_shipping_input, data.get("shipping", {}), "shipping")

        self._last_ocr_normalized = {
            "date": self.s_date_candidate_combo.currentText() or self.s_date_main_input.text(),
            "transaction_id": self.txn_id_candidate_combo.currentText() or self.txn_id_main_input.text(),
            "buyer_name": self.buyer_name_candidate_combo.currentText() or self.buyer_name_main_input.text(),
            "buyer_address": self.buyer_address_candidate_combo.currentText() or self.buyer_address_main_input.text(),
            "platform": self.platform_candidate_combo.currentText(),
            "total_price": self.s_price_input.currentText(),
            "fee": self.s_fee_input.currentText(),
            "shipping": self.s_shipping_input.currentText(),
        }

    def _collect_sales_data_from_ui(self) -> Dict[str, Any]:
        """Collect current UI values into a flat dict for sheet append."""
        def get_candidate_value(combo: QComboBox, line_edit: QLineEdit) -> str:
            return combo.currentText() or line_edit.text()

        def safe_int(value: Any) -> int:
            try:
                return int(value)
            except Exception:
                return 0

        return {
            "spreadsheet_id": env.get_spreadsheet_id(),
            "row_no": self.sales_row_spin.value(),
            "date": get_candidate_value(self.s_date_candidate_combo, self.s_date_main_input),
            "txn_id": get_candidate_value(self.txn_id_candidate_combo, self.txn_id_main_input),
            "buyer_name": get_candidate_value(self.buyer_name_candidate_combo, self.buyer_name_main_input),
            "buyer_address": get_candidate_value(self.buyer_address_candidate_combo, self.buyer_address_main_input),
            "platform": get_candidate_value(self.platform_candidate_combo, self.platform_main_input),
            "total_price": safe_int(self.s_price_input.currentText()),
            "fee": safe_int(self.s_fee_input.currentText()),
            "shipping": safe_int(self.s_shipping_input.currentText()),
        }

    def on_append(self):
        shared, items = self.read_form()
        rows = build_sales_rows(shared, items)
        sheet_id = env.get_spreadsheet_id()

        if not sheet_id:
            QMessageBox.warning(self, "Error", "Please provide a Spreadsheet ID.")
            return

        try:
            if shared.row_no and shared.row_no > 0:
                # Adjust because the sheet writer uses a header row internally.
                row_no = max(1, int(shared.row_no) - 1)
                sheets.upsert_rows_at(sheet_id, row_no, rows)
            else:
                sheets.append_rows(sheet_id, rows)

            QMessageBox.information(self, "Success", "Rows appended to Google Sheet.")
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))


    def read_form(self) -> Tuple[SalesShared, List[SalesItem]]:
        """Read values from the UI and convert to SalesShared and SalesItem list (single row)."""
        def safe_int(value: Any) -> int:
            try:
                return int(value)
            except Exception:
                return 0

        def get_candidate_value(combo: QComboBox, line_edit: QLineEdit) -> str:
            return combo.currentText() or line_edit.text()

        def get_int_from_combo(combo: QComboBox) -> int:
            text = combo.currentText()
            try:
                return int(text) if text else 0
            except Exception:
                return 0

        shared = SalesShared(
            date=get_candidate_value(self.s_date_candidate_combo, self.s_date_main_input),
            buyer_name=get_candidate_value(self.buyer_name_candidate_combo, self.buyer_name_main_input),
            buyer_address=get_candidate_value(self.buyer_address_candidate_combo, self.buyer_address_main_input),
            platform=get_candidate_value(self.platform_candidate_combo, self.platform_main_input),
            # ★ ここを QComboBox 用に修正
            price=get_int_from_combo(self.s_price_input),
            fee=get_int_from_combo(self.s_fee_input),
            shipping=get_int_from_combo(self.s_shipping_input),
            txn_id=get_candidate_value(self.txn_id_candidate_combo, self.txn_id_main_input),
            row_no=self.sales_row_spin.value()
        )

        items = [SalesItem("", 1, shared.price, "", "")]
        return shared, items


    def on_append(self):
        shared, items = self.read_form()
        rows = build_sales_rows(shared, items)
        sheet_id = env.get_spreadsheet_id()

        if not sheet_id:
            QMessageBox.warning(self, "Error", "Please provide a Spreadsheet ID.")
            return

        try:
            if shared.row_no and shared.row_no > 0:
                sheets.upsert_rows_at(sheet_id, shared.row_no, rows)
            else:
                sheets.append_rows(sheet_id, rows)
            QMessageBox.information(self, "Success", "Rows appended to Google Sheet.")
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Kobutsu Ledger v2")
        self.resize(1000, 800)

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        self.purchase_tab = PurchaseTab()
        self.sales_tab = SalesTab()
        self.settings_tab = SettingsTab(self)
        self.dictionary_tab = DictionaryTab(self)
        self.partners_tab = PartnersTab(self)
        self.partners_tab.partners_updated.connect(
            self.purchase_tab.reload_partners
        )
        self.partners_tab.partners_updated.connect(
            self.sales_tab.reload_platforms
        )

        self.tabs.addTab(self.purchase_tab, get_text("purchase_tab_title"))
        self.tabs.addTab(self.sales_tab, get_text("sales_tab_title"))
        self.tabs.addTab(self.settings_tab, get_text("settings_tab_title"))
        self.tabs.addTab(self.dictionary_tab, get_text("dictionary_tab_title"))
        self.tabs.addTab(self.partners_tab, get_text("partners_tab_title"))

    def _write_debug_report(self) -> str:
        root = Path(__file__).resolve().parents[1]
        report_path = root / "debug_report.json"

        def read_json(path: Path) -> Dict[str, Any]:
            if not path.exists():
                return {"missing": True}
            try:
                return json.loads(path.read_text(encoding="utf-8-sig"))
            except Exception as exc:
                return {"error": str(exc)}

        def mask_key(value: str) -> str:
            if not value:
                return ""
            tail = value[-4:] if len(value) >= 4 else value
            return "*" * max(0, len(value) - len(tail)) + tail

        try:
            env_data = {
                "cwd": str(Path.cwd()),
                "script_path": sys.argv[0],
                "python_version": sys.version,
                "platform": platform.platform(),
                "timestamp": datetime.utcnow().isoformat(),
            }

            settings_path = root / "config" / "app_settings.json"
            settings_data = read_json(settings_path)
            if "openai_api_key" in settings_data:
                settings_data["openai_api_key"] = mask_key(str(settings_data.get("openai_api_key", "")))

            partners_data = read_json(root / "config" / "partners.json")
            i18n_data = read_json(root / "config" / "i18n.json")

            active_tab = self.tabs.tabText(self.tabs.currentIndex())

            purchase_state = {
                "date": self.purchase_tab.date_edit.currentText(),
                "supplier_name": self.purchase_tab.supplier_combo.currentText() or self.purchase_tab.supplier_name_edit.text(),
                "supplier_address": self.purchase_tab.supplier_address_edit.text(),
                "permit_number": self.purchase_tab.license_no_combo.currentText(),
                "supplier_attr": self.purchase_tab.partner_type_combo.currentText(),
                "fee": self.purchase_tab.purchase_fee_edit.text(),
                "shipping": self.purchase_tab.purchase_shipping_edit.text(),
                "split_count": self.purchase_tab.split_count_spin.value(),
                "items": [
                    {
                        "name": self.purchase_tab._get_item_text(row, 0),
                        "qty": self.purchase_tab._get_item_text(row, 1),
                        "price": self.purchase_tab._get_item_text(row, 2),
                        "model": self.purchase_tab._get_item_text(row, 3),
                        "features": self.purchase_tab._get_item_text(row, 4),
                    }
                    for row in range(self.purchase_tab.items_table.rowCount())
                ],
                "normalized_date": normalize_date_str(self.purchase_tab.date_edit.currentText()),
            }

            sales_state = {
                "row_no": self.sales_tab.sales_row_spin.value(),
                "date": self.sales_tab.s_date_candidate_combo.currentText() or self.sales_tab.s_date_main_input.text(),
                "transaction_id": self.sales_tab.txn_id_candidate_combo.currentText() or self.sales_tab.txn_id_main_input.text(),
                "buyer_name": self.sales_tab.buyer_name_candidate_combo.currentText() or self.sales_tab.buyer_name_main_input.text(),
                "buyer_address": self.sales_tab.buyer_address_candidate_combo.currentText() or self.sales_tab.buyer_address_main_input.text(),
                "platform": self.sales_tab.platform_candidate_combo.currentText(),
                "total_price": self.sales_tab.s_price_input.currentText(),
                "fee": self.sales_tab.s_fee_input.currentText(),
                "shipping": self.sales_tab.s_shipping_input.currentText(),
                "normalized_date": normalize_date_str(
                    self.sales_tab.s_date_candidate_combo.currentText()
                    or self.sales_tab.s_date_main_input.text()
                ),
            }

            settings_state = {
                "spreadsheet_id": self.settings_tab.sheet_id_edit.text(),
                "service_account_json_path": self.settings_tab.sa_path_edit.text(),
                "openai_api_key": mask_key(self.settings_tab.api_key_edit.text()),
            }

            ocr_state = {
                "purchase_last_raw": self.purchase_tab._last_ocr_raw,
                "purchase_last_normalized": self.purchase_tab._last_ocr_normalized,
                "sales_last_raw": self.sales_tab._last_ocr_raw,
                "sales_last_normalized": self.sales_tab._last_ocr_normalized,
            }

            report = {
                "environment": env_data,
                "config": {
                    "app_settings": settings_data,
                    "partners": partners_data,
                    "i18n": i18n_data,
                },
                "ui_state": {
                    "active_tab": active_tab,
                    "purchase": purchase_state,
                    "sales": sales_state,
                    "settings": settings_state,
                },
                "ocr_state": ocr_state,
            }
        except Exception:
            report = {
                "error": traceback.format_exc(),
            }

        report_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8-sig",
        )
        return str(report_path)
