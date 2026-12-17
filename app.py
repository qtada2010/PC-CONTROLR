# -*- coding: utf-8 -*-
"""
PC-CONTROLR — تطبيق بسيط للتحكم بجهاز كمبيوتر آخر (نمط Family Link)
====================================================================
شغّل نفس الملف على الجهازين واختر الدور:

  🖥️  جهاز يُتحكم به  — يعرض رمز اتصال من 6 أرقام ويستقبل الأوامر
  🖱️  جهاز التحكم      — يبحث عن الجهاز تلقائياً ويعرض أزراراً كبيرة

لا يحتاج أي إعداد: بدون منافذ أو كلمات مرور أو جدار حماية يدوي.
"""

from __future__ import annotations

import csv
import hmac
import io
import json
import locale
import os
import platform
import queue
import secrets
import socket
import socketserver
import subprocess
import sys
import threading
import time
import traceback

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QMenu, QMessageBox,
    QPushButton, QSpinBox, QSystemTrayIcon, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

import protocol
from protocol import DISCOVERY_MAGIC, DISCOVERY_PORT, PORT

IS_WINDOWS = platform.system() == "Windows"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
SETTINGS_NAME = "PC-CONTROLR-settings.json"

# العمليات التي لا يُسمح بإغلاقها أبداً
PROTECTED_IMAGES = {
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
    "services.exe", "lsass.exe", "lsm.exe", "svchost.exe", "dwm.exe",
    "fontdrvhost.exe", "sihost.exe", "taskhostw.exe", "runtimebroker.exe",
    "shellexperiencehost.exe", "startmenuexperiencehost.exe", "searchhost.exe",
    "searchindexer.exe", "textinputhost.exe", "lockapp.exe", "explorer.exe",
    "audiodg.exe", "spoolsv.exe", "msmpeng.exe", "securityhealthservice.exe",
    "systemsettings.exe", "memcompression", "idle", "system idle process",
}

STYLESHEET = """
QWidget { font-size: 13px; }
QLabel#header { font-size: 17px; font-weight: bold; }
QLabel#hint { color: #6b7785; font-size: 12px; }
QLabel#status { font-size: 15px; font-weight: bold; padding: 6px 2px; }
QLabel#code {
    font-size: 42px; font-weight: bold; font-family: Consolas, monospace;
    background: #f4f7fb; border: 2px dashed #9db8e8; border-radius: 12px;
    padding: 14px; color: #1c3d7a; selection-background-color: #2f6fed;
}
QGroupBox {
    font-weight: bold; border: 1px solid #cfd8e3; border-radius: 10px;
    margin-top: 12px; padding-top: 16px;
}
QGroupBox::title { subcontrol-origin: margin; right: 14px; padding: 0 6px; }
QPushButton {
    padding: 8px 16px; border-radius: 8px; background: #eef2f7;
    border: 1px solid #c7d0da; font-size: 13px;
}
QPushButton:hover { background: #e2e9f2; }
QPushButton:pressed { background: #d4dde9; }
QPushButton:disabled { color: #9aa5b1; background: #f4f6f9; }
QPushButton#big {
    font-size: 15px; font-weight: bold; padding: 16px; min-height: 58px;
    background: #2f6fed; color: white; border-color: #2f6fed;
}
QPushButton#big:hover { background: #255cd4; }
QPushButton#danger {
    font-size: 15px; font-weight: bold; padding: 16px; min-height: 58px;
    background: #fdecea; color: #a4271d; border-color: #f0b7b2;
}
QPushButton#danger:hover { background: #fadbd8; }
QPushButton#role {
    font-size: 16px; font-weight: bold; padding: 26px; min-height: 70px;
    background: white; border: 2px solid #2f6fed; color: #1c3d7a;
}
QPushButton#role:hover { background: #eef4ff; }
QPushButton#primary { background: #2f6fed; color: white; border-color: #2f6fed; font-weight: bold; }
QPushButton#primary:hover { background: #255cd4; }
QLineEdit, QSpinBox, QComboBox {
    padding: 7px 10px; border: 1px solid #c7d0da; border-radius: 8px;
    background: white; min-height: 20px;
}
QComboBox::drop-down { border: none; width: 24px; }
QTableWidget {
    border: 1px solid #c7d0da; border-radius: 8px; gridline-color: #e6ebf1;
    background: white;
}
QHeaderView::section {
    background: #f2f5f9; padding: 6px; border: none;
    border-bottom: 1px solid #d7dee7; font-weight: bold;
}
QLabel#line { color: #6b7785; font-size: 12px; }
"""


# ═══════════════════════════════════════════════════════════════════════
#  الإعدادات
# ═══════════════════════════════════════════════════════════════════════
SETTINGS: dict = {}


