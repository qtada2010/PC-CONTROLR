# -*- coding: utf-8 -*-
"""
PC-CONTROLR — وكيل التحكم (Agent)
=================================
يُشغَّل على الجهاز الثاني (الجهاز الذي تريد التحكم به) ويبقى مفتوحاً.

التشغيل:
    python agent.py                                      ← واجهة رسومية
    python agent.py --no-gui --port 8765 --password 1234 ← بدون واجهة (للخوادم)

الأوامر المدعومة من لوحة التحكم:
    إقفال الشاشة، إيقاف التشغيل، إعادة التشغيل، إلغاء الإيقاف المؤقت،
    عرض العمليات، إغلاق تطبيق محدد، إغلاق كل تطبيقات المستخدم.
"""

from __future__ import annotations

import argparse
import csv
import hmac
import io
import locale
import os
import platform
import queue
import socket
import socketserver
import subprocess
import sys
import threading
import time
import traceback

try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import (
        QApplication, QCheckBox, QFormLayout, QHBoxLayout, QLabel,
        QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
        QMessageBox,
    )
    HAS_QT = True
except Exception:  # PySide6 غير مثبَّت أو مكتبات نظام ناقصة (الوضع النصي يعمل بدونها)
    HAS_QT = False

from protocol import (
    CMD_CANCEL, CMD_CLOSE_USER_APPS, CMD_KILL, CMD_LIST_PROCESSES,
    CMD_LOCK, CMD_PING, CMD_RESTART, CMD_SHUTDOWN, DEFAULT_PORT,
    hash_password, read_message, send_message,
)
from ui_theme import STYLESHEET, load_settings, save_settings

IS_WINDOWS = platform.system() == "Windows"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
SETTINGS_NAME = "agent_settings.json"

# العمليات التي لا يُسمح بإغلاقها أبداً (نظامية + الوكيل نفسه)
PROTECTED_IMAGES = {
    "system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe",
    "services.exe", "lsass.exe", "lsm.exe", "svchost.exe", "dwm.exe",
    "fontdrvhost.exe", "sihost.exe", "taskhostw.exe", "runtimebroker.exe",
    "shellexperiencehost.exe", "startmenuexperiencehost.exe", "searchhost.exe",
    "searchindexer.exe", "textinputhost.exe", "lockapp.exe", "explorer.exe",
    "audiodg.exe", "spoolsv.exe", "msmpeng.exe", "securityhealthservice.exe",
    "systemsettings.exe", "memcompression", "idle", "system idle process",
}


class CommandError(Exception):
    """خطأ متوقع أثناء تنفيذ أمر (رسالته مناسبة للمستخدم)."""


