# -*- coding: utf-8 -*-
"""
PC-CONTROLR — تطبيق التحكم بجهاز كمبيوتر آخر عبر الإنترنت
============================================================
(تحميل EXE جاهز من GitHub Releases — بدون أي إعداد)

على الجهازين شغّل نفس الملف واختر الدور:
  🖥️  جهاز يُتحكم به  — يعرض رمز 6 أرقام ويستقبل الأوامر (اتركه مفتوحاً)
  🖱️  جهاز التحكم      — ادخل الرمز مرة واحدة ويصبح الاتصال دائماً

يعمل من أي دولة وشبكة: اتصال خروج فقط لخوادم MQTT عامة —
لا فتح منافذ، لا توجيه راوتر، لا برامج إضافية.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import json
import locale
import math
import os
import platform
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback

# ═══════════════════════════════════════════════════════════════════════
#  أوضاع خاصة بلا واجهة (تعمل قبل تحميل أي مكتبات رسومية)
#  الحارس: يعيد تشغيل التطبيق إن أُغلق قسراً — لسرقة الجهاز مثلاً
# ═══════════════════════════════════════════════════════════════════════
EXIT_REQ = os.path.join(tempfile.gettempdir(), "PC-CONTROLR-exit.req")
WATCHDOG_MUTEX = "Local\\PC-CONTROLR-Watchdog"
INSTANCE_MUTEX = "Local\\PC-CONTROLR-Instance"


def _watchdog_main() -> int:
    """حارس صامت: إن مات التطبيق يُعيد تشغيله خلال3 ثوانٍ."""
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return 0                        # غير مبني أو غير ويندوز: لا حارس
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW(None, False, WATCHDOG_MUTEX)
        if k32.GetLastError() == 183:
            return 0                    # حارس آخر يعمل أصلاً
        exe = os.path.abspath(sys.executable)
        kw: dict = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        while True:
            if os.path.exists(EXIT_REQ):  # إغلاق شرعي (بكلمة مرور)
                try:
                    os.remove(EXIT_REQ)
                except OSError:
                    pass
                return 0
            alive = False
            try:
                h = k32.OpenMutexW(0x00100000, False, INSTANCE_MUTEX)
                if h:
                    k32.CloseHandle(h)
                    alive = True
            except Exception:
                alive = False
            if not alive:
                try:
                    subprocess.Popen([exe], **kw)
                except OSError:
                    pass
            time.sleep(3)
    except Exception:
        return 0


def _uninstall_mode() -> int:
    """يشغَّل عند إلغاء التثبيت: يوقف التطبيق والحارس نهائياً."""
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return 0
    try:
        with open(EXIT_REQ, "w", encoding="utf-8"):
            pass                        # أخبر الحارس: لا تُعيد تشغيل شيء
    except OSError:
        pass
    time.sleep(4)                       # للحارس أن يرى العلم ويخرج
    try:
        kw: dict = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        subprocess.run(["taskkill", "/F", "/IM", "PC-CONTROLR.exe"],
                       timeout=15, **kw)
    except Exception:
        pass
    return 0


if "--watchdog" in sys.argv:
    sys.exit(_watchdog_main())
if "--uninstall" in sys.argv:
    sys.exit(_uninstall_mode())

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, QPropertyAnimation
from PySide6.QtGui import (QColor, QFont, QIcon, QPainter, QPen,
                           QPixmap, QRadialGradient)
from PySide6.QtWidgets import (
    QApplication, QComboBox, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
    QMessageBox, QPushButton, QSpinBox, QStackedWidget, QSystemTrayIcon,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

import protocol
from protocol import describe_error, format_code, new_code
from updater import APP_VERSION

IS_WINDOWS = platform.system() == "Windows"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
SETTINGS_NAME = "PC-CONTROLR-settings.json"

PROTECTED_IMAGES = {
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
    "services.exe", "lsass.exe", "lsm.exe", "svchost.exe", "dwm.exe",
    "fontdrvhost.exe", "sihost.exe", "taskhostw.exe", "runtimebroker.exe",
    "shellexperiencehost.exe", "startmenuexperiencehost.exe", "searchhost.exe",
    "searchindexer.exe", "textinputhost.exe", "lockapp.exe", "explorer.exe",
    "audiodg.exe", "spoolsv.exe", "msmpeng.exe", "securityhealthservice.exe",
    "systemsettings.exe", "memcompression", "idle", "system idle process",
    # مكوّنات نظام إضافية لا يجوز إطفاؤها أبداً
    "userinit.exe", "logonui.exe", "ctfmon.exe", "consent.exe",
    "shellappbroker.exe", "appmgmt.exe", "msedgewebview2.exe",
    "systemsettingsbroker.exe", "startmenuexperiencehost.exe",
}


def _exe_names_from_command(cmd: str) -> set[str]:
    """استخراج أسماء ملفات .exe من سطر أمر (قيم مفاتيح Run في التسجيل)."""
    names: set[str] = set()
    text = str(cmd or "")
    for match in re.finditer(r'"([^"]+\.exe)"|(\S+\.exe)', text, re.IGNORECASE):
        path = match.group(1) or match.group(2)
        names.add(os.path.basename(path.replace("\\", "/")).lower())
    return names


_STARTUP_CACHE: tuple[float, set[str]] | None = None


def _startup_images() -> set[str]:
    """أسماء تطبيقات بدء التشغيل (Run + مجلد Startup) — محمية دائماً
    كي لا تُطفأ بالغلط عند «إغلاق كل التطبيقات» أو الإغلاق المحدد."""
    global _STARTUP_CACHE
    now = time.time()
    if _STARTUP_CACHE is not None and now - _STARTUP_CACHE[0] < 60:
        return _STARTUP_CACHE[1]
    names: set[str] = set()
    if IS_WINDOWS:
        try:
            import winreg
            roots = [
                (winreg.HKEY_CURRENT_USER,
                 r"Software\Microsoft\Windows\CurrentVersion\Run"),
                (winreg.HKEY_CURRENT_USER,
                 r"Software\Microsoft\Windows\CurrentVersion\RunOnce"),
                (winreg.HKEY_LOCAL_MACHINE,
                 r"Software\Microsoft\Windows\CurrentVersion\Run"),
                (winreg.HKEY_LOCAL_MACHINE,
                 r"Software\Microsoft\Windows\CurrentVersion\RunOnce"),
                (winreg.HKEY_LOCAL_MACHINE,
                 r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"),
            ]
            for hive, path in roots:
                try:
                    with winreg.OpenKey(hive, path) as key:
                        for i in range(64):
                            try:
                                _n, value, _t = winreg.EnumValue(key, i)
                            except OSError:
                                break
                            names |= _exe_names_from_command(str(value))
                except OSError:
                    continue
        except Exception:
            pass
        # مجلدات بدء التشغيل (اختصارات) — نستخرج هدف الاختصار أيضاً
        for folder in (
            os.path.join(os.environ.get("APPDATA", ""),
                         r"Microsoft\Windows\Start Menu\Programs\Startup"),
            os.path.join(os.environ.get("PROGRAMDATA", ""),
                         r"Microsoft\Windows\Start Menu\Programs\Startup"),
        ):
            try:
                entries = os.listdir(folder)
            except OSError:
                continue
            for fn in entries:
                low = fn.lower()
                if low.endswith(".exe"):
                    names.add(low)
                elif low.endswith(".lnk"):
                    names.add(low)
                    try:
                        with open(os.path.join(folder, fn), "rb") as fh:
                            raw = fh.read()
                        for offset in (0, 1):
                            text = raw[offset:].decode("utf-16-le",
                                                       errors="ignore")
                            for m in re.finditer(
                                    r"[A-Za-z]:\\[^\"\x00]*?\.exe", text,
                                    re.IGNORECASE):
                                names.add(os.path.basename(
                                    m.group(0)).lower())
                    except OSError:
                        pass
    _STARTUP_CACHE = (now, names)
    return names


def protected_images() -> set[str]:
    """كل ما لا يُغلق: صور ويندوز الأساسية + تطبيقات بدء التشغيل."""
    return PROTECTED_IMAGES | _startup_images()

STYLESHEET = """
/* ══════════════════════════════════════════════════════════
   Nexus — هوية جديدة كلياً: رمادي فحمي + زمردي، شريط جانبي،
   بطاقات مسطّحة، بلاطات إجراء بإطار ملوّن، بلا تدرّجات قديمة
   ══════════════════════════════════════════════════════════ */
QWidget { color: #dfe4ec; font-size: 14px; }
QWidget#mainWindow { background: #0a0a10; }

/* ── الشريط الجانبي ── */
QWidget#sidebar {
    background: #07070a;
    border-right: 1px solid #22222c;
}
QLabel#brandName { font-size: 15px; font-weight: 800; color: #ffffff; }
QLabel#brandSub { font-size: 11px; color: #6b7280; }
QLabel#sideSep { background: #22222c; min-height: 1px; max-height: 1px; }
QLabel#sideFoot { color: #4b5563; font-size: 11px; }

QPushButton#nav {
    text-align: right; padding: 11px 14px; border-radius: 9px;
    background: transparent; border: 1px solid transparent;
    color: #9aa3b2; font-size: 14px; font-weight: 600;
}
QPushButton#nav:hover { background: #15151d; color: #e8ebf2; }
QPushButton#nav:checked {
    background: #1b1533; color: #a78bfa;
    border: 1px solid #322856; font-weight: 800;
}
QPushButton#sideMini {
    text-align: right; padding: 8px 13px; border-radius: 8px;
    background: transparent; border: 1px solid transparent;
    color: #7d8596; font-size: 13px; font-weight: 600;
}
QPushButton#sideMini:hover { background: #15151d; color: #e8ebf2; }
QPushButton#sideQuit {
    text-align: right; padding: 8px 13px; border-radius: 8px;
    background: transparent; border: 1px solid transparent;
    color: #f87171; font-size: 13px; font-weight: 700;
}
QPushButton#sideQuit:hover { background: #221416; border-color: #3d1f24; }

/* ── عناوين الصفحات ── */
QLabel#pageTitle { font-size: 24px; font-weight: 800; color: #ffffff; }
QLabel#accentBar {
    background: #8b5cf6; border-radius: 2px;
    min-height: 4px; max-height: 4px; min-width: 56px; max-width: 56px;
}
QLabel#hint { color: #7d8596; font-size: 13px; }
QLabel#line { color: #7d8596; font-size: 13px; }
QLabel#status {
    font-size: 14px; font-weight: 700; padding: 9px 14px;
    background: #131319; border: 1px solid #22222c; border-radius: 10px;
}
QLabel#code {
    font-size: 46px; font-weight: 800;
    font-family: Consolas, 'Courier New', monospace;
    background: #08080c; border: 2px solid #8b5cf6;
    border-radius: 14px; padding: 18px; color: #a78bfa;
    selection-background-color: #8b5cf6; selection-color: #ffffff;
}

/* ── البطاقات المسطّحة ── */
QGroupBox {
    background: #131319; border: 1px solid #22222c; border-radius: 12px;
    margin-top: 16px; padding-top: 20px;
    font-weight: 700; font-size: 13px; color: #8b93a3;
}
QGroupBox::title {
    subcontrol-origin: margin; right: 14px; padding: 0 8px;
    background: transparent; color: #8b93a3;
}

/* ── الأزرار العامة (مسطّحة) ── */
QPushButton {
    padding: 7px 14px; border-radius: 9px; font-weight: 600;
    background: #16161e; color: #dfe4ec; border: 1px solid #2a2a38;
}
QPushButton:hover { background: #1e1e28; border-color: #3a3a52; }
QPushButton:pressed { background: #101016; }
QPushButton:disabled {
    background: #101016; color: #4b5563; border: 1px solid #1e2127;
}
QPushButton#big {
    font-size: 16px; font-weight: 800; padding: 18px;
    min-height: 60px; border: none;
}

/* ── بلاطات الإجراءات: إطار ملوّن عند المرور (نمط جديد كلياً) ── */
QPushButton#circLock, QPushButton#circPower, QPushButton#circRestart {
    min-width: 72px; max-width: 72px;
    min-height: 72px; max-height: 72px;
    border-radius: 36px; font-size: 27px; padding: 0;
    background: #131319; color: #e8ebf2;
    border: 2px solid #2a2a38;
}
QLabel#tileCap { color: #8b93a3; font-size: 12px; font-weight: 700; }
QPushButton#circLock:hover {
    border-color: #3b82f6; background: #121623; color: #60a5fa;
}
QPushButton#circPower:hover {
    border-color: #f87171; background: #1a1424; color: #fca5a5;
}
QPushButton#circRestart:hover {
    border-color: #8b5cf6; background: #17142a; color: #a78bfa;
}
QPushButton#circLock:disabled, QPushButton#circPower:disabled,
QPushButton#circRestart:disabled {
    background: #101016; color: #4b5563; border: 1px solid #1e2127;
}
QPushButton#circLock:pressed, QPushButton#circPower:pressed,
QPushButton#circRestart:pressed {
    background: #221b3d; border-color: #8b5cf6;
}

/* زر إغلاق كل التطبيقات — عريض بنفسجي */
QPushButton#btnApps {
    background: #7c3aed; color: white; border: none;
    font-weight: 800; border-radius: 12px; font-size: 15px;
    padding: 10px 18px;
}
QPushButton#btnApps:hover { background: #8b5cf6; }
QPushButton#btnApps:pressed { background: #6d28d9; }
QPushButton#btnApps:disabled {
    background: #1b1533; color: #6b5aa0; border: none;
}

/* تفاعل ضغط للتنقّل الجانبي */
QPushButton#nav:pressed { background: #221b3d; color: #a78bfa; }
QPushButton#sideMini:pressed, QPushButton#sideQuit:pressed {
    background: #1b1b26;
}

QPushButton#btnRefresh, QPushButton#primary {
    background: #8b5cf6; color: #ffffff; border: none; font-weight: 800;
    border-radius: 16px;
}
QPushButton#btnRefresh:hover, QPushButton#primary:hover { background: #a78bfa; }
QPushButton#btnRefresh:pressed, QPushButton#primary:pressed { background: #6d28d9; }
QPushButton#btnRefresh:disabled, QPushButton#primary:disabled {
    background: #1b1533; color: #6b5aa0; border: none;
}
QPushButton#btnKill {
    background: #e11d48; color: white; border: none; font-weight: 800;
}
QPushButton#btnKill:hover { background: #f43f5e; }
QPushButton#btnKill:pressed { background: #be123c; }
QPushButton#btnKill:disabled { background: #2a151c; color: #6b3a45; border: none; }
QPushButton#btnCancel {
    background: #242830; color: #cbd5e1; border: 1px solid #33334a;
    font-size: 13px; padding: 6px 13px;
}
QPushButton#btnCancel:hover { background: #2c313b; }
QPushButton#btnCancel:disabled { background: #101016; color: #4b5563; border: none; }
QPushButton#btnGhost { background: transparent; border: 1px solid transparent; }
QPushButton#btnGhost:hover { background: #15151d; border-color: #2a2a38; }
QPushButton#danger {
    background: #1d1215; color: #fca5a5;
    border: 1px solid #4c2229; font-weight: 800;
}
QPushButton#danger:hover { background: #2a171b; border-color: #7f2d3a; }

