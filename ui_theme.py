# -*- coding: utf-8 -*-
"""PC-CONTROLR — تنسيقات الواجهة ومساعدات الإعدادات المشتركة."""

from __future__ import annotations

import json
import os
import sys

# تنسيق عام للنافذتين (يدعم الواجهة العربية RTL)
STYLESHEET = """
QWidget { font-size: 13px; }
QLabel#hint { color: #6b7785; font-size: 12px; }
QGroupBox {
    font-weight: bold;
    border: 1px solid #cfd8e3;
    border-radius: 8px;
    margin-top: 12px;
    padding-top: 16px;
}
QGroupBox::title { subcontrol-origin: margin; right: 14px; padding: 0 6px; }
QPushButton {
    padding: 6px 14px;
    border-radius: 6px;
    background: #eef2f7;
    border: 1px solid #c7d0da;
}
QPushButton:hover { background: #e2e9f2; }
QPushButton:pressed { background: #d4dde9; }
QPushButton:disabled { color: #9aa5b1; background: #f4f6f9; }
QPushButton#primary { background: #2f6fed; color: white; border-color: #2f6fed; font-weight: bold; }
QPushButton#primary:hover { background: #255cd4; }
QPushButton#danger { background: #fdecea; border-color: #f0b7b2; color: #a4271d; }
QPushButton#danger:hover { background: #fadbd8; }
QLineEdit, QSpinBox {
    padding: 5px 8px;
    border: 1px solid #c7d0da;
    border-radius: 6px;
    background: white;
}
QCheckBox { spacing: 6px; }
QPlainTextEdit {
    border: 1px solid #c7d0da;
    border-radius: 6px;
    background: #fbfcfe;
    font-family: Consolas, "Courier New", monospace;
    font-size: 12px;
}
QTableWidget {
    border: 1px solid #c7d0da;
    border-radius: 6px;
    gridline-color: #e6ebf1;
    background: white;
}
QHeaderView::section {
    background: #f2f5f9;
    padding: 6px;
    border: none;
    border-bottom: 1px solid #d7dee7;
    border-left: 1px solid #e6ebf1;
    font-weight: bold;
}
QLabel#status { font-size: 14px; font-weight: bold; padding: 4px 2px; }
QLabel#header { font-size: 16px; font-weight: bold; }
"""


def app_dir() -> str:
    """مجلد ملف البرنامج (مجلد الـ EXE عند التجميع، أو مجلد الكود عند التشغيل من المصدر)."""
    if getattr(sys, "frozen", False):  # عُدِّل بواسطة PyInstaller
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def settings_path(name: str) -> str:
    return os.path.join(app_dir(), name)


def load_settings(name: str) -> dict:
    try:
        with open(settings_path(name), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(name: str, data: dict) -> bool:
    try:
        with open(settings_path(name), "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        return True
    except OSError:
        return False