# ═══════════════════════════════════════════════════════════════════════
#  أوامر التنفيذ على الجهاز الثانوي
# ═══════════════════════════════════════════════════════════════════════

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
    """ينفذاً أوامر ويندوز ويحول مخرجاتها إلى نص (بدون نافذة سطر أوامر)."""
    try:
        proc = subprocess.run(
            [str(a) for a in args],
            capture_output=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
    except FileNotFoundError:
        raise CommandError(f"الأمر غير موجود: {args[0]}")
    except subprocess.TimeoutExpired:
        raise CommandError("انتهت مهلة تنفيذ الأمر")
    return proc.returncode, _decode(proc.stdout), _decode(proc.stderr)


def ping_info() -> dict:
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    return {
        "hostname": socket.gethostname(),
        "user": user,
        "platform": platform.platform(),
        "time": time.time(),
        "agent_pid": os.getpid(),
    }


def lock_screen() -> dict:
    if IS_WINDOWS:
        _run(["rundll32.exe", "user32.dll,LockWorkStation"])
        return {"message": "تم إرسال الجهاز إلى شاشة القفل"}
    code, out, err = _run(["loginctl", "lock-session"])
    if code != 0:
        raise CommandError(f"تعذر إقفال الشاشة: {(err or out).strip()}")
    return {"message": "تم إرسال الجهاز إلى شاشة القفل"}


def schedule_power(delay: int, restart: bool) -> dict:
    if not IS_WINDOWS:
        raise CommandError("إيقاف التشغيل وإعادة التشغيل مدعومان على ويندوز فقط")
    delay = max(0, min(int(delay), 86400))
    action = "إعادة التشغيل" if restart else "إيقاف التشغيل"
    code, out, err = _run([
        "shutdown", "/r" if restart else "/s", "/t", str(delay),
        "/c", "PC-CONTROLR",
    ])
    if code != 0:
        detail = (out + " " + err).strip() or f"رمز الخطأ {code}"
        raise CommandError(f"فشل أمر {action}: {detail}")
    return {"message": f"تم جدولة {action} بعد {delay} ثانية", "delay": delay}


def cancel_power() -> dict:
    if not IS_WINDOWS:
        raise CommandError("إلغاء الإيقاف المؤقت مدعوم على ويندوز فقط")
    code, out, err = _run(["shutdown", "/a"])
    if code != 0:
        detail = (out + " " + err).strip() or f"رمز الخطأ {code}"
        raise CommandError(f"لم يتم إلغاء أمر الإيقاف: {detail}")
    return {"message": "تم إلغاء إيقاف/إعادة التشغيل المجدول"}


def list_processes() -> list[dict]:
    """قائمة العمليات العاملة: [{name, pid, session, mem}]."""
    procs: list[dict] = []
    if IS_WINDOWS:
        code, out, err = _run(["tasklist", "/FO", "CSV", "/NH"])
        if code != 0:
            raise CommandError(f"تعذر جلب قائمة العمليات: {(err or out).strip()}")
        for row in csv.reader(io.StringIO(out)):
            if len(row) < 5 or not row[1].strip().isdigit():
                continue
            procs.append({
                "name": row[0].strip(),
                "pid": int(row[1]),
                "session": row[2].strip(),
                "mem": row[4].strip(),
            })
    else:
        # بديل بسيط لأنظمة لينكس (للتجربة والتطوير)
        code, out, err = _run(["ps", "-eo", "pid=,comm=,rss="])
        if code != 0:
            raise CommandError(f"تعذر جلب قائمة العمليات: {(err or out).strip()}")
        for line in out.splitlines():
            parts = line.split(None, 2)
            if len(parts) < 3 or not parts[0].isdigit():
                continue
            procs.append({
                "name": os.path.basename(parts[1]),
                "pid": int(parts[0]),
                "session": "-",
                "mem": f"{int(parts[2]):,} K",
            })
    procs.sort(key=lambda p: p["name"].lower())
    return procs


def _agent_image() -> str:
    return os.path.basename(sys.argv[0]).lower()


def _is_protected(name: str) -> bool:
    name = (name or "").strip().lower()
    return name in PROTECTED_IMAGES or name == _agent_image()


def kill_process(params: dict) -> dict:
    if not IS_WINDOWS:
        raise CommandError("إغلاق العمليات مدعوم على ويندوز فقط")
    pid = params.get("pid")
    name = params.get("name")

    if pid is not None:
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            raise CommandError("معرّف عملية غير صالح")
        if pid == os.getpid():
            raise CommandError("لا يمكن إغلاق عملية الوكيل نفسه")
        found = next((p for p in list_processes() if p["pid"] == pid), None)
        if found is None:
            raise CommandError(f"لا توجد عملية بالمعرّف {pid}")
        if _is_protected(found["name"]):
            raise CommandError(f"هذه العملية محمية ولا يمكن إغلاقها: {found['name']}")
        code, out, err = _run(["taskkill", "/PID", str(pid), "/F"])
        if code != 0:
            raise CommandError(f"تعذر إغلاق العملية: {(err or out).strip()}")
        return {"killed": [f"{found['name']} ({pid})"]}

    if name:
        name = str(name).strip()
        if _is_protected(name):
            raise CommandError(f"هذه العملية محمية ولا يمكن إغلاقها: {name}")
        code, out, err = _run(["taskkill", "/IM", name, "/F"])
        if code != 0:
            raise CommandError(f"تعذر إغلاق {name}: {(err or out).strip()}")
        return {"killed": [name]}

    raise CommandError("لم يُحدد عملية للإغلاق")


def close_user_apps() -> dict:
    """
    إغلاق كل تطبيقات المستخدم المفتوحة (ما عدا العمليات النظامية،
    وخدمات ويندوز، وعملية الوكيل نفسه).
    """
    if not IS_WINDOWS:
        raise CommandError("إغلاق تطبيقات المستخدم مدعوم على ويندوز فقط")
    current_session = os.environ.get("SESSIONNAME", "Console")
    own_pid = os.getpid()
    killed: list[str] = []
    failed: list[str] = []
    skipped = 0

    for proc in list_processes():
        pid, name = proc["pid"], proc["name"]
        if pid in (0, own_pid) or _is_protected(name):
            skipped += 1
            continue
        if proc["session"] != current_session:  # خدمات/عمليات جلسات أخرى
            skipped += 1
            continue
        code, out, err = _run(["taskkill", "/PID", str(pid), "/F"], timeout=15)
        if code == 0:
            killed.append(f"{name} ({pid})")
        else:
            failed.append(f"{name} ({pid})")
    return {"killed": killed, "failed": failed, "skipped": skipped}


def handle_command(cmd: str, params: dict) -> dict:
    """يوزّع الأمر على دالة تنفيذه."""
    if cmd == CMD_PING:
        return ping_info()
    if cmd == CMD_LOCK:
        return lock_screen()
    if cmd == CMD_SHUTDOWN:
        return schedule_power(params.get("delay", 30), restart=False)
    if cmd == CMD_RESTART:
        return schedule_power(params.get("delay", 30), restart=True)
    if cmd == CMD_CANCEL:
        return cancel_power()
    if cmd == CMD_LIST_PROCESSES:
        return {"processes": list_processes()}
    if cmd == CMD_KILL:
        return kill_process(params)
    if cmd == CMD_CLOSE_USER_APPS:
        return close_user_apps()
    raise CommandError(f"أمر غير معروف: {cmd}")


# ═══════════════════════════════════════════════════════════════════════
#  خادم TCP + المصادقة + قائمة السماح
# ═══════════════════════════════════════════════════════════════════════

_FAIL_LOCK = threading.Lock()
_FAILURES: dict[str, list] = {}          # ip -> [عدد المحاولات, بداية النافذة]
_FAIL_LIMIT = 10                         # محاولات خاطئة قبل الحظر المؤقت
_FAIL_WINDOW = 300.0                     # نافذة 5 دقائق


def _record_failure(ip: str) -> None:
    now = time.time()
    with _FAIL_LOCK:
        entry = _FAILURES.get(ip)
        if entry is None or now - entry[1] > _FAIL_WINDOW:
            _FAILURES[ip] = [1, now]
        else:
            entry[0] += 1


def _is_banned(ip: str) -> bool:
    now = time.time()
    with _FAIL_LOCK:
        entry = _FAILURES.get(ip)
        if entry is None:
            return False
        if now - entry[1] > _FAIL_WINDOW:
            del _FAILURES[ip]
            return False
        return entry[0] >= _FAIL_LIMIT


def _clear_failures(ip: str) -> None:
    with _FAIL_LOCK:
        _FAILURES.pop(ip, None)


class AgentContext:
    def __init__(self, password_hash: str, whitelist: set[str] | None, log):
        self.password_hash = password_hash
        self.whitelist = whitelist
        self.log = log


class AgentHandler(socketserver.BaseRequestHandler):
    def _reply(self, ok: bool, error: str | None = None, data: dict | None = None) -> None:
        resp: dict = {"ok": ok}
        if ok:
            resp["data"] = data if data is not None else {}
        else:
            resp["error"] = error or "خطأ غير معروف"
        try:
            send_message(self.request, resp)
        except OSError:
            pass

    def handle(self) -> None:
        ctx: AgentContext = self.server.ctx  # type: ignore[attr-defined]
        ip = self.client_address[0]
        try:
            self.request.settimeout(20)
            msg = read_message(self.request)
        except Exception as exc:
            ctx.log(f"⚠ رسالة غير صالحة من {ip}: {exc}")
            return
        if msg is None:
            return

        cmd = str(msg.get("cmd") or "")

        # 1) قائمة السماح بالعناوين (إن وُجدت)
        if ctx.whitelist and ip not in ctx.whitelist:
            ctx.log(f"⚠ رفض الاتصال من {ip} (غير موجود في قائمة السماح)")
            self._reply(False, "هذا العنوان غير مسموح بالتحكم بالجهاز")
            return

        # 2) المصادقة ب كلمة المرور
        if _is_banned(ip):
            ctx.log(f"⚠ تم حظر {ip} مؤقتاً بسبب محاولات دخول كثيرة")
            self._reply(False, "تم حظر هذا العنوان مؤقتاً بسبب محاولات كثيرة")
            return
        auth = str(msg.get("auth") or "")
        if not auth.isascii() or not hmac.compare_digest(auth, ctx.password_hash):
            _record_failure(ip)
            ctx.log(f"⚠ محاولة دخول فاشلة من {ip}")
            self._reply(False, "كلمة المرور غير صحيحة")
            return
        _clear_failures(ip)

        # 3) تنفيذ الأمر
        try:
            data = handle_command(cmd, msg)
        except CommandError as exc:
            ctx.log(f"✘ {ip} | {cmd} | {exc}")
            self._reply(False, str(exc))
            return
        except Exception as exc:
            ctx.log(f"✘ {ip} | {cmd} | خطأ داخلي: {exc}")
            traceback.print_exc()
            self._reply(False, f"خطأ داخلي أثناء التنفيذ: {exc}")
            return

        ctx.log(f"✔ {ip} | تم تنفيذ: {cmd}")
        self._reply(True, data=data)


class AgentServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def create_server(port: int, ctx: AgentContext) -> AgentServer:
    server = AgentServer(("0.0.0.0", int(port)), AgentHandler)
    server.ctx = ctx  # type: ignore[attr-defined]
    return server


def parse_whitelist(text: str) -> set[str] | None:
    items = {t.strip() for t in (text or "").replace("،", ",").split(",") if t.strip()}
    return items or None


def local_ips() -> list[str]:
    """عناوين IPv4 لهذا الجهاز (لتُعرض للمستخدم ليسهل إدخالها في الجهاز الآخر)."""
    ips: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))  # لا يرسل باكتات، يحدد مسار الشبكة فقط
            ips.add(sock.getsockname()[0])
        finally:
            sock.close()
    except OSError:
        pass
    ips.discard("127.0.0.1")
    return sorted(ips)