def app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def load_settings() -> dict:
    global SETTINGS
    try:
        with open(os.path.join(app_dir(), SETTINGS_NAME), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        SETTINGS = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        SETTINGS = {}
    return SETTINGS


def save_settings() -> None:
    try:
        with open(os.path.join(app_dir(), SETTINGS_NAME), "w", encoding="utf-8") as fh:
            json.dump(SETTINGS, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


def new_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def format_code(code: str) -> str:
    code = (code or "").strip()
    return f"{code[:3]} {code[3:6]}" if len(code) == 6 else code


load_settings()


# ═══════════════════════════════════════════════════════════════════════
#  الأيقونة والخردل (System Tray)
# ═══════════════════════════════════════════════════════════════════════
def make_app_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#2f6fed"))
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(13, 17, 38, 26, 5, 5)
    p.setBrush(QColor("#bcd3ff"))
    p.drawRect(17, 21, 30, 5)
    p.setBrush(QColor("#ffffff"))
    p.drawRect(27, 44, 10, 5)
    p.end()
    return QIcon(pix)


def create_tray(owner: QWidget, on_open, on_quit):
    """أيقونة في خردل ويندوز: نقر يفتح النافذة، وقائمة يمين فيها «خروج»."""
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
#  أوامر التنفيذ على الجهاز المُتحكَّم به
# ═══════════════════════════════════════════════════════════════════════
class CommandError(Exception):
    """خطأ متوقع أثناء تنفيذ أمر — رسالته مناسبة للمستخدم."""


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
    if IS_WINDOWS:
        _run(["rundll32.exe", "user32.dll,LockWorkStation"])
        return {"message": "تم قفل الشاشة"}
    code, out, err = _run(["loginctl", "lock-session"])
    if code != 0:
        raise CommandError(f"تعذر قفل الشاشة: {(err or out).strip()}")
    return {"message": "تم قفل الشاشة"}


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


def list_processes() -> list[dict]:
    procs: list[dict] = []
    if IS_WINDOWS:
        code, out, err = _run(["tasklist", "/FO", "CSV", "/NH"])
        if code != 0:
            raise CommandError(f"تعذر جلب قائمة التطبيقات: {(err or out).strip()}")
        for row in csv.reader(io.StringIO(out)):
            if len(row) < 5 or not row[1].strip().isdigit():
                continue
            procs.append({"name": row[0].strip(), "pid": int(row[1]),
                          "session": row[2].strip(), "mem": row[4].strip()})
    else:  # بديل لينكس للاختبار والتطوير
        code, out, err = _run(["ps", "-eo", "pid=,comm=,rss="])
        if code != 0:
            raise CommandError(f"تعذر جلب قائمة التطبيقات: {(err or out).strip()}")
        for line in out.splitlines():
            parts = line.split(None, 2)
            if len(parts) < 3 or not parts[0].isdigit():
                continue
            procs.append({"name": os.path.basename(parts[1]), "pid": int(parts[0]),
                          "session": "-", "mem": f"{int(parts[2]):,} K"})
    procs.sort(key=lambda p: p["name"].lower())
    return procs


def _is_protected(name: str) -> bool:
    name = (name or "").strip().lower()
    own = os.path.basename(sys.argv[0]).lower()
    return name in PROTECTED_IMAGES or name == own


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
        raise CommandError(f"هذه العملية محمية: {found['name']}")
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


def handle_command(cmd: str, params: dict) -> dict:
    if cmd == "ping":
        return ping_info()
    if cmd == "lock":
        return lock_screen()
    if cmd == "shutdown":
        return schedule_power(params.get("delay", 30), restart=False)
    if cmd == "restart":
        return schedule_power(params.get("delay", 30), restart=True)
    if cmd == "cancel":
        return cancel_power()
    if cmd == "list_processes":
        return {"processes": list_processes()}
    if cmd == "kill":
        return kill_process(params)
    if cmd == "close_user_apps":
        return close_user_apps()
    raise CommandError(f"أمر غير معروف: {cmd}")


# ═══════════════════════════════════════════════════════════════════════
#  خدمة الوكيل: خادم الأوامر (TCP) + البحث التلقائي (UDP)
# ═══════════════════════════════════════════════════════════════════════
_FAIL_LOCK = threading.Lock()
_FAILURES: dict[str, list] = {}


def _record_failure(ip: str) -> None:
    now = time.time()
    with _FAIL_LOCK:
        entry = _FAILURES.get(ip)
        if entry is None or now - entry[1] > 300:
            _FAILURES[ip] = [1, now]
        else:
            entry[0] += 1


def _is_banned(ip: str) -> bool:
    now = time.time()
    with _FAIL_LOCK:
        entry = _FAILURES.get(ip)
        if entry is None:
            return False
        if now - entry[1] > 300:
            del _FAILURES[ip]
            return False
        return entry[0] >= 10


def _clear_failures(ip: str) -> None:
    with _FAIL_LOCK:
        _FAILURES.pop(ip, None)


class AgentHandler(socketserver.BaseRequestHandler):
    def _reply(self, ok: bool, error: str | None = None, data: dict | None = None) -> None:
        resp: dict = {"ok": ok}
        if ok:
            resp["data"] = data if data is not None else {}
        else:
            resp["error"] = error or "خطأ"
        try:
            protocol.send_msg(self.request, resp)
        except OSError:
            pass

    def handle(self) -> None:
        svc: AgentService = self.server.service  # type: ignore[attr-defined]
        ip = self.client_address[0]
        try:
            self.request.settimeout(20)
            msg = protocol.read_msg(self.request)
        except Exception:
            return
        if msg is None:
            return
        cmd = str(msg.get("cmd") or "")
        if _is_banned(ip):
            self._reply(False, "تم الحظر مؤقتاً — محاولات كثيرة")
            return
        auth = str(msg.get("auth") or "")
        if not auth.isascii() or not hmac.compare_digest(auth, protocol.auth_hash(svc.code)):
            _record_failure(ip)
            svc.emit(f"⚠ محاولة ربط خاطئة من {ip}")
            self._reply(False, "الرمز غير صحيح")
            return
        _clear_failures(ip)
        try:
            data = handle_command(cmd, msg)
        except CommandError as exc:
            svc.emit(f"✘ {cmd}: {exc}")
            self._reply(False, str(exc))
            return
        except Exception as exc:
            svc.emit(f"✘ {cmd}: خطأ داخلي {exc}")
            traceback.print_exc()
            self._reply(False, f"خطأ داخلي: {exc}")
            return
        svc.note_action(cmd)
        self._reply(True, data=data)


class _TCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class AgentService:
    """يخدم أوامر التحكم ويعلن عن نفسه للبحث التلقائي."""

    def __init__(self, code: str, emit, port: int = PORT,
                 discovery_port: int = DISCOVERY_PORT):
        self.code = code
        self.emit = emit                    # emit(msg) — آمن من أي خيط
        self.requested_port = port
        self.discovery_port = discovery_port
        self.port: int | None = None
        self.running = False
        self._tcp: _TCPServer | None = None
        self._tcp_thread: threading.Thread | None = None
        self._udp_thread: threading.Thread | None = None
        self._stop_udp = threading.Event()

    def start(self) -> None:
        if self.running:
            return
        last_err: OSError | None = None
        for port in range(self.requested_port, self.requested_port + 10):
            try:
                srv = _TCPServer(("0.0.0.0", port), AgentHandler)
                srv.service = self  # type: ignore[attr-defined]
                self._tcp = srv
                self.port = port
                break
            except OSError as exc:
                last_err = exc
        if self._tcp is None:
            raise CommandError(f"لا يمكن فتح المنفذ: {last_err}")
        self.running = True
        self._stop_udp.clear()
        self._tcp_thread = threading.Thread(target=self._tcp.serve_forever, daemon=True)
        self._tcp_thread.start()
        self._udp_thread = threading.Thread(target=self._udp_loop, daemon=True)
        self._udp_thread.start()
        self.emit(f"🟢 الخادم يعمل — الرمز {format_code(self.code)}")

    def stop(self) -> None:
        if not self.running:
            return
        self.running = False
        self._stop_udp.set()
        if self._tcp is not None:
            self._tcp.shutdown()
            self._tcp.server_close()
            self._tcp = None
        if self._tcp_thread is not None:
            self._tcp_thread.join(timeout=5)
            self._tcp_thread = None
        self.emit("🔴 تم إيقاف الخادم")

    def note_action(self, cmd: str) -> None:
        names = {"ping": "فحص الاتصال", "lock": "قفل الشاشة",
                 "shutdown": "إيقاف التشغيل", "restart": "إعادة التشغيل",
                 "cancel": "إلغاء الإيقاف", "list_processes": "عرض التطبيقات",
                 "kill": "إغلاق تطبيق", "close_user_apps": "إغلاق كل التطبيقات"}
        self.emit(f"✔ تم تنفيذ: {names.get(cmd, cmd)}")

    def _udp_loop(self) -> None:
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", self.discovery_port))
        except OSError:
            return  # منفذ البحث مستخدم — الإضافة اليدوية تعمل دائماً
        sock.settimeout(0.8)
        while not self._stop_udp.is_set():
            try:
                data, addr = sock.recvfrom(1024)
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                break
            if data.strip() == DISCOVERY_MAGIC:
                reply = json.dumps({
                    "app": "PC-CONTROLR",
                    "name": socket.gethostname(),
                    "port": self.port or PORT,
                }, ensure_ascii=False).encode("utf-8")
                try:
                    sock.sendto(reply, addr)
                except OSError:
                    pass
        sock.close()


# ═══════════════════════════════════════════════════════════════════════
#  النافذة الأساسية (الخردل + تغيير الدور)
# ═══════════════════════════════════════════════════════════════════════
class BaseWindow(QWidget):
    tray_title = "PC-CONTROLR"
    tray_message = "يعمل في الخردل بجانب الساعة."

    def __init__(self, switch_role_cb):
        super().__init__()
        self._switch_role_cb = switch_role_cb
        self._force_close = False
        self._tray_note = False
        self._tray = create_tray(self, self.restore_from_tray, self.quit_from_tray)

    def restore_from_tray(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def quit_from_tray(self) -> None:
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

    def _real_close(self) -> None:  # يُستدعى عند الإغلاق الفعلي فقط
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
#  نافذة اختيار الدور (أول تشغيل)
# ═══════════════════════════════════════════════════════════════════════
class RoleWindow(QWidget):
    def __init__(self, choose_cb):
        super().__init__()
        self._force_close = False
        self._choose_cb = choose_cb
        self.setWindowTitle("PC-CONTROLR")
        self.setFixedSize(560, 400)

        root = QVBoxLayout(self)
        title = QLabel("مرحباً 👋  ما نوع هذا الجهاز؟")
        title.setObjectName("header")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(title)
        root.addSpacing(8)

        btn_agent = QPushButton("🖥️  جهاز يُتحكم به\nشغّله على الجهاز الثاني ثم اتركه مفتوحاً")
        btn_agent.setObjectName("role")
        btn_agent.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_agent.clicked.connect(lambda: self._choose_cb("agent"))
        root.addWidget(btn_agent)
        root.addSpacing(10)

        btn_ctrl = QPushButton("🖱️  جهاز التحكم\nأنا أتحكم بجهاز آخر من هنا")
        btn_ctrl.setObjectName("role")
        btn_ctrl.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_ctrl.clicked.connect(lambda: self._choose_cb("controller"))
        root.addWidget(btn_ctrl)

        hint = QLabel("يُحفظ اختيارك — يمكنك تغييره لاحقاً من داخل البرنامج.")
        hint.setObjectName("hint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(hint)


# ═══════════════════════════════════════════════════════════════════════
#  نافذة الجهاز المُتحكَّم به (الدور: agent)
# ═══════════════════════════════════════════════════════════════════════
class AgentWindow(BaseWindow):
    tray_title = "PC-CONTROLR — جهاز يُتحكم به"
    tray_message = "البرنامج يعمل في الخردل والخادم مستمر.\nقائمة يمين ← «خروج» للإغلاق الفعلي."

    def __init__(self, switch_role_cb):
        super().__init__(switch_role_cb)
        self.setWindowTitle("PC-CONTROLR — جهاز يُتحكم به")
        self.resize(560, 520)
        self.setMinimumWidth(480)

        if not SETTINGS.get("code"):
            SETTINGS["code"] = new_code()
            save_settings()
        self._ui_q: queue.Queue = queue.Queue()
        self.service = AgentService(
            code=SETTINGS["code"], emit=self._enqueue,
            port=int(SETTINGS.get("port", PORT)),
        )

        self._build_ui()
        self._refresh_addr()

        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(100)
        self._drain_timer.timeout.connect(self._drain)
        self._drain_timer.start()

        self._addr_timer = QTimer(self)
        self._addr_timer.setInterval(5000)
        self._addr_timer.timeout.connect(self._refresh_addr)
        self._addr_timer.start()

        try:
            self.service.start()
            self._refresh_addr()
        except CommandError as exc:
            self.status_lbl.setText(f"🔴 {exc}")
            self.status_lbl.setStyleSheet("color:#c62828;")
            QMessageBox.critical(self, "تعذر تشغيل الخادم", str(exc))

    # ── الواجهة ────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        header = QLabel("🖥️  جهاز يُتحكم به")
        header.setObjectName("header")
        root.addWidget(header)
        hint = QLabel(
            "اترك هذه النافذة مفتوحة. من جهاز التحكم اضغط «🔎 بحث» ثم أدخل هذا الرمز.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        root.addWidget(hint)
        root.addSpacing(6)

        code_title = QLabel("رمز الاتصال:")
        code_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(code_title)

        self.code_lbl = QLabel(format_code(SETTINGS["code"]))
        self.code_lbl.setObjectName("code")
        self.code_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.code_lbl.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        root.addWidget(self.code_lbl)

        copy_row = QHBoxLayout()
        copy_row.addStretch(1)
        copy_btn = QPushButton("📋 نسخ الرمز")
        copy_btn.clicked.connect(self._copy_code)
        copy_row.addWidget(copy_btn)
        new_code_btn = QPushButton("🔄 رمز جديد")
        new_code_btn.setToolTip("أنشئ رمزاً جديداً وألغِ صلاحية الرمز القديم")
        new_code_btn.clicked.connect(self._regen_code)
        copy_row.addWidget(new_code_btn)
        copy_row.addStretch(1)
        root.addLayout(copy_row)
        root.addSpacing(6)

        self.addr_lbl = QLabel("")
        self.addr_lbl.setObjectName("hint")
        self.addr_lbl.setWordWrap(True)
        self.addr_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.addr_lbl)

        self.status_lbl = QLabel("⏳ جاري التشغيل...")
        self.status_lbl.setObjectName("status")
        self.status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.status_lbl)

        self.action_lbl = QLabel("آخر إجراء: —")
        self.action_lbl.setObjectName("line")
        self.action_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self.action_lbl)
        root.addStretch(1)

        bottom = QHBoxLayout()
        switch_btn = QPushButton("تغيير الدور")
        switch_btn.clicked.connect(self.request_switch_role)
        bottom.addWidget(switch_btn)
        bottom.addStretch(1)
        quit_btn = QPushButton("🚪 خروج")
        quit_btn.setObjectName("danger")
        quit_btn.setStyleSheet("min-height: 32px; padding: 6px 18px;")
        quit_btn.clicked.connect(self.quit_from_tray)
        bottom.addWidget(quit_btn)
        root.addLayout(bottom)

    # ── مساعدات ────────────────────────────────────────────────────
    def _enqueue(self, message: str) -> None:
        self._ui_q.put(message)

    def _drain(self) -> None:
        while True:
            try:
                line = self._ui_q.get_nowait()
            except queue.Empty:
                break
            self.action_lbl.setText(f"[{time.strftime('%H:%M:%S')}] {line}")

    def _refresh_addr(self) -> None:
        ips = protocol.local_ips()
        self.addr_lbl.setText(
            "عنوان هذا الجهاز: " + ("، ".join(ips) if ips else "غير متصل بالشبكة"))
        if self.service.running:
            self.status_lbl.setText("🟢 الخادم يعمل — في انتظار الاتصال")
            self.status_lbl.setStyleSheet("color:#1a7f37;")

    def _copy_code(self) -> None:
        QApplication.clipboard().setText(SETTINGS["code"])
        self._enqueue("📋 تم نسخ الرمز")

    def _regen_code(self) -> None:
        SETTINGS["code"] = new_code()
        save_settings()
        self.service.code = SETTINGS["code"]
        self.code_lbl.setText(format_code(SETTINGS["code"]))
        self._enqueue("🔄 تم إنشاء رمز جديد — الرمز القديم لم يعد صالحاً")

    def _real_close(self) -> None:
        self.service.stop()
        save_settings()


# ═══════════════════════════════════════════════════════════════════════
#  نافذة جهاز التحكم (الدور: controller)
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
        root = QVBoxLayout(self)

        header = QLabel("🖱️  جهاز التحكم")
        header.setObjectName("header")
        root.addWidget(header)

        # شريط الجهاز
        bar = QHBoxLayout()
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(240)
        self.device_combo.currentIndexChanged.connect(self._on_device_changed)
        bar.addWidget(self.device_combo, stretch=1)

        search_btn = QPushButton("🔎 بحث")
        search_btn.setObjectName("primary")
        search_btn.setToolTip("ابحث تلقائياً عن أجهزة PC-CONTROLR على نفس الشبكة")
        search_btn.clicked.connect(self._search)
        bar.addWidget(search_btn)

        manual_btn = QPushButton("➕ إضافة بالعنوان")
        manual_btn.setToolTip("أضف جهازاً بكتابة عنوانه مباشرة (عبر الإنترنت)")
        manual_btn.clicked.connect(self._add_manual)
        bar.addWidget(manual_btn)

        remove_btn = QPushButton("🗑")
        remove_btn.setToolTip("حذف الجهاز المحدد من القائمة")
        remove_btn.clicked.connect(self._remove_device)
        bar.addWidget(remove_btn)
        root.addLayout(bar)

        # الحالة
        self.status_lbl = QLabel("● لا يوجد جهاز مربوط")
        self.status_lbl.setObjectName("status")
        self.status_lbl.setStyleSheet("color:#6b7785;")
        root.addWidget(self.status_lbl)

        # التأخير + إلغاء الإيقاف
        delay_row = QHBoxLayout()
        delay_row.addWidget(QLabel("سيُنفّذ الإيقاف/الإعادة بعد:"))
        self.delay_spin = QSpinBox()
        self.delay_spin.setRange(0, 600)
        self.delay_spin.setValue(30)
        self.delay_spin.setSuffix(" ثانية")
        delay_row.addWidget(self.delay_spin)
        delay_row.addStretch(1)
        self.cancel_btn = QPushButton("✖ إلغاء الإيقاف المجدول")
        self.cancel_btn.clicked.connect(self._cancel)
        delay_row.addWidget(self.cancel_btn)
        root.addLayout(delay_row)

        # الأزرار الكبيرة
        grid = QGridLayout()
        grid.setSpacing(10)
        self.lock_btn = QPushButton("🔒  إقفال الشاشة")
        self.lock_btn.setObjectName("big")
        self.lock_btn.clicked.connect(self._lock)
        grid.addWidget(self.lock_btn, 0, 0)

        self.clean_btn = QPushButton("🧹  إغلاق كل التطبيقات")
        self.clean_btn.setObjectName("big")
        self.clean_btn.clicked.connect(self._close_all)
        grid.addWidget(self.clean_btn, 0, 1)

        self.shutdown_btn = QPushButton("⏻  إيقاف التشغيل")
        self.shutdown_btn.setObjectName("danger")
        self.shutdown_btn.clicked.connect(lambda: self._power(False))
        grid.addWidget(self.shutdown_btn, 1, 0)

        self.restart_btn = QPushButton("🔄  إعادة التشغيل")
        self.restart_btn.setObjectName("danger")
        self.restart_btn.clicked.connect(lambda: self._power(True))
        grid.addWidget(self.restart_btn, 1, 1)
        root.addLayout(grid)

        # التطبيقات
        apps_box = QGroupBox("التطبيقات المفتوحة على الجهاز الآخر")
        apps = QVBoxLayout(apps_box)
        tools = QHBoxLayout()
        self.refresh_btn = QPushButton("🔄 تحديث القائمة")
        self.refresh_btn.clicked.connect(self._refresh)
        tools.addWidget(self.refresh_btn)
        tools.addStretch(1)
        apps.addLayout(tools)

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
        self.table.setMinimumHeight(180)
        apps.addWidget(self.table)

        kill_row = QHBoxLayout()
        self.kill_btn = QPushButton("✕ إغلاق التطبيق المحدد")
        self.kill_btn.setObjectName("danger")
        self.kill_btn.clicked.connect(self._kill)
        kill_row.addWidget(self.kill_btn)
        kill_row.addStretch(1)
        apps.addLayout(kill_row)
        root.addWidget(apps_box, stretch=1)

        # سطر الحالة الأخير
        self.line_lbl = QLabel("جاهز — ابحث عن جهازك لبدء التحكم")
        self.line_lbl.setObjectName("line")
        self.line_lbl.setWordWrap(True)
        root.addWidget(self.line_lbl)

        bottom = QHBoxLayout()
        switch_btn = QPushButton("تغيير الدور")
        switch_btn.clicked.connect(self.request_switch_role)
        bottom.addWidget(switch_btn)
        bottom.addStretch(1)
        quit_btn = QPushButton("🚪 خروج")
        quit_btn.setStyleSheet("min-height: 30px; padding: 5px 16px;")
        quit_btn.clicked.connect(self.quit_from_tray)
        bottom.addWidget(quit_btn)
        root.addLayout(bottom)

        self._control_widgets = [
            self.lock_btn, self.clean_btn, self.shutdown_btn, self.restart_btn,
            self.cancel_btn, self.refresh_btn, self.kill_btn, self.delay_spin,
        ]
        for widget in self._control_widgets:
            widget.setEnabled(False)

    # ── الأجهزة والاتصال ───────────────────────────────────────────
    def _status(self, message: str) -> None:
        self.line_lbl.setText(f"[{time.strftime('%H:%M:%S')}] {message}")

    def _current_device(self) -> dict | None:
        data = self.device_combo.currentData()
        return data if isinstance(data, dict) else None

    def _rebuild_combo(self, select_first: bool = False, select_host: str | None = None):
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for dev in self._devices:
            self.device_combo.addItem(f"{dev.get('name')}  ({dev.get('host')})", dev)
        index = -1
        if select_host:
            for i, dev in enumerate(self._devices):
                if dev.get("host") == select_host:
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
            self.status_lbl.setStyleSheet("color:#6b7785;")
            self._set_controls(False)

    def _on_device_changed(self, _index: int) -> None:
        dev = self._current_device()
        self._online = None
        if dev is None:
            self.status_lbl.setText("● لا يوجد جهاز مربوط")
            self.status_lbl.setStyleSheet("color:#6b7785;")
            self._set_controls(False)
            return
        self.status_lbl.setText("● … جاري الفحص")
        self.status_lbl.setStyleSheet("color:#6b7785;")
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
                self._ui_q.put(("err", protocol.describe_error(exc), on_err))
                return
            self._ui_q.put(("ok", result, on_ok))

        threading.Thread(target=work, daemon=True).start()

    def _drain(self) -> None:
        while True:
            try:
                kind, payload, callback = self._ui_q.get_nowait()
            except queue.Empty:
                break
            try:
                if callback is not None:
                    callback(payload)
                elif kind == "err":
                    self._status(f"✘ {payload}")
            except Exception as exc:  # noqa: BLE001
                self._status(f"✘ {exc}")

    def _conn(self) -> tuple | None:
        dev = self._current_device()
        if dev is None:
            QMessageBox.information(self, "جهاز التحكم",
                                    "لم يتم ربط جهاز بعد — اضغط «🔎 بحث» أولاً.")
            return None
        return (str(dev.get("host")), int(dev.get("port") or PORT),
                str(dev.get("code") or ""))

    def _ping(self, silent: bool = False) -> None:
        if self._ping_inflight:
            return
        conn = self._conn() if not silent else None
        if not silent and conn is None:
            return
        if silent:
            dev = self._current_device()
            if dev is None:
                return
            conn = (str(dev.get("host")), int(dev.get("port") or PORT),
                    str(dev.get("code") or ""))
        host, port, code = conn
        self._ping_inflight = True
        self._async(lambda: protocol.call(host, port, code, "ping", timeout=5),
                    on_ok=lambda data: self._ping_done(True, data),
                    on_err=lambda msg: self._ping_done(False, msg))

    def _ping_done(self, ok, info) -> None:
        self._ping_inflight = False
        was = self._online
        self._online = ok
        if ok:
            name = str(info.get("hostname") or "الجهاز")
            user = str(info.get("user") or "")
            self.status_lbl.setText(f"● متصل — {name}" + (f" ({user})" if user else ""))
            self.status_lbl.setStyleSheet("color:#1a7f37;")
            self._set_controls(True)
            if was is not True:
                self._status(f"✔ تم الاتصال بـ {name}")
        else:
            msg = str(info)
            short = msg if len(msg) <= 90 else msg[:90] + "…"
            self.status_lbl.setText(f"● غير متصل — {short}")
            self.status_lbl.setStyleSheet("color:#c62828;")
            self._set_controls(False)
            if was is True:
                self._status(f"⚠ انقطع الاتصال: {msg}")
            elif was is None:
                self._status(f"⚠ {msg}")

    # ── البحث والربط ───────────────────────────────────────────────
    def _search(self) -> None:
        self._status("… يبحث عن أجهزة على الشبكة")
        def work() -> list[dict]:
            return protocol.discover(timeout=2.0)

        def done(devices: list[dict]) -> None:
            if not devices:
                self._status("لم يُعثر على أجهزة على الشبكة")
                QMessageBox.information(
                    self, "البحث",
                    "لم يُعثر على أجهزة.\n\n"
                    "• تأكد أن الجهاز الآخر مُشغَّل وبرنامجه مفتوح\n"
                    "• تأكد أن الجهازين على نفس الشبكة\n"
                    "• أو استخدم «➕ إضافة بالعنوان» لكتابة العنوان يدوياً")
                return
            names = [f"{d['name']}  —  {d['host']}" for d in devices]
            choice, ok = QInputDialog.getItem(self, "اختر جهازاً",
                                              "الأجهزة المكتشفة:", names, 0, False)
            if not ok:
                self._status("أُلغيت عملية البحث")
                return
            idx = names.index(choice)
            picked = devices[idx]
            self._pair(picked["host"], picked["name"], int(picked.get("port") or PORT))

        self._async(work, on_ok=done)

    def _add_manual(self) -> None:
        text, ok = QInputDialog.getText(
            self, "إضافة جهاز بالعنوان",
            "عنوان الجهاز الثاني (مثال: 192.168.1.20 أو 100.64.5.7):")
        if not ok:
            return
        host = text.strip()
        if not host:
            return
        self._pair(host, host, PORT)

    def _pair(self, host: str, name: str, port: int) -> None:
        code, ok = QInputDialog.getText(
            self, "ربط الجهاز",
            f"أدخل الرمز الظاهر على شاشة «{name}» (6 أرقام):")
        if not ok:
            self._status("أُلغيت عملية الربط")
            return
        code = code.strip().replace(" ", "")
        if not code:
            self._status("لم يُدخل الرمز")
            return
        self._status(f"… جاري التحقق من الرمز ({name})")

        def done(data: dict) -> None:
            dev = {"name": name, "host": host, "port": port, "code": code}
            self._devices = [d for d in self._devices if d.get("host") != host]
            self._devices.append(dev)
            SETTINGS["devices"] = self._devices
            save_settings()
            self._rebuild_combo(select_host=host)
            self._status(f"✔ تم ربط «{name}» — يمكنك التحكم به الآن")
            QMessageBox.information(self, "تم",
                                    f"تم ربط الجهاز «{name}» بنجاح ✅")

        def failed(msg: str) -> None:
            self._status(f"✘ فشل الربط: {msg}")
            QMessageBox.warning(self, "الربط", f"فشل الربط:\n{msg}")

        self._async(lambda: protocol.call(host, port, code, "ping", timeout=6),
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
        host = dev.get("host")
        self._devices = [d for d in self._devices if d.get("host") != host]
        SETTINGS["devices"] = self._devices
        save_settings()
        self._rebuild_combo(select_first=True)
        self._status(f"✔ تم حذف الجهاز {host}")

    # ── أوامر التحكم ───────────────────────────────────────────────
    def _lock(self) -> None:
        conn = self._conn()
        if conn is None:
            return
        host, port, code = conn
        self._status("… إرسال أمر قفل الشاشة")
        self._async(lambda: protocol.call(host, port, code, "lock", timeout=10),
                    on_ok=lambda d: self._status(f"✔ {d.get('message', 'تم القفل')}"))

    def _power(self, restart: bool) -> None:
        conn = self._conn()
        if conn is None:
            return
        host, port, code = conn
        delay = self.delay_spin.value()
        action = "إعادة التشغيل" if restart else "إيقاف التشغيل"
        answer = QMessageBox.question(
            self, "تأكيد",
            f"هل تريد {action} «{host}» بعد {delay} ثانية؟\n"
            "يمكنك الإلغاء من زر «✖ إلغاء الإيقاف المجدول».",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        cmd = "restart" if restart else "shutdown"
        self._status(f"… إرسال أمر {action}")
        self._async(lambda: protocol.call(host, port, code, cmd,
                                          {"delay": delay}, timeout=10),
                    on_ok=lambda d: self._status(f"✔ {d.get('message', 'تم')}"))

    def _cancel(self) -> None:
        conn = self._conn()
        if conn is None:
            return
        host, port, code = conn
        self._async(lambda: protocol.call(host, port, code, "cancel", timeout=10),
                    on_ok=lambda d: self._status(f"✔ {d.get('message', 'تم الإلغاء')}"))

    def _refresh(self) -> None:
        if self._refreshing:
            return
        conn = self._conn()
        if conn is None:
            return
        host, port, code = conn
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

        self._async(lambda: protocol.call(host, port, code, "list_processes",
                                          timeout=20), on_ok=done, on_err=failed)

    def _fill_table(self, procs: list[dict]) -> None:
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        for proc in procs:
            row = self.table.rowCount()
            self.table.insertRow(row)
            name_item = QTableWidgetItem(str(proc.get("name") or ""))
            self.table.setItem(row, 0, name_item)
            self.table.setItem(row, 1, QTableWidgetItem(str(proc.get("pid") or "")))
            self.table.setItem(row, 2, QTableWidgetItem(str(proc.get("mem") or "")))
        self.table.setSortingEnabled(True)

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
        conn = self._conn()
        if conn is None:
            return
        host, port, code = conn

        def done(data: dict) -> None:
            killed = data.get("killed") or []
            self._status(f"✔ تم إغلاق: {', '.join(killed) if killed else name}")
            self._refresh()

        self._async(lambda: protocol.call(host, port, code, "kill",
                                          {"pid": pid}, timeout=20), on_ok=done)

    def _close_all(self) -> None:
        answer = QMessageBox.question(
            self, "إغلاق كل التطبيقات",
            "سيتم إغلاق كل تطبيقاتك المفتوحة على الجهاز الآخر\n"
            "ما عدا ويندوز وخدماته.\n\nهل تريد المتابعة؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        conn = self._conn()
        if conn is None:
            return
        host, port, code = conn
        self._status("… جاري إغلاق كل التطبيقات (قد يستغرق بضع ثوانٍ)")

        def done(data: dict) -> None:
            killed = data.get("killed") or []
            failed = data.get("failed") or []
            self._status(f"✔ تم إغلاق {len(killed)} تطبيق"
                         + (f" (تعذر {len(failed)})" if failed else ""))
            self._refresh()

        self._async(lambda: protocol.call(host, port, code, "close_user_apps",
                                          timeout=90), on_ok=done)

    # ── الإغلاق ────────────────────────────────────────────────────
    def _real_close(self) -> None:
        SETTINGS["devices"] = self._devices
        save_settings()


# ═══════════════════════════════════════════════════════════════════════
#  نقطة الدخول
# ═══════════════════════════════════════════════════════════════════════
def main() -> int:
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

    show_window(SETTINGS.get("role"))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