QPushButton#roleAgent, QPushButton#roleCtrl {
    font-size: 17px; font-weight: 800; padding: 28px; min-height: 74px;
    color: #e8ebf2; border-radius: 14px;
    background: #131319; border: 2px solid #2a2a38;
}
QPushButton#roleAgent:hover { border-color: #8b5cf6; background: #1b1533; }
QPushButton#roleCtrl:hover { border-color: #38bdf8; background: #101c26; }

/* ── الحقول ── */
QLineEdit, QSpinBox, QComboBox {
    padding: 9px 12px; border: 1.5px solid #2a2a38; border-radius: 10px;
    background: #08080c; color: #e8ebf2; min-height: 22px;
    selection-background-color: #8b5cf6; selection-color: #ffffff;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus { border-color: #8b5cf6; }
QComboBox::drop-down { border: none; width: 26px; }
QComboBox QAbstractItemView {
    background: #131319; color: #dfe4ec; border: 1px solid #2a2a38;
    selection-background-color: #8b5cf6; selection-color: #ffffff;
    outline: none; border-radius: 8px;
}
QSpinBox::up-button, QSpinBox::down-button {
    width: 18px; background: #16161e; border: none; border-radius: 5px;
}

/* ── الجدول ── */
QTableWidget {
    border: 1px solid #22222c; border-radius: 12px;
    gridline-color: #16161e; background: #08080c; color: #dfe4ec;
    alternate-background-color: #101016;
}
QTableWidget::item { padding: 6px 8px; }
QTableWidget::item:selected { background: #7c3aed; color: white; }
QHeaderView::section {
    background: #131319; color: #8b93a3; padding: 9px; border: none;
    border-bottom: 2px solid #8b5cf6; font-weight: 700;
}

/* ── طبقة القفل الرمادية ── */
QWidget#lockOverlay { background: #26282d; }
QLabel#lockMsg {
    font-size: 30px; font-weight: 800; color: #ffffff;
    background: transparent;
}
QLabel#lockSub {
    font-size: 15px; color: #b8bcc6; background: transparent;
}
QLabel#lockErr {
    font-size: 15px; font-weight: 700; color: #f87171;
    background: transparent;
}

/* ── مؤشر التحديث العائم ── */
QWidget#updateOverlay {
    background: #131319; border: 1px solid #2a2a38; border-radius: 12px;
}