# ═══════════════════════════════════════════════════════════════════════
#  الواجهة الرسومية للوكيل (PySide6)
# ═══════════════════════════════════════════════════════════════════════

def _startup_cmd_path() -> str | None:
    appdata = os.environ.get("APPDATA")
    if not appdata or not IS_WINDOWS:
        return None
    return os.path.join(
        appdata, "Microsoft", "Windows",
        "Start Menu", "Programs", "Startup", "PC-CONTROLR-Agent.cmd",
    )


def _write_autostart(enable: bool) -> bool:
    path = _startup_cmd_path()
    if path is None:
        return False
    if enable:
        from ui_theme import app_dir
        folder = app_dir()
        if getattr(sys, "frozen", False):
            target = f'"{sys.executable}"'
        else:
            target = f'"{sys.executable}" "{os.path.abspath(__file__)}"'
        content = f'@echo off\r\nstart "" /d "{folder}" {target}\r\n'
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
    elif os.path.exists(path):
        os.remove(path)
    return True


class AgentWindow(QWidget):
    def __init__(self, default_port: int | None = None, default_password: str | None = None):
        super().__init__()
        self.setWindowTitle("PC-CONTROLR — وكيل التحكم")
        self.resize(560, 600)
        self.setMinimumWidth(480)

        self._server: AgentServer | None = None
        self._thread: threading.Thread | None = None
        self._ui_q: queue.Queue = queue.Queue()

        self._build_ui()
        self._load_settings(default_port, default_password)

        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(100)
        self._drain_timer.timeout.connect(self._drain)
        self._drain_timer.start()

        self.log("جاهز — اضبط المنفذ وكلمة المرور ثم اضغط «تشغيل الخادم».")
        self.log(f"نظام التشغيل: {platform.platform()}")
        ips = local_ips()
        if ips:
            self.log("عناوين هذا الجهاز على الشبكة: " + ", ".join(ips))

    # ── بناء الواجهة ────────────────────────────────────────────────
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        header = QLabel("PC-CONTROLR — وكيل التحكم")
        header.setObjectName("header")
        hint = QLabel(
            "شغّل هذا البرنامج على الجهاز الثاني (المُتحكَّم به) واتركه مفتوحاً، "
            "ثم تواصل معه من لوحة التحكم على جهازك."
        )
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        root.addWidget(header)
        root.addWidget(hint)

        form = QFormLayout()
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1024, 65535)
        self.port_spin.setValue(DEFAULT_PORT)
        self.port_spin.setToolTip("منفذ الاستقبال (افتراضياً 8765)")
        form.addRow("المنفذ:", self.port_spin)

        self.pw_edit = QLineEdit()
        self.pw_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.pw_edit.setPlaceholderText("كلمة مرور لا تقل عن 4 أحرف")
        form.addRow("كلمة المرور:", self.pw_edit)

        self.whitelist_edit = QLineEdit()
        self.whitelist_edit.setPlaceholderText("اختياري: 1.2.3.4, 5.6.7.8")
        self.whitelist_edit.setToolTip(
            "إن أدخلت عناوين هنا، لن يستطيع التحكم بالجهاز سوى هذه العناوين."
        )
        form.addRow("السماح بعناوين IP:", self.whitelist_edit)
        root.addLayout(form)

        btn_row = QHBoxLayout()
        self.start_btn = QPushButton("▶ تشغيل الخادم")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.toggle_server)
        btn_row.addWidget(self.start_btn)

        self.autostart_cb = QCheckBox("تشغيل تلقائي مع ويندوز")
        self.autostart_cb.setEnabled(IS_WINDOWS)
        self.autostart_cb.setToolTip("يضيف الوكيل إلى مجلد بدء التشغيل ليعمل تلقائياً مع ويندوز.")
        self.autostart_cb.toggled.connect(self._autostart_toggled)
        btn_row.addWidget(self.autostart_cb)
        btn_row.addStretch(1)
        root.addLayout(btn_row)

        self.status_lbl = QLabel("● الخادم متوقف")
        self.status_lbl.setObjectName("status")
        self.status_lbl.setStyleSheet("color:#c62828;")
        root.addWidget(self.status_lbl)

        self.ips_lbl = QLabel("")
        self.ips_lbl.setObjectName("hint")
        self.ips_lbl.setWordWrap(True)
        root.addWidget(self.ips_lbl)
        self._refresh_ips()

        log_title = QLabel("السجل:")
        log_title.setObjectName("hint")
        root.addWidget(log_title)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(180)
        root.addWidget(self.log_view, stretch=1)

    def _refresh_ips(self) -> None:
        ips = local_ips()
        self.ips_lbl.setText(
            "عنوان هذا الجهاز (أدخله في لوحة التحكم على جهازك): "
            + ("، ".join(ips) if ips else "لم يُعثر على عنوان شبكة")
        )

    # ── السجل ───────────────────────────────────────────────────────
    def log(self, message: str) -> None:
        # آمن من أي خيط: يضع الرسالة في الطابور وقراءتها من خيط الواجهة
        self._ui_q.put(f"[{time.strftime('%H:%M:%S')}] {message}")

    def _drain(self) -> None:
        while True:
            try:
                line = self._ui_q.get_nowait()
            except queue.Empty:
                break
            self.log_view.appendPlainText(line)

    # ── الإعدادات ───────────────────────────────────────────────────
    def _load_settings(self, default_port: int | None, default_password: str | None) -> None:
        data = load_settings(SETTINGS_NAME)
        port = default_port or int(data.get("port", DEFAULT_PORT))
        self.port_spin.setValue(min(max(port, 1024), 65535))
        self.pw_edit.setText(default_password or str(data.get("password", "")))
        self.whitelist_edit.setText(str(data.get("whitelist", "")))
        path = _startup_cmd_path()
        if path and os.path.exists(path):
            self.autostart_cb.setChecked(True)

    def _save_settings(self) -> None:
        save_settings(SETTINGS_NAME, {
            "port": self.port_spin.value(),
            "password": self.pw_edit.text(),
            "whitelist": self.whitelist_edit.text().strip(),
        })

    def _autostart_toggled(self, checked: bool) -> None:
        ok = _write_autostart(checked)
        if not ok and checked:
            self.autostart_cb.setChecked(False)
            QMessageBox.warning(self, "غير متاح",
                                "التشغيل التلقائي متاح على ويندوز فقط.")
        else:
            self.log("✔ تم تفعيل التشغيل التلقائي مع ويندوز."
                     if checked else "تم إلغاء التشغيل التلقائي.")

    # ── تشغيل/إيقاف الخادم ──────────────────────────────────────────
    def toggle_server(self) -> None:
        if self._server is None:
            self.start_server()
        else:
            self.stop_server()

    def start_server(self) -> None:
        password = self.pw_edit.text()
        if len(password) < 4:
            QMessageBox.warning(self, "كلمة مرور",
                                "كلمة المرور يجب أن تتكوّن من 4 أحرف على الأقل.")
            return
        port = self.port_spin.value()
        try:
            server = create_server(port, AgentContext(
                password_hash=hash_password(password),
                whitelist=parse_whitelist(self.whitelist_edit.text()),
                log=self.log,
            ))
        except OSError as exc:
            QMessageBox.critical(self, "تعذر تشغيل الخادم",
                                 f"لا يمكن فتح المنفذ {port}:\n{exc}")
            return

        self._server = server
        self._thread = threading.Thread(target=server.serve_forever, daemon=True)
        self._thread.start()

        self.start_btn.setText("⏹ إيقاف الخادم")
        self.start_btn.setObjectName("danger")
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)
        for w in (self.port_spin, self.pw_edit, self.whitelist_edit):
            w.setEnabled(False)
        self.status_lbl.setText(f"● الخادم يعمل — المنفذ {port}")
        self.status_lbl.setStyleSheet("color:#1a7f37;")
        self._save_settings()
        self._refresh_ips()
        self.log(f"✔ الخادم يعمل ويستقبل الاتصالات على المنفذ {port}")
        self.log("اترك هذا البرنامج مفتوحاً على الجهاز الثاني.")

    def stop_server(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.shutdown()
            server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        self.start_btn.setText("▶ تشغيل الخادم")
        self.start_btn.setObjectName("primary")
        self.start_btn.style().unpolish(self.start_btn)
        self.start_btn.style().polish(self.start_btn)
        for w in (self.port_spin, self.pw_edit, self.whitelist_edit):
            w.setEnabled(True)
        self.status_lbl.setText("● الخادم متوقف")
        self.status_lbl.setStyleSheet("color:#c62828;")
        self.log("تم إيقاف الخادم.")

    def closeEvent(self, event) -> None:  # noqa: N802 (اسم Qt)
        if self._server is not None:
            self.stop_server()
        self._save_settings()
        super().closeEvent(event)


# ═══════════════════════════════════════════════════════════════════════
#  نقطة الدخول
# ═══════════════════════════════════════════════════════════════════════

def run_headless(port: int, password: str, whitelist_text: str) -> int:
    def log(message: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)

    if len(password) < 4:
        print("خطأ: كلمة المرور يجب أن تتكوّن من 4 أحرف على الأقل.", flush=True)
        return 1
    ctx = AgentContext(hash_password(password), parse_whitelist(whitelist_text), log)
    try:
        server = create_server(port, ctx)
    except OSError as exc:
        print(f"خطأ: لا يمكن فتح المنفذ {port}: {exc}", flush=True)
        return 1
    log(f"✔ الوكيل يعمل على المنفذ {port} (Ctrl+C للإيقاف)")
    ips = local_ips()
    if ips:
        log("عناوين هذا الجهاز: " + ", ".join(ips))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("تم إيقاف الوكيل.")
    finally:
        server.shutdown()
        server.server_close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="PC-CONTROLR — وكيل التحكم")
    parser.add_argument("--port", type=int, default=None, help="منفذ الاستقبال")
    parser.add_argument("--password", default=None, help="كلمة مرور الاتصال")
    parser.add_argument("--whitelist", default="", help="عناوين IP مسموحة مفصولة بفواصل")
    parser.add_argument("--no-gui", action="store_true", help="بدون واجهة رسومية")
    args = parser.parse_args()

    if args.no_gui:
        return run_headless(
            args.port or DEFAULT_PORT,
            args.password or "",
            args.whitelist,
        )

    if not HAS_QT:
        print("خطأ: لا يمكن تشغيل الواجهة الرسومية — ثبّت PySide6 بالأمر:",
              f'"{sys.executable}" -m pip install PySide6', flush=True)
        print("أو شغّل الوضع النصي: python agent.py --no-gui --password <كلمة_المرور>",
              flush=True)
        return 1

    app = QApplication(sys.argv)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    app.setStyleSheet(STYLESHEET)
    window = AgentWindow(default_port=args.port, default_password=args.password)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