/* ── النوافذ والقوائم ── */
QDialog, QMessageBox { background: #131319; color: #dfe4ec; }
QMessageBox QLabel { color: #dfe4ec; background: transparent; }
QToolTip {
    background: #16161e; color: #dfe4ec; border: 1px solid #33334a;
    padding: 6px 10px; border-radius: 7px; font-size: 13px;
}
QMenu {
    background: #131319; color: #dfe4ec; border: 1px solid #2a2a38;
    padding: 6px; border-radius: 10px;
}
QMenu::item { padding: 8px 28px 8px 16px; border-radius: 7px; margin: 2px 5px; }
QMenu::item:selected { background: #8b5cf6; color: #ffffff; font-weight: 700; }
QMenu::separator { background: #22222c; height: 1px; margin: 5px 8px; }

/* ── أشرطة التمرير ── */
QScrollBar:vertical { background: #08080c; width: 11px; border: none; }
QScrollBar::handle:vertical {
    background: #2a2a38; border-radius: 5px; min-height: 30px;
}
QScrollBar::handle:vertical:hover { background: #8b5cf6; }
QScrollBar:horizontal { background: #08080c; height: 11px; border: none; }
QScrollBar::handle:horizontal {
    background: #2a2a38; border-radius: 5px; min-width: 30px;
}
QScrollBar::handle:horizontal:hover { background: #8b5cf6; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""


# ═══════════════════════════════════════════════════════════════════════
#  الإعدادات
# ═══════════════════════════════════════════════════════════════════════
SETTINGS: dict = {}


def app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


_SETTINGS_PATH: str | None = None


def settings_path() -> str:
    """المسار ثابت دائماً في مجلد بيانات المستخدم (LOCALAPPDATA) — لا
    يتأثر بمجلد التثبيت أو التحديث، فيبقى الارتباط وكلمة المرور للإطلاق."""
    global _SETTINGS_PATH
    if _SETTINGS_PATH:
        return _SETTINGS_PATH
    if not getattr(sys, "frozen", False):
        _SETTINGS_PATH = os.path.join(app_dir(), SETTINGS_NAME)   # تطوير
        return _SETTINGS_PATH
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "PC-CONTROLR")
    try:
        os.makedirs(folder, exist_ok=True)
        _SETTINGS_PATH = os.path.join(folder, SETTINGS_NAME)
    except OSError:
        _SETTINGS_PATH = os.path.join(app_dir(), SETTINGS_NAME)
    # ترحيل الملف القديم (بجانب البرنامج) حتى لا يضيع الارتباط
    legacy = os.path.join(app_dir(), SETTINGS_NAME)
    if not os.path.exists(_SETTINGS_PATH) and os.path.exists(legacy):
        try:
            shutil.copy2(legacy, _SETTINGS_PATH)
        except OSError:
            pass
    return _SETTINGS_PATH


def load_settings() -> dict:
    global SETTINGS
    SETTINGS = {}
    for candidate in (settings_path(),
                      os.path.join(app_dir(), SETTINGS_NAME),
                      os.path.join(os.environ.get("LOCALAPPDATA")
                                   or os.path.expanduser("~"),
                                   "PC-CONTROLR", SETTINGS_NAME)):
        try:
            with open(candidate, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and data:
                SETTINGS = data
                _mark_settings_path(candidate)
                break
        except (OSError, ValueError):
            continue
    # إزالة أجهزة الإصدار القديم (لم تعد صالحة)
    devices = SETTINGS.get("devices")
    if isinstance(devices, list):
        SETTINGS["devices"] = [d for d in devices
                               if isinstance(d, dict) and d.get("session_id")]
    else:
        SETTINGS["devices"] = []
    if not isinstance(SETTINGS.get("blocked_apps"), list):
        SETTINGS["blocked_apps"] = []
    if not isinstance(SETTINGS.get("app_limits"), dict):
        SETTINGS["app_limits"] = {}
    try:
        SETTINGS["power_delay"] = max(0, min(600,
                                             int(SETTINGS.get("power_delay")
                                                 or 30)))
    except (TypeError, ValueError):
        SETTINGS["power_delay"] = 30
    return SETTINGS


def _mark_settings_path(candidate: str) -> None:
    global _SETTINGS_PATH
    _SETTINGS_PATH = candidate


def save_settings() -> None:
    try:
        with open(settings_path(), "w", encoding="utf-8") as fh:
            json.dump(SETTINGS, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


load_settings()


# ── كلمة مرور الخروج (حماية ضد السرقة) ──────────────────────────────
def hash_exit_password(password: str, salt: bytes | None = None,
                       iterations: int = 200_000) -> dict:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt,
                             iterations)
    return {"salt": base64.b64encode(salt).decode("ascii"),
            "hash": base64.b64encode(dk).decode("ascii"),
            "iters": iterations}


def verify_exit_password(password: str, record) -> bool:
    if not isinstance(record, dict):
        return False
    try:
        salt = base64.b64decode(str(record["salt"]))
        expected = base64.b64decode(str(record["hash"]))
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt,
                                 int(record.get("iters") or 200_000))
        return hmac.compare_digest(dk, expected)
    except Exception:
        return False


# ═══════════════════════════════════════════════════════════════════════
#  الأيقونة والخردل
# ═══════════════════════════════════════════════════════════════════════
def resource_path(rel: str) -> str:
    """مسار ملف مضمّن داخل الـ EXE أو بجانبه في وضع التطوير."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def make_app_icon() -> QIcon:
    path = resource_path(os.path.join("assets", "icon.png"))
    if os.path.exists(path):
        return QIcon(path)
    # بديل مرسوم برمجياً إن تعذّر تحميل الملف
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#3b82f6"))
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(13, 17, 38, 26, 5, 5)
    p.setBrush(QColor("#93c5fd"))
    p.drawRect(17, 21, 30, 5)
    p.setBrush(QColor("#ffffff"))
    p.drawRect(27, 44, 10, 5)
    p.end()
    return QIcon(pix)


# ── أدوات التصميم الجديد: الشعار والظلال الملوّنة ─────────────
try:
    from PySide6.QtGraphicsEffects import (QGraphicsDropShadowEffect,
                                           QGraphicsOpacityEffect)
except ImportError:                      # إصدارات PySide6 الأقدم
    from PySide6.QtWidgets import (QGraphicsDropShadowEffect,
                                   QGraphicsOpacityEffect)


def app_logo_path() -> str:
    """مسار شعار التطبيق (مجمّع داخل الـEXE أو مجلد assets)."""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "assets", "icon.png")


def logo_pixmap(size: int = 96) -> QPixmap | None:
    """شعار التطبيق بالحجم المطلوب — None إن لم يتوفّر."""
    path = app_logo_path()
    if not os.path.exists(path):
        return None
    pix = QPixmap(path)
    if pix.isNull():
        return None
    return pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                      Qt.TransformationMode.SmoothTransformation)


def card_glow(widget, color: str = "#6366f1", radius: int = 36,
              dy: int = 6) -> None:
    """ظل ملوّن ناعم خلف البطاقات — عمق ومظهر احترافي."""
    try:
        eff = QGraphicsDropShadowEffect(widget)
        eff.setColor(QColor(color))
        eff.setBlurRadius(radius)
        eff.setOffset(0, dy)
        widget.setGraphicsEffect(eff)
    except Exception:
        pass


class AnimatedBackground(QWidget):
    """خلفية متحركة: كرات بنفسجية/زرقاء تنجرف ببطء — تفاعل مستمر."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._t = 0.0
        self._blobs = [
            (0.18, 0.28, 170, (139, 92, 246, 30)),
            (0.75, 0.62, 210, (59, 130, 246, 26)),
            (0.52, 0.12, 140, (168, 85, 247, 20)),
            (0.88, 0.88, 150, (99, 102, 241, 18)),
        ]
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._advance)
        self._timer.start()

    def _advance(self) -> None:
        self._t += 0.02
        self.update()

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = max(self.width(), 1)
        h = max(self.height(), 1)
        for i, (fx, fy, radius, rgba) in enumerate(self._blobs):
            x = (fx + 0.06 * math.sin(self._t + i * 1.7)) * w
            y = (fy + 0.05 * math.cos(self._t * 0.8 + i * 2.1)) * h
            grad = QRadialGradient(QPointF(x, y), radius)
            grad.setColorAt(0, QColor(*rgba))
            grad.setColorAt(1, QColor(rgba[0], rgba[1], rgba[2], 0))
            p.setBrush(grad)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(x, y), radius, radius)


class LockOverlay(QWidget):
    """شاشة قفل رمادية غامقة: رسالة + خروج بكلمة مرور (تعمل بلا نت)."""

    def __init__(self, owner):
        super().__init__(None,
                        Qt.WindowType.FramelessWindowHint |
                        Qt.WindowType.WindowStaysOnTopHint)
        self._owner = owner
        self.unlocked = False
        self.setStyleSheet("background:#26282d;")

        v = QVBoxLayout(self)
        v.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.setSpacing(18)
        v.setContentsMargins(50, 50, 50, 50)

        logo = QLabel()
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lpix = logo_pixmap(84)
        if lpix is not None:
            logo.setPixmap(lpix)
        else:
            logo.setText("🔒")
            logo.setStyleSheet("font-size: 64px; background: transparent;")
        v.addWidget(logo, 0, Qt.AlignmentFlag.AlignHCenter)

        msg = QLabel("تم غلق الجهاز من قبل الجهاز الاساسي")
        msg.setObjectName("lockMsg")
        msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        msg.setWordWrap(True)
        v.addWidget(msg)

        sub = QLabel(
            "اضغط زر الخروج وأدخل كلمة مرور الخروج — "
            "يفتح محلياً فوراً حتى لو انقطع الإنترنت.")
        sub.setObjectName("lockSub")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setWordWrap(True)
        v.addWidget(sub)

        self.err_lbl = QLabel("")
        self.err_lbl.setObjectName("lockErr")
        self.err_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.err_lbl.hide()
        v.addWidget(self.err_lbl)

        self.unlock_btn = QPushButton("🔓  الخروج بكلمة مرور")
        self.unlock_btn.setObjectName("primary")
        self.unlock_btn.setFixedHeight(54)
        self.unlock_btn.setStyleSheet("font-size: 17px; font-weight: 800;")
        self.unlock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.unlock_btn.clicked.connect(owner._unlock_overlay)
        v.addWidget(self.unlock_btn, 0, Qt.AlignmentFlag.AlignHCenter)

        foot = QLabel("PC-CONTROLR — حماية الجهاز")
        foot.setObjectName("hint")
        foot.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(foot)

    def closeEvent(self, ev) -> None:
        # لا يُغلق إلا بعد كلمة المرور الصحيحة
        if not self.unlocked:
            ev.ignore()
            return
        super().closeEvent(ev)


class SpinnerWidget(QWidget):
    """دائرة تحميل صغيرة دوّارة — بديل النوافذ المنبثقة عند التحديث."""

    def __init__(self, size: int = 18, color: str = "#8b5cf6",
                 parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._color = color
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self) -> None:
        self._angle = (self._angle + 10) % 360
        self.update()

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(2, 2, self.width() - 4, self.height() - 4)
        bg = QPen(QColor("#2a2a38"))
        bg.setWidthF(2.5)
        p.setPen(bg)
        p.drawEllipse(rect)
        fg = QPen(QColor(self._color))
        fg.setWidthF(2.5)
        fg.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(fg)
        p.drawArc(rect, -self._angle * 16, -110 * 16)


def create_tray(owner: QWidget, on_open, on_quit):
    try:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None
        tray = QSystemTrayIcon(make_app_icon(), owner)
        menu = QMenu(owner)
        act_open = menu.addAction("فتح النافذة")
        act_open.triggered.connect(on_open)
        menu.addSeparator()
        act_quit = menu.addAction("خروج")
        act_quit.triggered.connect(on_quit)
        tray.setContextMenu(menu)

        def _activated(reason) -> None:
            if reason in (QSystemTrayIcon.ActivationReason.Trigger,
                          QSystemTrayIcon.ActivationReason.DoubleClick):
                on_open()

        tray.activated.connect(_activated)
        tray.setVisible(True)
        return tray
    except Exception:
        return None


# ═══════════════════════════════════════════════════════════════════════
#  أوامر التنفيذ على الجهاز المُتحكَّم به (ويندوز)
# ═══════════════════════════════════════════════════════════════════════
class CommandError(Exception):
    pass


def _decode(data: bytes) -> str:
    if not data:
        return ""
    for enc in (locale.getpreferredencoding(False), "utf-8", "cp850", "latin-1"):
        if not enc:
            continue
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def _run(args: list, timeout: int = 30) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            [str(a) for a in args], capture_output=True,
            timeout=timeout, creationflags=CREATE_NO_WINDOW,
        )
    except FileNotFoundError:
        raise CommandError(f"الأمر غير موجود: {args[0]}")
    except subprocess.TimeoutExpired:
        raise CommandError("انتهت مهلة تنفيذ الأمر")
    return proc.returncode, _decode(proc.stdout), _decode(proc.stderr)


def ping_info() -> dict:
    return {
        "hostname": socket.gethostname(),
        "user": os.environ.get("USERNAME") or os.environ.get("USER") or "",
        "platform": platform.platform(),
        "time": time.time(),
    }


def lock_screen() -> dict:
    """قفل الشاشة = الطبقة الرمادية للتطبيق تغطي الشاشة وتُفتح بكلمة
    مرور الخروج محلياً — تعمل حتى عند انقطاع الإنترنت."""
    return {"message": "تم قفل الشاشة — ستظهر رسالة على الجهاز"}


LOCK_ACTIVE: bool = False       # هل الطبقة الرمادية معروضة الآن؟


def unlock_screen() -> dict:
    """فتح الطبقة الرمادية عن بُعد من جهاز التحكم."""
    if not LOCK_ACTIVE:
        return {"message": "الشاشة غير مقفلة أصلاً"}
    return {"message": "تم فتح الشاشة"}


def _can_apply_update() -> bool:
    """بوابة التحديث الصامت: لا يُطبَّق التحديث قبل اكتمال الربط —
    لا نقطع شاشة الربط أبداً (الفحص اليدوي «🔄 تحديثات» لا يتأثر)."""
    if SETTINGS.get("paired"):
        return True
    if SETTINGS.get("devices"):
        return True
    return False


def schedule_power(delay: int, restart: bool) -> dict:
    if not IS_WINDOWS:
        raise CommandError("الإيقاف وإعادة التشغيل مدعومان على ويندوز فقط")
    delay = max(0, min(int(delay), 86400))
    action = "إعادة التشغيل" if restart else "إيقاف التشغيل"
    code, out, err = _run([
        "shutdown", "/r" if restart else "/s", "/t", str(delay), "/c", "PC-CONTROLR",
    ])
    if code != 0:
        detail = (out + " " + err).strip() or f"رمز الخطأ {code}"
        raise CommandError(f"فشل أمر {action}: {detail}")
    return {"message": f"تم جدولة {action} بعد {delay} ثانية", "delay": delay}


def cancel_power() -> dict:
    if not IS_WINDOWS:
        raise CommandError("إلغاء الإيقاف مدعوم على ويندوز فقط")
    code, out, err = _run(["shutdown", "/a"])
    if code != 0:
        detail = (out + " " + err).strip() or f"رمز الخطأ {code}"
        raise CommandError(f"لا يوجد إيقاف مجدول للإلغاء: {detail}")
    return {"message": "تم إلغاء الإيقاف المجدول"}


def _windows_window_apps() -> list[dict]:
    """النوافذ الظاهرة — تُظهر تطبيقات لا يُظهرها مدير المهام بوضوح
    (ألعاب من مشغّلات، UWP، ...) مع عنوان النافذة الحقيقي."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    out: list[dict] = []
    seen: set[int] = set()
    deny = {"program manager"}
    ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND,
                              wintypes.LPARAM)

    def cb(hwnd, _l):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            cloaked = wintypes.DWORD(0)       # نوافذ UWP المخفية
            if ctypes.windll.dwmapi.DwmGetWindowAttribute(
                    hwnd, 14, ctypes.byref(cloaked), 4) == 0 and cloaked.value:
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title or title.lower() in deny:
                return True
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in (0, 4, os.getpid()) or pid.value in seen:
                return True
            seen.add(pid.value)
            out.append({"title": title[:90], "pid": int(pid.value)})
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(ENUM(cb), 0)
    except Exception:
        return []
    return out


def list_processes() -> list[dict]:
    procs: list[dict] = []
    if IS_WINDOWS:
        # خريطة معرّف ← (اسم التنفيذ، الذاكرة) من tasklist
        info: dict[int, tuple[str, str]] = {}
        try:
            code, out, _err = _run(["tasklist", "/FO", "CSV", "/NH"])
            if code == 0:
                for row in csv.reader(io.StringIO(out)):
                    if len(row) >= 5 and row[1].strip().isdigit():
                        info[int(row[1])] = (row[0].strip(), row[4].strip())
        except Exception:
            pass
        for appw in _windows_window_apps():
            exe, mem = info.get(appw["pid"], ("", ""))
            procs.append({"name": appw["title"], "pid": appw["pid"],
                          "session": "-", "mem": mem or "-",
                          "proc": exe.lower()})
        if not procs:
            # احتياطي: كل العمليات إن لم تُوجد نوافذ ظاهرة
            for pid, (exe, mem) in info.items():
                procs.append({"name": exe, "pid": pid, "session": "-",
                              "mem": mem, "proc": exe.lower()})
        if not procs:
            raise CommandError("تعذر جلب قائمة التطبيقات")
    else:
        code, out, err = _run(["ps", "-eo", "pid=,comm=,rss="])
        if code != 0:
            raise CommandError(f"تعذر جلب قائمة التطبيقات: {(err or out).strip()}")
        for line in out.splitlines():
            parts = line.split(None, 2)
            if len(parts) < 3 or not parts[0].isdigit():
                continue
            comm = os.path.basename(parts[1])
            procs.append({"name": comm, "pid": int(parts[0]),
                          "session": "-", "mem": f"{int(parts[2]):,} K",
                          "proc": comm.lower()})
    procs.sort(key=lambda p: p["name"].lower())
    return procs


def _is_protected(name: str) -> bool:
    name = (name or "").strip().lower()
    own = os.path.basename(sys.argv[0]).lower()
    return name in protected_images() or name == own


def kill_process(params: dict) -> dict:
    if not IS_WINDOWS:
        raise CommandError("إغلاق التطبيقات مدعوم على ويندوز فقط")
    pid = params.get("pid")
    if pid is None:
        raise CommandError("لم يُحدد تطبيق للإغلاق")
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        raise CommandError("معرّف غير صالح")
    if pid == os.getpid():
        raise CommandError("لا يمكن إغلاق الوكيل نفسه")
    found = next((p for p in list_processes() if p["pid"] == pid), None)
    if found is None:
        raise CommandError("التطبيق غير موجود — حدّث القائمة")
    if _is_protected(found["name"]):
        raise CommandError(
            f"محمية (نظام ويندوز أو من بدء التشغيل): {found['name']}")
    code, out, err = _run(["taskkill", "/PID", str(pid), "/F"])
    if code != 0:
        raise CommandError(f"تعذر الإغلاق: {(err or out).strip()}")
    return {"killed": [f"{found['name']} ({pid})"]}


def close_user_apps() -> dict:
    if not IS_WINDOWS:
        raise CommandError("إغلاق التطبيقات مدعوم على ويندوز فقط")
    current_session = os.environ.get("SESSIONNAME", "Console")
    own_pid = os.getpid()
    killed: list[str] = []
    failed: list[str] = []
    for proc in list_processes():
        pid, name = proc["pid"], proc["name"]
        if pid in (0, own_pid) or _is_protected(name):
            continue
        if proc["session"] != current_session:
            continue
        code, out, err = _run(["taskkill", "/PID", str(pid), "/F"], timeout=15)
        (killed if code == 0 else failed).append(f"{name} ({pid})")
    return {"killed": killed, "failed": failed}


def _exe_of_pid(pid: int) -> str | None:
    """اسم ملف التنفيذ لمعرّف عملية — لبناء قواعد الحظر والوقت."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if IS_WINDOWS:
        try:
            code, out, _err = _run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                timeout=10)
            if code == 0:
                for row in csv.reader(io.StringIO(out)):
                    if len(row) >= 2 and row[1].strip().isdigit():
                        return os.path.basename(row[0]).strip().lower()
        except Exception:
            pass
        return None
    try:
        with open(f"/proc/{pid}/comm", encoding="utf-8") as fh:
            return fh.read().strip().lower()
    except OSError:
        return None


def _rule_name(params: dict) -> str:
    """اسم التطبيق للقاعدة: من المعرّف أو من الاسم المباشر."""
    if params.get("pid") is not None:
        name = _exe_of_pid(params.get("pid"))
        if name:
            return name
    return str(params.get("name") or "").strip().lower()


_INSTALLED_CACHE: list[dict] | None = None
_INSTALLED_TS: float = 0.0


def list_installed_apps(force: bool = False) -> list[dict]:
    """كل التطبيقات المثبّتة على الجهاز: اختصارات ابدأ + سجل الإزالة.
    النتيجة مخزّنة 10 ثوانٍ (force يتجاهل الكاش — للفحص اليدوي)."""
    global _INSTALLED_CACHE, _INSTALLED_TS
    if not IS_WINDOWS:
        return []                      # على أنظمة أخرى: المفتوحة فقط تكفي
    if (not force and _INSTALLED_CACHE is not None
            and time.time() - _INSTALLED_TS < 10.0):
        return list(_INSTALLED_CACHE)
    out_file = os.path.join(tempfile.gettempdir(),
                            f"pcctrl-apps-{os.getpid()}.json")
    script = r"""
$ErrorActionPreference='SilentlyContinue'
$out=@()
$sh=New-Object -ComObject WScript.Shell
foreach($dir in @("$env:ProgramData\Microsoft\Windows\Start Menu\Programs",
                  "$env:APPDATA\Microsoft\Windows\Start Menu\Programs")){
  Get-ChildItem -LiteralPath $dir -Recurse -Filter *.lnk -ErrorAction SilentlyContinue |
    ForEach-Object {
      try{$t=$sh.CreateShortcut($_.FullName).TargetPath}catch{$t=''}
      if($t -and $t.ToLower().EndsWith('.exe')){
        $out+=,@{name=[IO.Path]::GetFileNameWithoutExtension($_.Name);
                 proc=(Split-Path $t -Leaf).ToLower()}
      }
    }
}
foreach($root in @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',
                   'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall',
                   'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall')){
  Get-ItemProperty -Path "$root\*" -ErrorAction SilentlyContinue |
    Where-Object {$_.DisplayName} | ForEach-Object {
      $exe=''
      if($_.DisplayIcon -and $_.DisplayIcon -match '"?([^"]+?\.exe)'){$exe=$Matches[1]}
      if(-not $exe -and $_.InstallLocation -and (Test-Path -LiteralPath $_.InstallLocation)){
        $f=Get-ChildItem -LiteralPath $_.InstallLocation -Filter *.exe -ErrorAction SilentlyContinue |
           Select-Object -First 1
        if($f){$exe=$f.FullName}
      }
      if($exe){$out+=,@{name=[string]$_.DisplayName;proc=(Split-Path $exe -Leaf).ToLower()}}
    }
}
$json=$out | ConvertTo-Json -Depth3 -Compress
if(-not $json){$json='[]'}
[IO.File]::WriteAllText('OUTFILE', $json, [Text.UTF8Encoding]::new($false))
"""
    script = script.replace("OUTFILE", out_file)
    try:
        _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
              script], timeout=45)
        with open(out_file, encoding="utf-8-sig") as fh:
            data = json.load(fh)
        os.unlink(out_file)
    except Exception:
        return []
    if isinstance(data, dict):
        data = [data]
    seen: set[str] = set()
    apps: list[dict] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        proc = str(item.get("proc") or "").strip().lower()
        name = str(item.get("name") or "").strip()
        if proc and proc not in seen:
            seen.add(proc)
            apps.append({"name": name or proc, "proc": proc})
    _INSTALLED_CACHE = apps
    _INSTALLED_TS = time.time()
    return apps


def merge_all_apps(force: bool = False) -> list[dict]:
    """كل تطبيقات الجهاز: المثبّتة + المفتوحة — بدون تكرار حسب التنفيذ."""
    seen: dict[str, dict] = {}
    for app in list_installed_apps(force=force):
        proc = str(app.get("proc") or "").lower()
        if proc and proc not in seen:
            seen[proc] = {"name": str(app.get("name") or proc), "proc": proc}
    for p in list_processes():
        proc = str(p.get("proc") or p.get("name") or "").strip().lower()
        if not proc:
            continue
        if proc not in seen:
            seen[proc] = {"name": str(p.get("name") or proc), "proc": proc}
    return sorted(seen.values(), key=lambda a: a["name"].lower())


def handle_command(cmd: str, params: dict) -> dict:
    if cmd == "ping":
        return ping_info()
    if cmd == "lock":
        return lock_screen()
    if cmd == "unlock":
        return unlock_screen()
    if cmd == "shutdown":
        return schedule_power(params.get("delay", 30), restart=False)
    if cmd == "restart":
        return schedule_power(params.get("delay", 30), restart=True)
    if cmd == "cancel":
        return cancel_power()
    if cmd == "list_processes":
        return {"processes": list_processes()}
    if cmd == "list_all_apps":
        return {"apps": merge_all_apps(force=bool(params.get("force")))}
    if cmd == "list_installed":
        return {"apps": list_installed_apps(force=bool(params.get("force")))}
    if cmd == "kill":
        return kill_process(params)
    if cmd == "close_user_apps":
        return close_user_apps()
    if cmd == "block_app":
        name = _rule_name(params)
        if not name:
            raise CommandError("لم يُحدد تطبيق للحظر")
        blocked = SETTINGS.setdefault("blocked_apps", [])
        if name not in blocked:
            blocked.append(name)
            save_settings()
        return {"blocked": name}
    if cmd == "set_limit":
        name = _rule_name(params)
        minutes = int(params.get("minutes") or 0)
        if not name:
            raise CommandError("لم يُحدد تطبيق")
        if minutes < 1 or minutes > 1440:
            raise CommandError("المدة بين1 و1440 دقيقة")
        limits = SETTINGS.setdefault("app_limits", {})
        limits[name] = {"minutes": minutes, "used": 0,
                        "date": time.strftime("%Y-%m-%d"),
                        "last_t": time.time(), "last_warn": 0,
                        "expired_notified": False}
        save_settings()
        return {"limit": name, "minutes": minutes}
    if cmd == "get_rules":
        limits_out = {}
        for key, val in (SETTINGS.get("app_limits") or {}).items():
            if isinstance(val, dict):
                limits_out[key] = {"minutes": val.get("minutes"),
                                   "used": val.get("used"),
                                   "date": val.get("date")}
        return {"blocked": list(SETTINGS.get("blocked_apps") or []),
                "limits": limits_out}
    if cmd == "remove_rule":
        name = str(params.get("name") or "").strip().lower()
        removed = False
        blocked = SETTINGS.setdefault("blocked_apps", [])
        limits = SETTINGS.setdefault("app_limits", {})
        if name in blocked:
            blocked.remove(name)
            removed = True
        if name in limits:
            del limits[name]
            removed = True
        if not removed:
            raise CommandError("لا توجد قاعدة بهذا الاسم")
        save_settings()
        return {"removed": name}
    raise CommandError(f"أمر غير معروف: {cmd}")


def _ensure_watchdog() -> None:
    """إن لم يكن الحارس يعمل (أو قُتل) — نشغّله مجدداً فوراً."""
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenMutexW(0x00100000, False, WATCHDOG_MUTEX)
        if h:
            k32.CloseHandle(h)
            return                      # الحارس يعمل
    except Exception:
        return
    kw: dict = {}
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        subprocess.Popen([os.path.abspath(sys.executable), "--watchdog"],
                         **kw)
    except OSError:
        pass


# ═══════════════════════════════════════════════════════════════════════
#  النافذة الأساسية (الخردل + تغيير الدور)
# ═══════════════════════════════════════════════════════════════════════
class BaseWindow(QWidget):
    tray_title = "PC-CONTROLR"
    tray_message = "يعمل في الخردل بجانب الساعة."

    def __init__(self, switch_role_cb):
        super().__init__()
        self.setObjectName("mainWindow")
        self._switch_role_cb = switch_role_cb
        self._force_close = False
        self._tray_note = False
        self._upd_overlay = None
        self._lock_overlay = None
        # تحديث تلقائي كل 3 ثوانٍ لما يظهر التطبيقات أو القوائم
        self._auto_timer = QTimer(self)
        self._auto_timer.setInterval(3000)
        if hasattr(self, "_auto_refresh"):     # للنافذة المتحكِّمة فقط
            self._auto_timer.timeout.connect(self._auto_refresh)
        self._auto_timer.start()
        # خلفية متحركة خلف كل المحتوى (تفاعل دائم حتى بلا ضغط)
        self._bg = AnimatedBackground(self)
        self._bg.lower()
        self._bg.setGeometry(self.rect())
        self._tray = create_tray(self, self.restore_from_tray, self.quit_from_tray)
        self._start_updater()
        self._start_watchdog_guard()

    # ── التحديث التلقائي (صامت تماماً) ───────────────────────────
    def _start_updater(self) -> None:
        if not getattr(sys, "frozen", False):
            return                      # وضع التطوير: لا تحديث

        def run() -> None:
            from updater import updater_loop
            updater_loop(first_delay=2.0, can_apply=_can_apply_update)

        threading.Thread(target=run, daemon=True).start()

    def _start_watchdog_guard(self) -> None:
        """كل10 ثوانٍ: نتأكد أن الحارس يعمل (يُعيد تشغيله إن قُتل)."""
        if not getattr(sys, "frozen", False) or os.name != "nt":
            return
        timer = QTimer(self)
        timer.setInterval(10_000)
        timer.timeout.connect(_ensure_watchdog)
        timer.start()

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        bg = getattr(self, "_bg", None)
        if bg is not None:
            bg.setGeometry(self.rect())
            bg.lower()

    def _fade_page(self) -> None:
        """تلاشٍ سريع للقسم الجديد — تفاعل بصري مع كل ضغطة."""
        try:
            page = self.stack.currentWidget()
            eff = QGraphicsOpacityEffect(page)
            page.setGraphicsEffect(eff)
            anim = QPropertyAnimation(eff, b"opacity", page)
            anim.setDuration(170)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)

            def cleanup() -> None:
                try:
                    page.setGraphicsEffect(None)
                except Exception:
                    pass

            anim.finished.connect(cleanup)
            anim.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)
        except Exception:
            pass

    # ── التحديث اليدوي + عن التطبيق ──────────────────────────────
    def _make_menu_btn(self, items: list) -> QPushButton:
        """زر ☰ يفتح قائمة تنظيمية للتنقل بين صفحات التطبيق."""
        btn = QPushButton("☰")
        btn.setObjectName("btnGhost")
        btn.setToolTip("القائمة — التنقل السريع بين صفحات التطبيق")
        btn.setFixedWidth(46)
        menu = QMenu(self)
        for entry in items:
            if entry == "-":
                menu.addSeparator()
                continue
            label, slot = entry
            act = menu.addAction(label)
            act.triggered.connect(slot)

        def open_menu() -> None:
            menu.exec(btn.mapToGlobal(btn.rect().bottomLeft()))

        btn.clicked.connect(open_menu)
        return btn

    def _about(self) -> None:
        QMessageBox.information(
            self, "عن التطبيق",
            f"PC-CONTROLR v{APP_VERSION}\n"
            "التحكم عن بعد عبر الإنترنت — بلا أي إعدادات.\n"
            "التحديث التلقائي يعمل بصمت، وزر «🔄 تحديثات» يفحص "
            "ويدرك قبل التحديث.")

    def _show_update_overlay(self) -> None:
        """مؤشر دائري صغير عائم — بدل أي نافذة إشعار عند التحديث."""
        if getattr(self, "_upd_overlay", None) is not None:
            return
        ov = QWidget(self)
        ov.setObjectName("updateOverlay")
        lay = QHBoxLayout(ov)
        lay.setContentsMargins(16, 9, 16, 9)
        lay.setSpacing(10)
        lay.addWidget(SpinnerWidget(18, "#8b5cf6", ov))
        lbl = QLabel("سيتم إغلاق التطبيق وفتحه تلقائياً…")
        lbl.setObjectName("hint")
        lay.addWidget(lbl)
        ov.adjustSize()
        ov.move(max(8, (self.width() - ov.width()) // 2), 16)
        try:
            card_glow(ov, "#8b5cf6", 30, 4)
        except Exception:
            pass
        ov.show()
        ov.raise_()
        self._upd_overlay = ov

    def _hide_update_overlay(self) -> None:
        ov = getattr(self, "_upd_overlay", None)
        if ov is not None:
            ov.deleteLater()
            self._upd_overlay = None

    def _check_updates_interactive(self) -> None:
        """فحص يدوي: يسألك قبل التحديث ثم يُغلق ويعيد فتح التطبيق وحده."""
        if not getattr(sys, "frozen", False):
            QMessageBox.information(
                self, "التحديثات",
                "وضع التطوير — الفحص متاح في النسخة المثبتة فقط.")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            from updater import check_update
            info = check_update()
        except Exception:
            info = None
        finally:
            QApplication.restoreOverrideCursor()
        if not info:
            QMessageBox.information(
                self, "التحديثات",
                f"✅ أنت على أحدث إصدار\n(الحالي: v{APP_VERSION})")
            return
        answer = QMessageBox.question(
            self, "يتوفر تحديث جديد",
            f"الإصدار المتاح: {info.get('tag')} — أنت الآن v{APP_VERSION}.\n\n"
            "سيُغلق التطبيق ويعاد فتحه تلقائياً بعد التحديث.\n"
            "هل تريد التحديث الآن؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes)
        if answer != QMessageBox.StandardButton.Yes:
            return

        def worker() -> None:
            try:
                from updater import apply_update
                apply_update(info)      # عند النجاح: لا يعود (إعادة تشغيل)
            except Exception:
                pass
            self._ui_q.put(("updapply", False, None))

        self._show_update_overlay()
        threading.Thread(target=worker, daemon=True).start()

    # ── كلمة مرور الخروج (حماية ضد السرقة) ──────────────────────
    def _prompt_new_password(self, verify_old: bool = False) -> bool:
        record = SETTINGS.get("exit_password")
        if verify_old and isinstance(record, dict) and record.get("hash"):
            old_pwd, ok = QInputDialog.getText(
                self, "كلمة مرور الخروج", "أدخل كلمة المرور الحالية:",
                QLineEdit.EchoMode.Password)
            if not ok:
                return False
            if not verify_exit_password(str(old_pwd), record):
                QMessageBox.warning(self, "كلمة مرور",
                                    "كلمة المرور الحالية غير صحيحة")
                return False
        new_pwd, ok = QInputDialog.getText(
            self, "كلمة مرور الخروج",
            "اختر كلمة مرور تُطلب عند الخروج (حماية ضد السرقة):",
            QLineEdit.EchoMode.Password)
        if not ok or not new_pwd:
            return False
        again, ok = QInputDialog.getText(
            self, "كلمة مرور الخروج", "أعد إدخال كلمة المرور:",
            QLineEdit.EchoMode.Password)
        if not ok or str(again) != str(new_pwd):
            QMessageBox.warning(self, "كلمة مرور",
                                "الكلمتان غير متطابقتين — لم تُحفظ")
            return False
        SETTINGS["exit_password"] = hash_exit_password(str(new_pwd))
        save_settings()
        QMessageBox.information(self, "كلمة مرور",
                                "✅ حُفظت كلمة مرور الخروج")
        return True

    def _confirm_exit(self) -> bool:
        """True فقط بكلمة مرور صحيحة — وإلا يُمنع الإغلاق."""
        record = SETTINGS.get("exit_password")
        if not (isinstance(record, dict) and record.get("hash")):
            QMessageBox.information(
                self, "حماية الخروج",
                "لمنع إغلاق البرنامج بدون إذنك (حماية ضد السرقة):\n"
                "أنشئ كلمة مرور الآن — ستُطلب عند كل محاولة خروج.")
            return self._prompt_new_password(verify_old=False)
        pwd, ok = QInputDialog.getText(
            self, "خروج", "أدخل كلمة مرور الخروج للسماح بإغلاق البرنامج:",
            QLineEdit.EchoMode.Password)
        if not ok:
            return False
        if not verify_exit_password(str(pwd), record):
            QMessageBox.warning(self, "خروج",
                                "كلمة مرور خاطئة — تم منع الإغلاق ❌")
            return False
        return True

    def restore_from_tray(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def quit_from_tray(self) -> None:
        if not self._confirm_exit():
            return                      # رُفض الإغلاق بكلمة مرور خاطئة
        try:
            with open(EXIT_REQ, "w", encoding="utf-8"):
                pass                    # للحارس: إغلاق شرعي — لا تُعد تشغيل
        except OSError:
            pass
        self._force_close = True
        self.close()

    def request_switch_role(self) -> None:
        answer = QMessageBox.question(
            self, "تغيير الدور",
            "هل تريد تغيير دور هذا الجهاز؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            SETTINGS["role"] = None
            save_settings()
            self._switch_role_cb(None)

    def _real_close(self) -> None:
        pass

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._tray is not None and not self._force_close:
            event.ignore()
            self.hide()
            if not self._tray_note:
                self._tray_note = True
                self._tray.showMessage(self.tray_title, self.tray_message,
                                       self._tray.icon(), 4000)
            self._on_hidden()
            return
        self._real_close()
        if self._tray is not None:
            self._tray.hide()
        super().closeEvent(event)

    def _on_hidden(self) -> None:
        pass


# ═══════════════════════════════════════════════════════════════════════
#  نافذة اختيار الدور
# ═══════════════════════════════════════════════════════════════════════
class RoleWindow(QWidget):
    def __init__(self, choose_cb):
        super().__init__()
        self.setObjectName("mainWindow")
        self._force_close = False
        self._choose_cb = choose_cb
        self.setWindowTitle("PC-CONTROLR")
        self.setFixedSize(560, 420)

        root = QVBoxLayout(self)
        title = QLabel("مرحباً 👋  ما نوع هذا الجهاز؟")
        title.setObjectName("pageTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(title)
        root.addSpacing(8)

        btn_agent = QPushButton(
            "🖥️  جهاز يُتحكم به\nشغّله على الجهاز الثاني ثم اتركه مفتوحاً")
        btn_agent.setObjectName("roleAgent")
        btn_agent.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_agent.clicked.connect(lambda: self._choose_cb("agent"))
        root.addWidget(btn_agent)
        root.addSpacing(10)

        btn_ctrl = QPushButton(
            "🖱️  جهاز التحكم\nأنا أتحكم بجهاز آخر من هنا")
        btn_ctrl.setObjectName("roleCtrl")
        btn_ctrl.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_ctrl.clicked.connect(lambda: self._choose_cb("controller"))
        root.addWidget(btn_ctrl)

        hint = QLabel(
            "يُحفظ اختيارك — يمكنك تغييره لاحقاً من داخل البرنامج."
            f"   ·   الإصدار {APP_VERSION}")
        hint.setObjectName("hint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(hint)


# ═══════════════════════════════════════════════════════════════════════
#  الجهاز المُتحكَّم به (agent)
# ═══════════════════════════════════════════════════════════════════════
class AgentWindow(BaseWindow):
    tray_title = "PC-CONTROLR — جهاز يُتحكم به"
    tray_message = "البرنامج يعمل في الخردل والاتصال مستمر.\nقائمة يمين ← «خروج» للإغلاق الفعلي."

    def __init__(self, switch_role_cb):
        super().__init__(switch_role_cb)
        self.setWindowTitle("PC-CONTROLR — جهاز يُتحكم به")
        self.resize(560, 540)
        self.setMinimumWidth(480)

        # تجهيز الرمز والمعرّف والجلسة
        if not SETTINGS.get("code"):
            SETTINGS["code"] = new_code()
        if not SETTINGS.get("agent_id"):
            SETTINGS["agent_id"] = secrets.token_hex(8)
        if not isinstance(SETTINGS.get("session"), dict):
            SETTINGS["session"] = protocol.new_session()
        save_settings()

        self._ui_q: queue.Queue = queue.Queue()
        self.relay = None
        self._build_ui()
        self._start_relay()
        if self.bus.connected:
            self._enqueue_conn(True)
        self._block_notified: dict[str, float] = {}
        self._rules_stop = False
        self._start_rules_engine()

        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(100)
        self._drain_timer.timeout.connect(self._drain)
        self._drain_timer.start()

    # ── الواجهة ────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── الشريط الجانبي ──
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(200)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(14, 18, 14, 14)
        sv.setSpacing(6)

        brand = QHBoxLayout()
        blogo = QLabel()
        bp = logo_pixmap(34)
        if bp is not None:
            blogo.setPixmap(bp)
        else:
            blogo.setText("🖥️")
            blogo.setStyleSheet("font-size: 24px; background: transparent;")
        brand.addWidget(blogo)
        btxt = QVBoxLayout()
        btxt.setSpacing(0)
        bname = QLabel("PC-CONTROLR")
        bname.setObjectName("brandName")
        btxt.addWidget(bname)
        bsub = QLabel("جهاز يُتحكم به")
        bsub.setObjectName("brandSub")
        btxt.addWidget(bsub)
        brand.addLayout(btxt)
        brand.addStretch(1)
        sv.addLayout(brand)
        sv.addSpacing(16)

        self.nav_main = QPushButton("🖥️  رمز الربط")
        self.nav_main.setObjectName("nav")
        self.nav_main.setCheckable(True)
        self.nav_main.setChecked(True)
        self.nav_main.setCursor(Qt.CursorShape.PointingHandCursor)
        self.nav_main.clicked.connect(lambda: self.nav_main.setChecked(True))
        sv.addWidget(self.nav_main)
        sv.addStretch(1)

        sep = QLabel()
        sep.setObjectName("sideSep")
        sep.setFixedHeight(1)
        sv.addWidget(sep)

        def mini(text: str, slot, tip: str = "") -> QPushButton:
            b = QPushButton(text)
            b.setObjectName("sideMini")
            if tip:
                b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(slot)
            sv.addWidget(b)
            return b

        self.upd_btn = mini(
            "🔄  تحديثات", self._check_updates_interactive,
            "فحص يدوي — يسألك قبل التحديث ثم يُغلق ويعيد فتح التطبيق")
        mini("🔑  كلمة المرور",
             lambda: self._prompt_new_password(verify_old=True))
        mini("🔁  تغيير الدور", self.request_switch_role)
        mini("ℹ️  عن التطبيق", self._about)
        ver_lbl = QLabel(f"v{APP_VERSION}")
        ver_lbl.setObjectName("sideFoot")
        sv.addWidget(ver_lbl)
        quit_btn = QPushButton("🚪  خروج")
        quit_btn.setObjectName("sideQuit")
        quit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        quit_btn.clicked.connect(self.quit_from_tray)
        sv.addWidget(quit_btn)
        root.addWidget(side)

        # ── المحتوى: رمز الاتصال ──
        main = QWidget()
        mv = QVBoxLayout(main)
        mv.setContentsMargins(26, 22, 26, 16)
        mv.setSpacing(10)

        header = QLabel("🖥️  جهاز يُتحكم به")
        header.setObjectName("pageTitle")
        mv.addWidget(header)
        accent = QLabel()
        accent.setObjectName("accentBar")
        mv.addWidget(accent)
        hint = QLabel(
            "اترك هذه النافذة مفتوحة. من لوحة التحكم اضغط «🔗 ربط تطبيق» "
            "وأدخل هذا الرمز — يعمل عبر الإنترنت تلقائياً بلا أي إعداد.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        mv.addWidget(hint)
        mv.addSpacing(4)

        alogo = QLabel()
        alogo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        apix = logo_pixmap(64)
        if apix is not None:
            alogo.setPixmap(apix)
        else:
            alogo.setText("🖥️")
            alogo.setStyleSheet("font-size: 44px; background: transparent;")
        mv.addWidget(alogo)
        mv.addSpacing(4)

        code_title = QLabel("رمز الاتصال:")
        code_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mv.addWidget(code_title)

        self.code_lbl = QLabel(format_code(SETTINGS["code"]))
        self.code_lbl.setObjectName("code")
        self.code_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.code_lbl.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        card_glow(self.code_lbl, "#8b5cf6", 48, 0)
        mv.addWidget(self.code_lbl)

        copy_row = QHBoxLayout()
        copy_row.addStretch(1)
        copy_btn = QPushButton("📋 نسخ الرمز")
        copy_btn.setObjectName("btnGhost")
        copy_btn.clicked.connect(self._copy_code)
        copy_row.addWidget(copy_btn)
        new_code_btn = QPushButton("🔄 رمز جديد")
        new_code_btn.setObjectName("btnGhost")
        new_code_btn.setToolTip("رمز جديد + إلغاء ارتباط كل الأجهزة السابقة")
        new_code_btn.clicked.connect(self._regen_code)
        copy_row.addWidget(new_code_btn)
        copy_row.addStretch(1)
        mv.addLayout(copy_row)
        mv.addStretch(1)

        self.net_lbl = QLabel("🔁 جاري الاتصال بالإنترنت...")
        self.net_lbl.setObjectName("status")
        self.net_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mv.addWidget(self.net_lbl)

        self.action_lbl = QLabel("آخر إجراء: —")
        self.action_lbl.setObjectName("line")
        self.action_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mv.addWidget(self.action_lbl)
        root.addWidget(main, stretch=1)

    # ── خدمة الاتصال ───────────────────────────────────────────────
    def _start_relay(self) -> None:
        if self.relay is not None:
            try:
                self.relay.bus.stop()
            except Exception:
                pass
        self.bus = protocol.new_bus()
        self.relay = protocol.Relay(self.bus)
        self.relay.on_conn = self._enqueue_conn
        self.relay.set_cmd_handler(self._run_command)
        self.relay.serve(
            code=SETTINGS["code"],
            agent_id=SETTINGS["agent_id"],
            session=SETTINGS["session"],
            name=socket.gethostname(),
            on_probe=lambda: self._enqueue("📩 وصل طلب ربط — انتظر رسالة النجاح في جهاز التحكم"),
        )

    # ── طبقة القفل الرمادية ──────────────────────────────────────
    def _show_lock_overlay(self) -> None:
        """تغطية كل الشاشات بطبقة رمادية — فتح محلي بكلمة المرور."""
        global LOCK_ACTIVE
        if getattr(self, "_lock_overlay", None) is not None:
            return
        from PySide6.QtGui import QGuiApplication
        ov = LockOverlay(self)
        geom = None
        for scr in QGuiApplication.screens():
            g = scr.geometry()
            geom = g if geom is None else geom.united(g)
        if geom is not None:
            ov.setGeometry(geom)
        record = SETTINGS.get("exit_password")
        if not (isinstance(record, dict) and record.get("hash")):
            ov.unlock_btn.setText("🔓  الخروج (لم تُنشأ كلمة مرور بعد)")
        ov.show()
        ov.raise_()
        ov.activateWindow()
        ov.unlock_btn.setFocus()
        self._lock_overlay = ov
        LOCK_ACTIVE = True

    def _unlock_overlay(self) -> None:
        ov = getattr(self, "_lock_overlay", None)
        if ov is None:
            return
        record = SETTINGS.get("exit_password")
        if not (isinstance(record, dict) and record.get("hash")):
            self._close_lock_overlay()
            self._enqueue("🔓 تم فتح الشاشة")
            return
        ov.activateWindow()
        pwd, ok = QInputDialog.getText(
            ov, "فتح الشاشة", "أدخل كلمة مرور الخروج:",
            QLineEdit.EchoMode.Password)
        if not ok:
            return
        if not verify_exit_password(str(pwd), record):
            ov.err_lbl.setText("كلمة مرور خاطئة ❌ — حاول مرة أخرى")
            ov.err_lbl.show()
            return
        self._close_lock_overlay()
        self._enqueue("🔓 تم فتح الشاشة بكلمة مرور")

    def _close_lock_overlay(self) -> None:
        global LOCK_ACTIVE
        LOCK_ACTIVE = False
        ov = getattr(self, "_lock_overlay", None)
        if ov is None:
            return
        ov.unlocked = True
        ov.close()
        ov.deleteLater()
        self._lock_overlay = None

    # ── محرّك الحظر وحدود الوقت (مستمر على الجهاز) ──────────────
    def _start_rules_engine(self) -> None:
        def loop() -> None:
            while not self._rules_stop:
                try:
                    self._rules_tick()
                except Exception:
                    pass
                time.sleep(10)

        threading.Thread(target=loop, daemon=True).start()

    def _notify_rules(self, text: str) -> None:
        """تنبيه محلي (سطر + بالون) + للجهاز المتحكّم به عبر الحدث."""
        self._enqueue(text)
        self._ui_q.put(("warn", text, None))
        if self.relay is not None:
            try:
                self.relay.publish_event(text)
            except Exception:
                pass

    def _rules_tick(self) -> None:
        """كل10 ثوانٍ: إغلاق المحظور + احتساب الوقت + تنبيه آخر5 دقائق."""
        if not IS_WINDOWS:
            return                      # وضع التطوير/الاختبارات: بلا تنفيذ
        now = time.time()
        today = time.strftime("%Y-%m-%d")
        changed = False
        blocked = [str(b) for b in (SETTINGS.get("blocked_apps") or [])]
        limits = SETTINGS.get("app_limits")
        if not isinstance(limits, dict):
            limits = {}
            SETTINGS["app_limits"] = limits
        try:
            procs = list_processes()
        except Exception:
            return
        running: dict[str, list[int]] = {}
        for p in procs:
            exe = str(p.get("proc") or p.get("name") or "").strip().lower()
            if exe:
                running.setdefault(exe, []).append(int(p.get("pid") or 0))

        def _kill(name: str) -> None:
            for pid in running.get(name, []):
                if pid in (0, os.getpid()):
                    continue
                try:
                    _run(["taskkill", "/PID", str(pid), "/F"], timeout=10)
                except Exception:
                    pass

        # 🚫 الحظر: أي ظهور لتطبيق محظور = إغلاق فوري
        for name in blocked:
            if name in running:
                _kill(name)
                if now - self._block_notified.get(name, 0) >= 60:
                    self._block_notified[name] = now
                    self._notify_rules(f"🚫 «{name}» محظور — أُغلق فوراً")

        # ⏱ حدود الوقت اليومية
        for name, rec in list(limits.items()):
            if not isinstance(rec, dict):
                continue
            if rec.get("date") != today:
                rec["date"] = today
                rec["used"] = 0
                rec["last_warn"] = 0
                rec["expired_notified"] = False
                changed = True
            limit_s = int(rec.get("minutes") or 0) * 60
            if limit_s <= 0:
                continue
            last_t = float(rec.get("last_t") or now)
            is_running = name in running
            if is_running:
                delta = max(0.0, min(now - last_t, 30.0))
                rec["used"] = float(rec.get("used") or 0.0) + delta
                changed = True
            rec["last_t"] = now
            used = float(rec.get("used") or 0.0)
            remaining = limit_s - used
            if remaining <= 0:
                if is_running:
                    _kill(name)
                if not rec.get("expired_notified"):
                    rec["expired_notified"] = True
                    changed = True
                    self._notify_rules(
                        f"⏱ انتهى وقت «{name}» اليوم — تم منعه من الفتح")
            else:
                if rec.get("expired_notified"):
                    rec["expired_notified"] = False
                    changed = True
                # ⚠ تنبيه كل دقيقة في آخر5 دقائق أثناء استخدام التطبيق
                if is_running and remaining <= 300:
                    last_warn = float(rec.get("last_warn") or 0)
                    if now - last_warn >= 60:
                        rec["last_warn"] = now
                        changed = True
                        mins = max(1, int(remaining // 60))
                        self._notify_rules(
                            f"⏱ تنبيه: باقي {mins} دقيقة على «{name}»")
        if changed:
            save_settings()

    def _run_command(self, cmd: str, params: dict) -> dict:
        # أي أمر وارد = جهاز تحكم مرتبط فعلاً → فعّل التحديث الصامت بعده
        if not SETTINGS.get("paired"):
            SETTINGS["paired"] = True
            save_settings()
        if cmd == "lock":
            self._ui_q.put(("lock", None, None))
        elif cmd == "unlock":
            # الحالة تُقرأ قبل وصول الإغلاق إلى خيط الواجهة
            result = unlock_screen()
            self._ui_q.put(("unlock", None, None))
            self._enqueue("✔ فتح الشاشة")
            return result
        # حماية البيانات: تنبيه قبل أي إجراء خطر على الجهاز
        if cmd in ("shutdown", "restart"):
            try:
                delay = int((params or {}).get("delay") or 30)
            except (TypeError, ValueError):
                delay = 30
            action = "إعادة التشغيل" if cmd == "restart" else "إيقاف التشغيل"
            self._ui_q.put(("warn",
                            f"⚠ سيتم {action} بعد {delay} ثانية — "
                            "احفظ عملك المفتوح الآن!", None))
        data = handle_command(cmd, params)
        names = {"ping": "فحص الاتصال", "lock": "قفل الشاشة",
                 "shutdown": "إيقاف التشغيل", "restart": "إعادة التشغيل",
                 "cancel": "إلغاء الإيقاف", "list_processes": "عرض التطبيقات",
                 "kill": "إغلاق تطبيق", "close_user_apps": "إغلاق كل التطبيقات",
                 "block_app": "حظر تطبيق", "set_limit": "تحديد وقت",
                 "get_rules": "عرض القواعد", "remove_rule": "إزالة قاعدة"}
        self._enqueue(f"✔ {names.get(cmd, cmd)}")
        return data

    # ── مساعدات الواجهة ────────────────────────────────────────────
    def _enqueue(self, message: str) -> None:
        self._ui_q.put(("log", message, None))

    def _enqueue_conn(self, ok: bool) -> None:
        self._ui_q.put(("conn", ok, None))

    def _drain(self) -> None:
        while True:
            try:
                kind, a, b = self._ui_q.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self.action_lbl.setText(
                    f"[{time.strftime('%H:%M:%S')}] {a}")
            elif kind == "conn":
                if a:
                    self.net_lbl.setText("🌐 متصل بالإنترنت — في انتظار الأوامر")
                    self.net_lbl.setStyleSheet("color:#60a5fa;")
                else:
                    self.net_lbl.setText("🔁 يعيد الاتصال بالإنترنت...")
                    self.net_lbl.setStyleSheet("color:#a78bfa;")
            elif kind == "lock":
                self._show_lock_overlay()
            elif kind == "unlock":
                self._close_lock_overlay()
            elif kind == "warn":
                try:
                    if self._tray is not None:
                        self._tray.showMessage("PC-CONTROLR ⚠", str(a),
                                               self._tray.icon(), 7000)
                except Exception:
                    pass
            elif kind == "updapply":
                self._hide_update_overlay()
                self._enqueue("❌ فشل التحديث — ستُعاد المحاولة تلقائياً لاحقاً")

    def _focus_code(self) -> None:
        self.code_lbl.setFocus()

    def _copy_code(self) -> None:
        QApplication.clipboard().setText(SETTINGS["code"])
        self._enqueue("📋 تم نسخ الرمز")

    def _regen_code(self) -> None:
        answer = QMessageBox.question(
            self, "رمز جديد",
            "إنشاء رمز جديد سيلغي ارتباط كل الأجهزة الحالية.\n"
            "هل تريد المتابعة؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        SETTINGS["code"] = new_code()
        SETTINGS["session"] = protocol.new_session()
        save_settings()
        self.code_lbl.setText(format_code(SETTINGS["code"]))
        self._start_relay()
        self._enqueue("🔄 تم إنشاء رمز جديد — الأجهزة القديمة تحتاج ربطاً جديداً")

    def _real_close(self) -> None:
        self._rules_stop = True
        try:
            if self.relay is not None:
                self.relay.bus.stop()
        except Exception:
            pass
        save_settings()


# ═══════════════════════════════════════════════════════════════════════
#  جهاز التحكم (controller)
# ═══════════════════════════════════════════════════════════════════════
class ControllerWindow(BaseWindow):
    tray_title = "PC-CONTROLR — جهاز التحكم"
    tray_message = "لوحة التحكم تعمل في الخردل.\nقائمة يمين ← «خروج» للإغلاق الفعلي."

    def __init__(self, switch_role_cb):
        super().__init__(switch_role_cb)
        self.setWindowTitle("PC-CONTROLR — جهاز التحكم")
        self.resize(880, 700)
        self.setMinimumSize(720, 580)

        self._ui_q: queue.Queue = queue.Queue()
        self._online: bool | None = None
        self._ping_inflight = False
        self._refreshing = False
        self._devices: list[dict] = list(SETTINGS.get("devices") or [])

        self.bus = protocol.new_bus()
        self.relay = protocol.Relay(self.bus)
        self.relay.on_conn = lambda ok: self._ui_q.put(("conn", ok, None))
        self.relay.on_status = lambda ok: self._ui_q.put(("status", ok, None))
        self.relay.on_event = lambda text: self._ui_q.put(("event", text, None))
        if self.bus.connected:
            self._ui_q.put(("conn", True, None))

        self._build_ui()
        self._rebuild_combo(select_first=True)

        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(100)
        self._drain_timer.timeout.connect(self._drain)
        self._drain_timer.start()

        self._ping_timer = QTimer(self)
        self._ping_timer.setInterval(8000)
        self._ping_timer.timeout.connect(lambda: self._ping(silent=True))
        self._ping_timer.start()

    # ── الواجهة ────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── الشريط الجانبي: صفحات منفصلة لكل إجراء ──
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(216)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(14, 18, 14, 14)
        sv.setSpacing(6)

        brand = QHBoxLayout()
        blogo = QLabel()
        bp = logo_pixmap(34)
        if bp is not None:
            blogo.setPixmap(bp)
        else:
            blogo.setText("🖥️")
            blogo.setStyleSheet("font-size: 24px; background: transparent;")
        brand.addWidget(blogo)
        btxt = QVBoxLayout()
        btxt.setSpacing(0)
        bname = QLabel("PC-CONTROLR")
        bname.setObjectName("brandName")
        btxt.addWidget(bname)
        bsub = QLabel("لوحة التحكم")
        bsub.setObjectName("brandSub")
        btxt.addWidget(bsub)
        brand.addLayout(btxt)
        brand.addStretch(1)
        sv.addLayout(brand)
        sv.addSpacing(14)

        def nav(text: str) -> QPushButton:
            b = QPushButton(text)
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            sv.addWidget(b)
            return b

        self.nav_home = nav("🏠  الرئيسية")
        self.nav_control = nav("⚡  التحكم")
        self.nav_close = nav("🧹  إغلاق التطبيقات")
        self.nav_block = nav("🚫  حظر تطبيق")
        self.nav_limit = nav("⏱  إضافة قاعدة")
        self.nav_rules = nav("⚙️  القواعد")
        self.nav_home.clicked.connect(self._goto_home)
        self.nav_control.clicked.connect(self._goto_control)
        self.nav_close.clicked.connect(self._goto_close)
        self.nav_block.clicked.connect(self._goto_block)
        self.nav_limit.clicked.connect(self._goto_limit)
        self.nav_rules.clicked.connect(self._goto_rules)
        sv.addStretch(1)

        sep = QLabel()
        sep.setObjectName("sideSep")
        sep.setFixedHeight(1)
        sv.addWidget(sep)

        def mini(text: str, slot, tip: str = "") -> QPushButton:
            b = QPushButton(text)
            b.setObjectName("sideMini")
            if tip:
                b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(slot)
            sv.addWidget(b)
            return b

        self.upd_btn = mini(
            "🔄  تحديثات", self._check_updates_interactive,
            "فحص يدوي — يسألك قبل التحديث ثم يُغلق ويعيد فتح التطبيق")
        mini("🔑  كلمة المرور",
             lambda: self._prompt_new_password(verify_old=True))
        mini("🔁  تغيير الدور", self.request_switch_role)
        mini("ℹ️  عن التطبيق", self._about)
        ver_lbl = QLabel(f"v{APP_VERSION}")
        ver_lbl.setObjectName("sideFoot")
        sv.addWidget(ver_lbl)
        quit_btn = QPushButton("🚪  خروج")
        quit_btn.setObjectName("sideQuit")
        quit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        quit_btn.clicked.connect(self.quit_from_tray)
        sv.addWidget(quit_btn)
        root.addWidget(side)

        # ── المنطقة الرئيسية: شريط الجهاز + الصفحات + الحالة ──
        main = QWidget()
        mv = QVBoxLayout(main)
        mv.setContentsMargins(26, 20, 26, 16)
        mv.setSpacing(10)

        bar = QHBoxLayout()
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(220)
        self.device_combo.currentIndexChanged.connect(self._on_device_changed)
        bar.addWidget(self.device_combo, stretch=1)

        pair_btn = QPushButton("🔗 ربط تطبيق")
        pair_btn.setObjectName("primary")
        pair_btn.setToolTip(
            "أدخل الرمز ال6 أرقام الظاهر على التطبيق الآخر — مرة واحدة فقط")
        pair_btn.clicked.connect(self._pair_new)
        bar.addWidget(pair_btn)

        self.reconnect_btn = QPushButton("🔄 إعادة الاتصال")
        self.reconnect_btn.setObjectName("btnRefresh")
        self.reconnect_btn.setToolTip(
            "إعادة الاتصال بنفس الأرقام الحالية — دون طلب رقم جديد")
        self.reconnect_btn.clicked.connect(self._reconnect)
        bar.addWidget(self.reconnect_btn)

        remove_btn = QPushButton("🗑")
        remove_btn.setObjectName("btnGhost")
        remove_btn.setToolTip("حذف التطبيق المحدد من القائمة")
        remove_btn.clicked.connect(self._remove_device)
        bar.addWidget(remove_btn)
        mv.addLayout(bar)

        self.stack = QStackedWidget()
        mv.addWidget(self.stack, stretch=1)
        self.stack.addWidget(self._build_home_page())
        self.stack.addWidget(self._build_power_page())
        self.stack.addWidget(self._build_close_page())
        self.stack.addWidget(self._build_block_page())
        self.stack.addWidget(self._build_limit_page())
        self.stack.addWidget(self._build_rules_page())

        self.net_lbl = QLabel("🔁 جاري الاتصال بالإنترنت...")
        self.net_lbl.setObjectName("hint")
        mv.addWidget(self.net_lbl)
        self.status_lbl = QLabel("● لا يوجد جهاز مربوط")
        self.status_lbl.setObjectName("status")
        self.status_lbl.setStyleSheet("color:#94a3b8;")
        mv.addWidget(self.status_lbl)
        self.line_lbl = QLabel(
            "اربط تطبيقاً بالرمز ال6 أرقام لبدء التحكم — يعمل عبر الإنترنت من أي مكان.")
        self.line_lbl.setObjectName("line")
        self.line_lbl.setWordWrap(True)
        mv.addWidget(self.line_lbl)
        root.addWidget(main, stretch=1)

        self._nav_buttons = [self.nav_home, self.nav_control, self.nav_close,
                             self.nav_block, self.nav_limit, self.nav_rules]
        self._control_widgets = [
            self.lock_btn, self.unlock_btn, self.shutdown_btn, self.restart_btn,
            self.cancel_btn, self.delay_spin,
            self.refresh_btn, self.kill_btn, self.clean_btn,
            self.block_combo, self.block_fetch, self.block_btn,
            self.limit_combo, self.limit_fetch, self.limit_minutes,
            self.limit_btn,
        ]
        for widget in self._control_widgets:
            widget.setEnabled(False)
        self._nav_to(0)

    # ── قسم: التحكم — دوائر الإجراءات + الإيقاف المؤجّل ──────────
    def _build_power_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        title = QLabel("⚡ التحكم بالجهاز")
        title.setObjectName("pageTitle")
        v.addWidget(title)
        accent = QLabel()
        accent.setObjectName("accentBar")
        v.addWidget(accent)
        hint = QLabel(
            "إجراءات فورية + إيقاف مؤجّل بعدّ تنازلي قابل للإلغاء.")
        hint.setObjectName("hint")
        v.addWidget(hint)
        v.addSpacing(8)

        delay_row = QHBoxLayout()
        delay_row.addWidget(QLabel("سيُنفّذ الإيقاف/الإعادة بعد:"))
        self.delay_spin = QSpinBox()
        self.delay_spin.setRange(0, 600)
        self.delay_spin.setValue(int(SETTINGS.get("power_delay") or 30))
        self.delay_spin.setSuffix(" ثانية")
        self.delay_spin.setToolTip(
            "المدة التي ينتظرها ويندوز قبل الإيقاف/الإعادة — تُحفظ تلقائياً")
        self.delay_spin.valueChanged.connect(self._save_delay)
        delay_row.addWidget(self.delay_spin)
        delay_row.addStretch(1)
        self.cancel_btn = QPushButton("✖ إلغاء الإيقاف المجدول")
        self.cancel_btn.setObjectName("btnCancel")
        self.cancel_btn.setToolTip(
            "إلغاء العدّ التنازلي للإيقاف/الإعادة — متى ضغطت «إيقاف التشغيل» "
            "أو «إعادة التشغيل» يبدأ ويندوز عدّاً قبل الإغلاق، وهذا الزر "
            "يوقفه. يعمل فقط أثناء وجود عدّ نشط.")
        self.cancel_btn.clicked.connect(self._cancel)
        delay_row.addWidget(self.cancel_btn)
        v.addLayout(delay_row)
        v.addSpacing(18)

        # دوائر الإجراءات الثلاث + تعليقات
        actions = QHBoxLayout()
        actions.setSpacing(30)
        actions.addStretch(1)
        for attr, emoji, cap_text, slot, obj in (
            ("lock_btn", "🔒", "إقفال الشاشة", self._lock, "circLock"),
            ("unlock_btn", "🔓", "فتح الشاشة",
             self._unlock_screen, "circLock"),
            ("shutdown_btn", "⏻", "إيقاف التشغيل",
             lambda: self._power(False), "circPower"),
            ("restart_btn", "🔄", "إعادة التشغيل",
             lambda: self._power(True), "circRestart"),
        ):
            col = QVBoxLayout()
            col.setSpacing(6)
            col.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            btn = QPushButton(emoji)
            btn.setObjectName(obj)
            btn.setFixedSize(72, 72)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(cap_text)
            btn.clicked.connect(slot)
            setattr(self, attr, btn)
            col.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)
            cap = QLabel(cap_text)
            cap.setObjectName("tileCap")
            cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.addWidget(cap)
            actions.addLayout(col)
        actions.addStretch(1)
        v.addLayout(actions)
        v.addStretch(1)
        return page

    # ── قسم: إغلاق التطبيقات ──────────────────────────────────────
    def _build_close_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        title = QLabel("🧹 إغلاق التطبيقات")
        title.setObjectName("pageTitle")
        v.addWidget(title)
        accent = QLabel()
        accent.setObjectName("accentBar")
        v.addWidget(accent)
        hint = QLabel(
            "اختر تطبيقاً من الجدول ثم أغلقه، أو أغلق كل التطبيقات دفعة "
            "واحدة — بلا إغلاق لويندوز وخدماته.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)

        tools = QHBoxLayout()
        self.refresh_btn = QPushButton("🔄 تحديث القائمة")
        self.refresh_btn.setObjectName("btnRefresh")
        self.refresh_btn.clicked.connect(self._refresh)
        tools.addWidget(self.refresh_btn)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("🔍 ابحث عن اسم تطبيق…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._filter_table)
        tools.addWidget(self.search_edit, stretch=1)
        v.addLayout(tools)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["اسم التطبيق", "PID", "الذاكرة"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(200)
        v.addWidget(self.table, stretch=1)

        kill_row = QHBoxLayout()
        self.kill_btn = QPushButton("✕ إغلاق التطبيق المحدد")
        self.kill_btn.setObjectName("btnKill")
        self.kill_btn.clicked.connect(self._kill)
        kill_row.addWidget(self.kill_btn)
        self.clean_btn = QPushButton("🧹 إغلاق كل التطبيقات")
        self.clean_btn.setObjectName("btnApps")
        self.clean_btn.clicked.connect(self._close_all)
        kill_row.addWidget(self.clean_btn)
        v.addLayout(kill_row)
        return page

    # ── قسم: حظر تطبيق ────────────────────────────────────────────
    def _build_block_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        title = QLabel("🚫 حظر تطبيق")
        title.setObjectName("pageTitle")
        v.addWidget(title)
        accent = QLabel()
        accent.setObjectName("accentBar")
        v.addWidget(accent)
        hint = QLabel(
            "يُغلق التطبيق فوراً ولن يُسمح بفتحه مجدداً — حتى تزيل القاعدة "
            "من «⚙️ القواعد».\n"
            "القائمة تضم كل تطبيقات الكمبيوتر (المثبّتة والمفتوحة).\n"
            "⚠ احفظ بياناتك أولاً إن كان التطبيق مفتوحاً!")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        v.addSpacing(8)

        row = QHBoxLayout()
        self.block_combo = QComboBox()
        self.block_combo.setMinimumWidth(240)
        self.block_combo.addItem("— اضغط «جلب التطبيقات» أولاً —", None)
        row.addWidget(self.block_combo, stretch=1)
        self.block_fetch = QPushButton("🔄 كل التطبيقات")
        self.block_fetch.setObjectName("btnRefresh")
        self.block_fetch.clicked.connect(
            lambda: self._fill_app_combo(self.block_combo))
        row.addWidget(self.block_fetch)
        v.addLayout(row)
        v.addSpacing(10)

        self.block_btn = QPushButton("🚫  حظر التطبيق المحدد")
        self.block_btn.setObjectName("btnKill")
        self.block_btn.setFixedHeight(46)
        self.block_btn.clicked.connect(self._block_app)
        v.addWidget(self.block_btn)
        v.addStretch(1)
        return page

    # ── قسم: إضافة قاعدة وقت ──────────────────────────────────────
    def _build_limit_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        title = QLabel("⏱ إضافة قاعدة وقت")
        title.setObjectName("pageTitle")
        v.addWidget(title)
        accent = QLabel()
        accent.setObjectName("accentBar")
        v.addWidget(accent)
        hint = QLabel(
            "حدّ وقت يومي لتطبيق — بعد الانتهاء يُمنع من الفتح، مع تنبيه "
            "كل دقيقة في آخر5 دقائق أثناء الاستخدام. تُصفَّر العدّادات يومياً.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        v.addSpacing(8)

        row = QHBoxLayout()
        self.limit_combo = QComboBox()
        self.limit_combo.setMinimumWidth(240)
        self.limit_combo.addItem("— اضغط «جلب التطبيقات» أولاً —", None)
        row.addWidget(self.limit_combo, stretch=1)
        self.limit_fetch = QPushButton("🔄 كل التطبيقات")
        self.limit_fetch.setObjectName("btnRefresh")
        self.limit_fetch.clicked.connect(
            lambda: self._fill_app_combo(self.limit_combo))
        row.addWidget(self.limit_fetch)
        v.addLayout(row)
        v.addSpacing(10)

        mrow = QHBoxLayout()
        mrow.addWidget(QLabel("المدة اليومية:"))
        self.limit_minutes = QSpinBox()
        self.limit_minutes.setRange(1, 1440)
        self.limit_minutes.setValue(30)
        self.limit_minutes.setSuffix(" دقيقة")
        mrow.addWidget(self.limit_minutes)
        mrow.addStretch(1)
        v.addLayout(mrow)
        v.addSpacing(10)

        self.limit_btn = QPushButton("⏱  إضافة القاعدة")
        self.limit_btn.setObjectName("btnRefresh")
        self.limit_btn.setFixedHeight(46)
        self.limit_btn.clicked.connect(self._set_limit)
        v.addWidget(self.limit_btn)
        v.addStretch(1)
        return page

    def _build_home_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.addSpacing(4)
        logo = QLabel()
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lpix = logo_pixmap(96)
        if lpix is not None:
            logo.setPixmap(lpix)
        else:
            logo.setText("🖥️")
            logo.setStyleSheet("font-size: 64px; background: transparent;")
        v.addWidget(logo)
        name_lbl = QLabel("PC-CONTROLR")
        name_lbl.setObjectName("pageTitle")
        name_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(name_lbl)
        div = QLabel()
        div.setObjectName("accentBar")
        div.setFixedHeight(4)
        v.addWidget(div, 0, Qt.AlignmentFlag.AlignHCenter)
        sub = QLabel("التحكم عن بعد عبر الإنترنت — بلا أي إعدادات")
        sub.setObjectName("hint")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(sub)
        v.addSpacing(14)
        linked = QLabel("التطبيقات المرتبطة:")
        linked.setObjectName("line")
        v.addWidget(linked)
        self.devices_list = QListWidget()
        self.devices_list.setMinimumHeight(150)
        self.devices_list.setStyleSheet(
            "QListWidget{background:#08080c;color:#dfe4ec;"
            "border:1px solid #22222c;border-radius:12px;padding:5px;}"
            "QListWidget::item{padding:11px;border-radius:8px;margin:2px;}"
            "QListWidget::item:hover{background:#15151d;}"
            "QListWidget::item:selected{background:#8b5cf6;"
            "color:#ffffff;font-weight:700;}")
        card_glow(self.devices_list, "#8b5cf6")
        self.devices_list.itemClicked.connect(self._home_device_clicked)
        v.addWidget(self.devices_list, stretch=1)
        row = QHBoxLayout()
        link_btn = QPushButton("🔗 ربط تطبيق")
        link_btn.setObjectName("primary")
        link_btn.setFixedHeight(48)
        link_btn.setStyleSheet("font-size: 16px; font-weight: 800;")
        link_btn.setToolTip(
            "أدخل الرمز ال6 أرقام الظاهر على التطبيق الآخر — مرة واحدة فقط")
        link_btn.clicked.connect(self._pair_new)
        row.addWidget(link_btn)
        row.addStretch(1)
        v.addLayout(row)
        v.addSpacing(4)
        return page

    # ── قسم2: التحكم — كل الأزرار والجدول ────────────────────────
    def _build_rules_page(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        title = QLabel("⚙️ قواعد الحظر وحدود الوقت")
        title.setObjectName("pageTitle")
        v.addWidget(title)
        hint = QLabel(
            "🚫 حظر: يُغلق فوراً ولن يُفتح مجدداً.\n"
            "⏱ حد وقت: دقائق يومية — تنبيه كل دقيقة في آخر5 دقائق "
            "ثم يُمنع من الفتح. تُصفَّر العدّادات يومياً.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        btns = QHBoxLayout()
        self.rules_refresh_btn = QPushButton("🔄 تحديث")
        self.rules_refresh_btn.setObjectName("btnRefresh")
        self.rules_refresh_btn.clicked.connect(self._refresh_rules)
        btns.addWidget(self.rules_refresh_btn)
        self.rules_del_btn = QPushButton("🗑 حذف المحدد")
        self.rules_del_btn.setObjectName("btnKill")
        self.rules_del_btn.clicked.connect(self._delete_rule)
        btns.addWidget(self.rules_del_btn)
        btns.addStretch(1)
        v.addLayout(btns)
        self.rules_list = QListWidget()
        self.rules_list.setStyleSheet(
            "QListWidget{background:#08080c;color:#dfe4ec;"
            "border:1px solid #22222c;border-radius:12px;padding:5px;}"
            "QListWidget::item{padding:11px;border-radius:8px;margin:2px;}"
            "QListWidget::item:hover{background:#15151d;}"
            "QListWidget::item:selected{background:#8b5cf6;"
            "color:#ffffff;font-weight:700;}")
        card_glow(self.rules_list, "#8b5cf6")
        v.addWidget(self.rules_list, stretch=1)
        return page

    # ── التنقل بين الأقسام ────────────────────────────────────────
    def _nav_to(self, index: int) -> None:
        """اختيار صفحة من الشريط الجانبي — تزامن + تلاشٍ + جلب عند الحاجة."""
        for i, btn in enumerate(getattr(self, "_nav_buttons", []) or []):
            btn.setChecked(i == index)
        self.stack.setCurrentIndex(index)
        if index == 0:
            self._sync_devices_list()
        elif index == 3:
            self._fill_app_combo(self.block_combo)
        elif index == 4:
            self._fill_app_combo(self.limit_combo)
        elif index == 5:
            self._refresh_rules()
        self._fade_page()

    def _goto_home(self) -> None:
        self._nav_to(0)

    def _goto_control(self) -> None:
        self._nav_to(1)

    def _goto_close(self) -> None:
        self._nav_to(2)

    def _goto_block(self) -> None:
        self._nav_to(3)

    def _goto_limit(self) -> None:
        self._nav_to(4)

    def _goto_rules(self) -> None:
        self._nav_to(5)

    def _fill_app_combo(self, combo: QComboBox, quiet: bool = False) -> None:
        """جلب كل تطبيقات الجهاز — مع الحفاظ على الاختيار الحالي.
        quiet=True يستخدمه التحديث التلقائي (بدون رسائل)."""
        if not self._conn_ready():
            if not quiet:
                self._status("لا يوجد تطبيق مربوط — اضغط «🔗 ربط تطبيق» أولاً")
            return
        if getattr(self, "_app_loading", False):
            return
        self._app_loading = True
        if not quiet:
            self._status("… جاري جلب كل تطبيقات الكمبيوتر")

        def got(data: dict) -> None:
            self._app_loading = False
            self._rebuild_app_combo(combo, data.get("apps") or [])
            if not quiet:
                self._status(f"✔ جاهز — {combo.count()} تطبيقاً على الجهاز")

        def bad(msg: str) -> None:
            self._app_loading = False
            if not quiet:
                self._status(f"تعذر جلب التطبيقات: {msg}")

        # اليدوي/فتح الصفحة = فحص جديد (force)؛ التلقائي = كاش 10 ثوانٍ
        force = not quiet
        self._async(
            lambda: self.relay.request(
                "list_all_apps", {"force": force}, timeout=45),
            on_ok=got, on_err=bad)

    def _rebuild_app_combo(self, combo: QComboBox, apps: list) -> None:
        """إعادة بناء قائمة التطبيقات دون فقدان الاختيار الحالي."""
        cur = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("— اختر تطبيقاً —", None)
        for app in apps:
            proc = str(app.get("proc") or "").strip().lower()
            if not proc:
                continue
            combo.addItem(f"{app.get('name', proc)}   ({proc})", proc)
        if combo.count() == 1:
            combo.addItem("— لا توجد تطبيقات —", None)
        if cur is not None:
            i = combo.findData(cur)
            if i >= 0:
                combo.setCurrentIndex(i)
        combo.blockSignals(False)

    def _auto_refresh(self) -> None:
        """كل 3 ثوانٍ: تحديث القائمة/الصفحة المفتوحة تلقائياً."""
        if not self._conn_ready():
            return
        row = self.stack.currentIndex()
        if row == 3 and not self.block_combo.view().isVisible():
            self._fill_app_combo(self.block_combo, quiet=True)
        elif row == 4 and not self.limit_combo.view().isVisible():
            self._fill_app_combo(self.limit_combo, quiet=True)
        elif row == 5:
            self._refresh_rules()

    def _sync_devices_list(self) -> None:
        """تحديث قائمة التطبيقات المرتبطة في الشاشة الرئيسية."""
        if not hasattr(self, "devices_list"):
            return
        self.devices_list.clear()
        current_session = None
        dev = self._current_device()
        if dev:
            current_session = dev.get("session_id")
        for i, d in enumerate(self._devices):
            active = d.get("session_id") == current_session
            mark = "●" if active else "○"
            item = QListWidgetItem(f"{mark}  {d.get('name')}")
            item.setData(Qt.ItemDataRole.UserRole, i)
            self.devices_list.addItem(item)

    def _home_device_clicked(self, item) -> None:
        idx = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(idx, int) and 0 <= idx < len(self._devices):
            self.device_combo.setCurrentIndex(idx)
        self._nav_to(1)

    # ── قسم القواعد: جلب وحذف ─────────────────────────────────────
    def _refresh_rules(self) -> None:
        if not self._conn_ready():
            self._status("لا يوجد تطبيق مربوط — اضغط «🔗 ربط تطبيق» أولاً")
            return
        self._async(lambda: self.relay.request("get_rules", timeout=15),
                    on_ok=self._fill_rules)

    def _fill_rules(self, data: dict) -> None:
        self.rules_list.clear()
        blocked = list(data.get("blocked") or [])
        limits = dict(data.get("limits") or {})
        for n in blocked:
            it = QListWidgetItem(f"🚫 {n}")
            it.setData(Qt.ItemDataRole.UserRole, ("block", n))
            self.rules_list.addItem(it)
        for n, r in limits.items():
            used = int(float(r.get("used") or 0) // 60)
            it = QListWidgetItem(
                f"⏱ {n} — {r.get('minutes')} دقيقة/يوم (استُخدم {used})")
            it.setData(Qt.ItemDataRole.UserRole, ("limit", n))
            self.rules_list.addItem(it)
        if not blocked and not limits:
            it = QListWidgetItem(
                "لا توجد قواعد — اختر تطبيقاً من «💻 قسم التحكم» "
                "ثم «🚫 حظر» أو «⏱ حد وقت»")
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.rules_list.addItem(it)

    def _delete_rule(self) -> None:
        item = self.rules_list.currentItem()
        data = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not isinstance(data, tuple):
            QMessageBox.information(self, "القواعد",
                                    "اختر قاعدة من القائمة أولاً.")
            return
        _kind, name = data
        answer = QMessageBox.question(
            self, "حذف قاعدة",
            f"حذف القاعدة الخاصة بـ«{name}»؟\n"
            "سيعود التطبيق متاحاً بالكامل (إلغاء الحظر/الحد).",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        if not self._conn_ready():
            return
        self._async(
            lambda: self.relay.request("remove_rule", {"name": name},
                                       timeout=15),
            on_ok=lambda d: (self._status(
                f"✔ أُزيلت القاعدة: {d.get('removed', name)}"),
                self._refresh_rules()))

    # ── مساعدات عامة ───────────────────────────────────────────────
    def _status(self, message: str) -> None:
        self.line_lbl.setText(f"[{time.strftime('%H:%M:%S')}] {message}")

    def _reconnect(self) -> None:
        """إعادة الاتصال بنفس الجهاز والرقم الحاليين — بلا رقم جديد."""
        dev = self._current_device()
        if not dev:
            self._status("لا يوجد جهاز مربوط — اضغط «🔗 ربط برقم جديد» أولاً")
            return
        self._status("🔄 جاري إعادة الاتصال بنفس الرقم…")
        try:
            self.relay.bind(str(dev.get("session_id") or ""),
                            str(dev.get("session_key") or ""))
        except Exception as exc:  # noqa: BLE001
            self._status(f"✘ {describe_error(exc)}")
            return
        self._ping()

    def _current_device(self) -> dict | None:
        data = self.device_combo.currentData()
        return data if isinstance(data, dict) else None

    def _rebuild_combo(self, select_first: bool = False,
                       select_session: str | None = None) -> None:
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for dev in self._devices:
            self.device_combo.addItem(f"{dev.get('name')}", dev)
        index = -1
        if select_session:
            for i, dev in enumerate(self._devices):
                if dev.get("session_id") == select_session:
                    index = i
                    break
        elif select_first and self._devices:
            index = 0
        if index >= 0:
            self.device_combo.setCurrentIndex(index)
        self.device_combo.blockSignals(False)
        if index >= 0:
            self._on_device_changed(index)
        elif not self._devices:
            self._online = None
            self.status_lbl.setText("● لا يوجد جهاز مربوط")
            self.status_lbl.setStyleSheet("color:#94a3b8;")
            self._set_controls(False)
        self._sync_devices_list()

    def _on_device_changed(self, _index: int) -> None:
        dev = self._current_device()
        self._online = None
        if dev is None:
            self.status_lbl.setText("● لا يوجد جهاز مربوط")
            self.status_lbl.setStyleSheet("color:#94a3b8;")
            self._set_controls(False)
            return
        self.relay.bind(str(dev["session_id"]), str(dev["session_key"]))
        self.status_lbl.setText("● … جاري الفحص")
        self.status_lbl.setStyleSheet("color:#94a3b8;")
        self._set_controls(False)
        self._ping()

    def _set_controls(self, enabled: bool) -> None:
        for widget in self._control_widgets:
            widget.setEnabled(enabled)

    def _async(self, fn, on_ok=None, on_err=None) -> None:
        def work() -> None:
            try:
                result = fn()
            except Exception as exc:  # noqa: BLE001
                self._ui_q.put(("err", describe_error(exc), on_err))
                return
            self._ui_q.put(("ok", result, on_ok))

        threading.Thread(target=work, daemon=True).start()

    def _drain(self) -> None:
        while True:
            try:
                kind, a, b = self._ui_q.get_nowait()
            except queue.Empty:
                break
            try:
                if kind == "ok":
                    if b:
                        b(a)
                elif kind == "err":
                    if b:
                        b(a)
                    else:
                        self._status(f"✘ {a}")
                elif kind == "conn":
                    self.net_lbl.setText(
                        "🌐 متصل بالإنترنت" if a else "🔁 يعيد الاتصال بالإنترنت...")
                    self.net_lbl.setStyleSheet(
                        "color:#60a5fa;" if a else "color:#a78bfa;")
                elif kind == "status":
                    if a:
                        if self._online is not True:
                            self._set_online(True, {"hostname": None})
                    else:
                        if self._online is not False:
                            self._set_online(False,
                                              "الجهاز غير متصل بالإنترنت")
                elif kind == "event":
                    self._status(f"📱 {a}")
                elif kind == "updapply":
                    self._hide_update_overlay()
                    self._status("❌ فشل التحديث — ستُعاد المحاولة تلقائياً لاحقاً")
            except Exception as exc:  # noqa: BLE001
                self._status(f"✘ {exc}")

    def _conn_ready(self) -> bool:
        if self._current_device() is None:
            QMessageBox.information(self, "جهاز التحكم",
                                    "لم يتم ربط جهاز بعد — اضغط «🔗 ربط برقم جديد».")
            return False
        return True

    def _ping(self, silent: bool = False) -> None:
        if self._ping_inflight:
            return
        dev = self._current_device()
        if dev is None:
            if not silent:
                self._conn_ready()
            return
        self._ping_inflight = True
        self._async(lambda: self.relay.request("ping", timeout=6),
                    on_ok=lambda data: self._ping_done(True, data),
                    on_err=lambda msg: self._ping_done(False, msg))

    def _ping_done(self, ok, info) -> None:
        self._ping_inflight = False
        self._set_online(ok, info)

    def _set_online(self, ok, info) -> None:
        was = self._online
        self._online = ok
        if ok:
            name = None
            if isinstance(info, dict):
                name = info.get("hostname")
            name = name or (self._current_device() or {}).get("name") or "الجهاز"
            user = (info or {}).get("user") if isinstance(info, dict) else None
            self.status_lbl.setText(f"● متصل — {name}" + (f" ({user})" if user else ""))
            self.status_lbl.setStyleSheet("color:#60a5fa;")
            self._set_controls(True)
            if was is not True:
                self._status(f"✔ تم الاتصال بـ {name}")
        else:
            msg = str(info)
            short = msg if len(msg) <= 90 else msg[:90] + "…"
            self.status_lbl.setText(f"● غير متصل — {short}")
            self.status_lbl.setStyleSheet("color:#f87171;")
            self._set_controls(False)
            if was is True:
                self._status(f"⚠ انقطع الاتصال: {msg}")
            elif was is None:
                self._status(f"⚠ {msg}")

    # ── الربط بالرمز ───────────────────────────────────────────────
    def _pair_new(self) -> None:
        code, ok = QInputDialog.getText(
            self, "ربط برقم جديد",
            "أدخل الرمز ال6 الأرقام الظاهر على شاشة الجهاز الآخر:")
        if not ok:
            return
        self._pair_with_code(code.strip().replace(" ", ""))

    def _pair_with_code(self, code: str) -> None:
        if len(code) != 6 or not code.isdigit():
            self._status("✘ الرمز يجب أن يكون 6 أرقام")
            QMessageBox.warning(self, "الربط", "الرمز يجب أن يتكون من 6 أرقام.")
            return
        self._status("… جاري الربط بالجهاز (قد يستغرب10 ثوانٍ)")

        def done(session: dict) -> None:
            dev = {"name": session.get("name") or "جهاز",
                   "session_id": session["session_id"],
                   "session_key": session["session_key"]}
            self._devices = [d for d in self._devices
                             if d.get("session_id") != dev["session_id"]]
            self._devices.append(dev)
            SETTINGS["devices"] = self._devices
            save_settings()
            self._rebuild_combo(select_session=dev["session_id"])
            self._status(f"✔ تم ربط «{dev['name']}» — الاتصال دائم الآن")
            QMessageBox.information(
                self, "تم",
                f"تم ربط الجهاز «{dev['name']}» بنجاح ✅\n"
                "لن تحتاج الرمز مرة أخرى — الاتصال دائم.")

        def failed(msg: str) -> None:
            self._status(f"✘ فشل الربط: {msg}")
            QMessageBox.warning(self, "الربط", f"فشل الربط:\n{msg}")

        self._async(lambda: self.relay.pair(code, timeout=10),
                    on_ok=done, on_err=failed)

    def _remove_device(self) -> None:
        dev = self._current_device()
        if dev is None:
            QMessageBox.information(self, "الحذف", "لا يوجد جهاز لحذفه.")
            return
        answer = QMessageBox.question(
            self, "حذف الجهاز",
            f"هل تريد حذف «{dev.get('name')}» من القائمة؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        sid = dev.get("session_id")
        self._devices = [d for d in self._devices if d.get("session_id") != sid]
        SETTINGS["devices"] = self._devices
        save_settings()
        self.relay.session_id = None
        self.relay.key = None
        self._rebuild_combo(select_first=True)
        self._status("✔ تم حذف الجهاز")

    # ── أوامر التحكم ───────────────────────────────────────────────
    def _lock(self) -> None:
        if not self._conn_ready():
            return
        self._status("… إرسال أمر قفل الشاشة")
        self._async(lambda: self.relay.request("lock", timeout=10),
                    on_ok=lambda d: self._status(f"✔ {d.get('message', 'تم القفل')}"))

    def _unlock_screen(self) -> None:
        if not self._conn_ready():
            return
        self._status("… إرسال أمر فتح الشاشة")
        self._async(lambda: self.relay.request("unlock", timeout=10),
                    on_ok=lambda d: self._status(
                        f"✔ {d.get('message', 'تم الفتح')}"))

    def _focus_table(self) -> None:
        self.table.setFocus()
        self.table.scrollToTop()

    def _focus_devices(self) -> None:
        self.device_combo.setFocus()

    def _block_app(self) -> None:
        proc = self.block_combo.currentData()
        if not proc:
            QMessageBox.information(
                self, "حظر تطبيق",
                "اضغط «🔄 كل التطبيقات» واختر تطبيقاً أولاً.")
            return
        name = str(proc)
        answer = QMessageBox.question(
            self, "حظر تطبيق",
            f"حظر «{name}»؟\n"
            "سيُغلق فوراً إن كان يعمل ولن يُسمح بفتحه مجدداً.\n"
            "⚠ احفظ بياناتك المفتوحة في هذا التطبيق أولاً!\n\n"
            "هل تريد المتابعة؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        if not self._conn_ready():
            return
        self._status(f"… إرسال أمر حظر «{name}»")
        self._async(
            lambda: self.relay.request("block_app", {"name": name},
                                       timeout=15),
            on_ok=lambda d: self._status(
                f"🚫 تم الحظر: {d.get('blocked', name)} — من «⚙️ القواعد» تزيله"))

    def _set_limit(self) -> None:
        proc = self.limit_combo.currentData()
        if not proc:
            QMessageBox.information(
                self, "إضافة قاعدة",
                "اضغط «🔄 كل التطبيقات» واختر تطبيقاً أولاً.")
            return
        name = str(proc)
        minutes = int(self.limit_minutes.value())
        answer = QMessageBox.question(
            self, "حد وقت",
            f"تحديد {minutes} دقيقة يومياً لـ«{name}»؟\n"
            "بعد الانتهاء يُمنع من الفتح، ويظهر تنبيه كل دقيقة\n"
            "في آخر5 دقائق أثناء الاستخدام.\n\nهل تريد المتابعة؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        if not self._conn_ready():
            return
        self._async(
            lambda: self.relay.request(
                "set_limit", {"name": name, "minutes": minutes},
                timeout=15),
            on_ok=lambda d: self._status(
                f"⏱ تم تحديد {d.get('minutes')} دقيقة/يوم لـ"
                f"«{d.get('limit', name)}»"))
    def _power(self, restart: bool) -> None:
        if not self._conn_ready():
            return
        dev = self._current_device() or {}
        delay = self.delay_spin.value()
        action = "إعادة التشغيل" if restart else "إيقاف التشغيل"
        answer = QMessageBox.question(
            self, "تأكيد — حماية البيانات",
            f"⚠ احفظ بياناتك المفتوحة على «{dev.get('name')}» أولاً!\n"
            f"سيتم {action} بعد {delay} ثانية — ستُغلق كل التطبيقات\n"
            "وستحذّرك ويندوز لحفظ أعمالك قبل الإغلاق.\n\n"
            "هل تريد المتابعة؟\n"
            "(الإلغاء لاحقاً من زر «✖ إلغاء الإيقاف المجدول»)",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        cmd = "restart" if restart else "shutdown"
        self._status(f"… إرسال أمر {action}")

        def done(d: dict) -> None:
            msg = str(d.get("message") or "تم")
            if delay > 0:
                msg += (" — بدأ عدّ ويندوز التنازلي الآن؛ ألغِه بزر"
                        " «✖ إلغاء الإيقاف المجدول»")
            self._status(f"✔ {msg}")

        self._async(lambda: self.relay.request(cmd, {"delay": delay},
                                               timeout=10), on_ok=done)

    def _save_delay(self, value: int) -> None:
        """حفظ مدة التأخير — تبقى كما تركتها بعد إعادة الفتح."""
        SETTINGS["power_delay"] = int(value)
        save_settings()

    def _cancel(self) -> None:
        if not self._conn_ready():
            return
        self._async(lambda: self.relay.request("cancel", timeout=10),
                    on_ok=lambda d: self._status(f"✔ {d.get('message', 'تم الإلغاء')}"))

    def _refresh(self) -> None:
        if self._refreshing or not self._conn_ready():
            return
        self._refreshing = True
        self.refresh_btn.setEnabled(False)
        self._status("… جاري تحديث قائمة التطبيقات")

        def done(data: dict) -> None:
            self._refreshing = False
            self.refresh_btn.setEnabled(True)
            procs = data.get("processes") or []
            self._fill_table(procs)
            self._status(f"✔ عدد التطبيقات العاملة: {len(procs)}")

        def failed(msg: str) -> None:
            self._refreshing = False
            self.refresh_btn.setEnabled(True)
            self._status(f"✘ {msg}")

        self._async(lambda: self.relay.request("list_processes", timeout=25),
                    on_ok=done, on_err=failed)

    def _fill_table(self, procs: list[dict]) -> None:
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        for proc in procs:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0,
                               QTableWidgetItem(str(proc.get("name") or "")))
            self.table.setItem(row, 1,
                               QTableWidgetItem(str(proc.get("pid") or "")))
            self.table.setItem(row, 2,
                               QTableWidgetItem(str(proc.get("mem") or "")))
        self.table.setSortingEnabled(True)
        self._filter_table(self.search_edit.text())

    def _filter_table(self, text: str) -> None:
        """إخفاء كل صف لا يطابق نص البحث في اسم التطبيق."""
        needle = (text or "").strip().lower()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            name = (item.text() if item else "").lower()
            self.table.setRowHidden(row, bool(needle) and needle not in name)

    def _kill(self) -> None:
        items = self.table.selectedItems()
        if not items:
            QMessageBox.information(self, "التطبيقات", "اختر تطبيقاً من القائمة أولاً.")
            return
        row = items[0].row()
        name_item = self.table.item(row, 0)
        pid_item = self.table.item(row, 1)
        if name_item is None or pid_item is None:
            return
        name, pid = name_item.text(), int(pid_item.text())
        answer = QMessageBox.question(
            self, "تأكيد الإغلاق",
            f"هل تريد إغلاق «{name}» على الجهاز الآخر؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        if not self._conn_ready():
            return

        def done(data: dict) -> None:
            killed = data.get("killed") or []
            self._status(f"✔ تم إغلاق: {', '.join(killed) if killed else name}")
            self._refresh()

        self._async(lambda: self.relay.request("kill", {"pid": pid}, timeout=20),
                    on_ok=done)

    def _close_all(self) -> None:
        answer = QMessageBox.question(
            self, "إغلاق كل التطبيقات",
            "سيتم إغلاق كل تطبيقاتك المفتوحة على الجهاز الآخر\n"
            "ما عدا ويندوز وخدماته.\n"
            "⚠ احفظ عملك المفتوح أولاً لضمان عدم ضياع البيانات!\n\n"
            "هل تريد المتابعة؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        if not self._conn_ready():
            return
        self._status("… جاري إغلاق كل التطبيقات (قد يستغرق بضع ثوانٍ)")

        def done(data: dict) -> None:
            killed = data.get("killed") or []
            failed = data.get("failed") or []
            self._status(f"✔ تم إغلاق {len(killed)} تطبيق"
                         + (f" (تعذر {len(failed)})" if failed else ""))
            self._refresh()

        self._async(lambda: self.relay.request("close_user_apps", timeout=90),
                    on_ok=done)

    def _real_close(self) -> None:
        SETTINGS["devices"] = self._devices
        save_settings()
        try:
            self.relay.bus.stop()
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════════════════
#  نقطة الدخول
# ═══════════════════════════════════════════════════════════════════════
def _install_error_hook() -> None:
    """أي خطأ يُسجَّل في ملف صامت — بدون أي نافذة أو إنذار أبداً."""
    log_path = os.path.join(os.path.dirname(settings_path()),
                            "PC-CONTROLR-error.log")

    def _write(msg: str) -> None:
        try:
            if os.path.exists(log_path) and os.path.getsize(log_path) > 200_000:
                os.remove(log_path)
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n"
                         f"{msg}")
        except OSError:
            pass

    def _hook(exc_type, exc, tb) -> None:
        _write("".join(traceback.format_exception(exc_type, exc, tb)))

    sys.excepthook = _hook
    threading.excepthook = lambda args: _write("".join(traceback.format_exception(
        args.exc_type, args.exc_value, args.exc_traceback)))


FOCUS_REQ = os.path.join(tempfile.gettempdir(), "PC-CONTROLR-focus.req")


def _acquire_single_instance() -> bool:
    """مُانع نسخ متعددة: إن كانت نسخة مفتوحة نطلب تركيزها ونخرج.

    True = نحن النسخة الوحيدة (نكمل).
    False = نسخة سابقة مفتوحة (طلبنا إظهارها ونخرج بصمت)."""
    if os.name != "nt":
        return True                    # الاختبارات/التطوير: بلا قفل
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW(None, False, "Local\\PC-CONTROLR-Instance")
        if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            try:
                with open(FOCUS_REQ, "w", encoding="utf-8") as fh:
                    fh.write(str(os.getpid()))
            except OSError:
                pass
            return False
    except Exception:
        return True                    # أي مشكلة بالقفل: لا نمنع التشغيل
    return True


def _start_focus_watcher(app, holder: dict) -> None:
    """إن فُتحت نسخة ثانية: نُظهر ونُكبّر النافذة المفتوحة بدل نسخة جديدة."""
    if os.name != "nt":
        return
    timer = QTimer(app)
    timer.setInterval(1500)

    def _check() -> None:
        try:
            if not os.path.exists(FOCUS_REQ):
                return
            os.remove(FOCUS_REQ)
        except OSError:
            return
        win = holder.get("win")
        if win is None:
            return
        try:
            win.show()
            if win.isMinimized():
                win.showNormal()
            win.raise_()
            win.activateWindow()
        except Exception:
            sys.excepthook(*sys.exc_info())

    timer.timeout.connect(_check)
    timer.start()


def _cleanup_stale_updates() -> None:
    """إزالة ملفات التحديث القديمة العالقة (من إصدارات سابقة كان
    سكربتها يتعطّل بمسارات غير إنجليزية) — أسماء محددة وأقدم من10 دقائق."""
    now = time.time()
    try:
        p = os.path.join(app_dir(), "PC-CONTROLR.update.exe")
        if os.path.isfile(p) and now - os.path.getmtime(p) > 600:
            os.remove(p)
    except OSError:
        pass
    try:
        tmp = tempfile.gettempdir()
        for name in os.listdir(tmp):
            if not ((name.startswith("pcctrl-new-") and name.endswith(".exe"))
                    or (name.startswith("pcctrl-update-") and name.endswith(".bat"))):
                continue
            p = os.path.join(tmp, name)
            try:
                if now - os.path.getmtime(p) > 600:
                    os.remove(p)
            except OSError:
                pass
    except OSError:
        pass


def main() -> int:
    if not _acquire_single_instance():
        return 0                        # نسخة مفتوحة: ركّزناها وخرجنا
    _install_error_hook()               # قبل أي شيء: صمت تام عند أي خطأ
    _cleanup_stale_updates()            # ملفات تحديث قديمة عالقة من نسخ معطوبة
    try:
        os.remove(EXIT_REQ)             # علم إيقاف قديم من جلسة سابقة
    except OSError:
        pass
    app = QApplication(sys.argv)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    app.setFont(QFont("Segoe UI", 11))
    app.setStyleSheet(STYLESHEET)
    app.setWindowIcon(make_app_icon())

    holder: dict = {"win": None}

    def show_window(role) -> None:
        if role == "agent":
            new: QWidget = AgentWindow(show_window)
        elif role == "controller":
            new = ControllerWindow(show_window)
        else:
            new = RoleWindow(show_window)
        old = holder["win"]
        holder["win"] = new
        new.show()
        new.raise_()
        new.activateWindow()
        if old is not None:
            old._force_close = True  # type: ignore[attr-defined]
            old.close()
        if role in ("agent", "controller"):
            SETTINGS["role"] = role
            save_settings()

    try:
        show_window(SETTINGS.get("role"))
    except Exception:
        sys.excepthook(*sys.exc_info())  # سجّل بصمت
        try:
            show_window(None)            # خطة بديلة: شاشة اختيار الدور
        except Exception:
            sys.excepthook(*sys.exc_info())
    if holder["win"] is None:
        return 0                        # إغلاق صامت — لا نافذة خطأ
    # بدء التشغيل مع النظام: يعمل صامتاً في الخردل
    if "--startup" in sys.argv and \
            SETTINGS.get("role") in ("agent", "controller"):
        try:
            holder["win"].hide()
        except Exception:
            pass
    _start_focus_watcher(app, holder)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
