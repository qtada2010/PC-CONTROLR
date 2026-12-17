# -*- coding: utf-8 -*-
"""
PC-CONTROLR — لوحة التحكم (Controller)
======================================
تُشغَّل على الجهاز الأساسي (جهازك) للتحكم بالجهاز الثاني عبر الإنترنت:
    • إقفال شاشته
    • إيقاف تشغيله / إعادة تشغيله (مع إمكانية الإلغاء)
    • عرض عملياته وإغلاق تطبيق محدد أو كل تطبيقات المستخدم

المتطلبات: يعمل الوكيل PC-CONTROLR-Agent على الجهاز الثاني.
"""

from __future__ import annotations

import queue
import sys
import threading

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

import protocol
from protocol import (
    CMD_CANCEL, CMD_CLOSE_USER_APPS, CMD_KILL, CMD_LIST_PROCESSES,
    CMD_LOCK, CMD_PING, CMD_RESTART, CMD_SHUTDOWN, DEFAULT_PORT,
    describe_error,
)
from ui_theme import STYLESHEET, load_settings, save_settings

SETTINGS_NAME = "controller_settings.json"


class NumericItem(QTableWidgetItem):
    """عنصر جدول يُفرز عددياً (لعمود المعرّف PID)."""

    def __lt__(self, other):  # noqa: D102
        try:
            return int(self.text()) < int(other.text())
        except (ValueError, TypeError, AttributeError):
            return super().__lt__(other)


class ControllerWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PC-CONTROLR — لوحة التحكم")
        self.resize(960, 700)
        self.setMinimumSize(760, 560)

        self._ui_q: queue.Queue = queue.Queue()
        self._online: bool | None = None      # None = لم يُجرَّب بعد
        self._ping_inflight = False
        self._refreshing = False

        self._build_ui()
        self._load_settings()

        self._drain_timer = QTimer(self)
        self._drain_timer.setInterval(100)
        self._drain_timer.timeout.connect(self._drain)
        self._drain_timer.start()

        self._ping_timer = QTimer(self)
        self._ping_timer.setInterval(10_000)
        self._ping_timer.timeout.connect(lambda: self._do_ping(silent=True))
        self._ping_timer.start()

        if self.host_edit.text().strip():
            QTimer.singleShot(300, self._do_ping)

    # ═══════════════════════════════════════════════════════════════
    #  بناء الواجهة
    # ═══════════════════════════════════════════════════════════════
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        header = QLabel("PC-CONTROLR — لوحة التحكم بالجهاز الآخر")
        header.setObjectName("header")
        root.addWidget(header)

        # ── الاتصال ────────────────────────────────────────────────
        conn_box = QGroupBox("الاتصال بالجهاز الثاني")
        conn = QHBoxLayout(conn_box)

        conn.addWidget(QLabel("الجهاز:"))
        self.host_edit = QLineEdit()
        self.host_edit.setPlaceholderText("مثال: 192.168.1.20 أو 100.64.5.7")
        self.host_edit.setToolTip("عنوان IP للجهاز الثاني (محلياً أو عبر الإنترنت)")
        self.host_edit.returnPressed.connect(self._do_ping)
        conn.addWidget(self.host_edit, stretch=2)

        conn.addWidget(QLabel("المنفذ:"))
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1024, 65535)
        self.port_spin.setValue(DEFAULT_PORT)
        conn.addWidget(self.port_spin)

        conn.addWidget(QLabel("كلمة المرور:"))
        self.pw_edit = QLineEdit()
        self.pw_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.pw_edit.setPlaceholderText("كلمة مرور الوكيل")
        self.pw_edit.returnPressed.connect(self._do_ping)
        conn.addWidget(self.pw_edit, stretch=2)

        self.remember_cb = QCheckBox("حفظ")
        self.remember_cb.setToolTip("حفظ كلمة المرور على هذا الجهاز")
        conn.addWidget(self.remember_cb)

        self.connect_btn = QPushButton("اتصال")
        self.connect_btn.setObjectName("primary")
        self.connect_btn.clicked.connect(self._do_ping)
        conn.addWidget(self.connect_btn)

        root.addWidget(conn_box)

        self.status_lbl = QLabel("● غير متصل")
        self.status_lbl.setObjectName("status")
        self.status_lbl.setStyleSheet("color:#c62828;")
        root.addWidget(self.status_lbl)

        # ── أزرار التحكم ───────────────────────────────────────────
        ctrl_box = QGroupBox("أزرار التحكم بالجهاز الآخر")
        ctrl = QHBoxLayout(ctrl_box)

        self.lock_btn = QPushButton("🔒 إقفال الشاشة")
        self.lock_btn.clicked.connect(self._do_lock)
        ctrl.addWidget(self.lock_btn)

        self.shutdown_btn = QPushButton("⏻ إيقاف التشغيل")
        self.shutdown_btn.setObjectName("danger")
        self.shutdown_btn.clicked.connect(lambda: self._do_power(restart=False))
        ctrl.addWidget(self.shutdown_btn)

        self.restart_btn = QPushButton("🔄 إعادة التشغيل")
        self.restart_btn.setObjectName("danger")
        self.restart_btn.clicked.connect(lambda: self._do_power(restart=True))
        ctrl.addWidget(self.restart_btn)

        self.cancel_btn = QPushButton("✖ إلغاء الإيقاف المؤقت")
        self.cancel_btn.clicked.connect(self._do_cancel)
        ctrl.addWidget(self.cancel_btn)

        ctrl.addStretch(1)

        ctrl.addWidget(QLabel("التأخير:"))
        self.delay_spin = QSpinBox()
        self.delay_spin.setRange(0, 3600)
        self.delay_spin.setValue(30)
        self.delay_spin.setSuffix(" ثانية")
        self.delay_spin.setToolTip("عدد الثواني قبل تنفيذ إيقاف/إعادة التشغيل (0 = فوري)")
        ctrl.addWidget(self.delay_spin)

        root.addWidget(ctrl_box)

        # ── التطبيقات والعمليات ────────────────────────────────────
        apps_box = QGroupBox("التطبيقات والعمليات العاملة على الجهاز الثاني")
        apps = QVBoxLayout(apps_box)

        tools = QHBoxLayout()
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("🔍 ابحث عن تطبيق...")
        self.filter_edit.textChanged.connect(self._apply_filter)
        tools.addWidget(self.filter_edit, stretch=1)

        self.refresh_btn = QPushButton("🔄 تحديث القائمة")
        self.refresh_btn.clicked.connect(self._do_refresh)
        tools.addWidget(self.refresh_btn)
        apps.addLayout(tools)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["اسم التطبيق", "المعرّف PID", "الذاكرة"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header_view = self.table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setMinimumHeight(220)
        apps.addWidget(self.table, stretch=1)

        app_btns = QHBoxLayout()
        self.kill_btn = QPushButton("✕ إغلاق التطبيق المحدد")
        self.kill_btn.setObjectName("danger")
        self.kill_btn.clicked.connect(self._do_kill_selected)
        app_btns.addWidget(self.kill_btn)

        self.close_all_btn = QPushButton("🧹 إغلاق كل تطبيقات المستخدم")
        self.close_all_btn.setObjectName("danger")
        self.close_all_btn.setToolTip(
            "يغلق كل تطبيقاتك المفتوحة ما عدا العمليات النظامية وخدمات ويندوز ووكيل التحكم."
        )
        self.close_all_btn.clicked.connect(self._do_close_all)
        app_btns.addWidget(self.close_all_btn)
        app_btns.addStretch(1)
        apps.addLayout(app_btns)

        root.addWidget(apps_box, stretch=1)

        # ── السجل ──────────────────────────────────────────────────
        log_box = QGroupBox("سجل الإجراءات")
        log_layout = QVBoxLayout(log_box)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMinimumHeight(90)
        log_layout.addWidget(self.log_view)
        clear_row = QHBoxLayout()
        clear_row.addStretch(1)
        clear_btn = QPushButton("مسح السجل")
        clear_btn.clicked.connect(self.log_view.clear)
        clear_row.addWidget(clear_btn)
        log_layout.addLayout(clear_row)
        root.addWidget(log_box)

        footer = QLabel(
            "شغّل الوكيل PC-CONTROLR-Agent على الجهاز الثاني قبل التحكم به. "
            "أوامر الإيقاف والإعادة تؤثر على الجهاز الآخر فقط."
        )
        footer.setObjectName("hint")
        footer.setWordWrap(True)
        root.addWidget(footer)

    # ═══════════════════════════════════════════════════════════════
    #  السجل والمهام غير المتزامنة
    # ═══════════════════════════════════════════════════════════════
    def _log(self, message: str) -> None:
        self.log_view.appendPlainText(f"[{self._now()}] {message}")

    @staticmethod
    def _now() -> str:
        import time
        return time.strftime("%H:%M:%S")

    def _async(self, fn, on_ok=None, on_err=None) -> None:
        """ينفذاً في خيط منفصل ثم ينادي النتيجة في خيط الواجهة."""
        def work() -> None:
            try:
                result = fn()
            except Exception as exc:  # noqa: BLE001 — نعرض كل الخطأ للمستخدم
                self._ui_q.put(("err", describe_error(exc), on_err))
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
                if kind == "ok":
                    if callback is not None:
                        callback(payload)
                else:
                    if callback is not None:
                        callback(payload)
                    else:
                        self._log(f"✘ {payload}")
            except Exception as exc:  # noqa: BLE001 — لا نريد انهيار الواجهة
                self._log(f"✘ خطأ في معالجة النتيجة: {exc}")

    # ═══════════════════════════════════════════════════════════════
    #  الاتصال وفحص الحالة
    # ═══════════════════════════════════════════════════════════════
    def _conn_params(self, warn: bool = True) -> tuple[str, int, str] | None:
        host = self.host_edit.text().strip()
        if not host:
            if warn:
                QMessageBox.warning(self, "الاتصال",
                                    "أدخل عنوان الجهاز الثاني (IP) أولاً.")
            return None
        password = self.pw_edit.text()
        if not password and warn:
            QMessageBox.warning(self, "الاتصال",
                                "أدخل كلمة مرور الوكيل أولاً.")
            return None
        return host, self.port_spin.value(), password

    def _do_ping(self, silent: bool = False) -> None:
        """
        يفحص الاتصال بالجهاز الثاني.
        silent=True للمؤقت التلقائي (بدون نوافذ تحذير عند الحقول الفارغة).
        """
        if self._ping_inflight:
            return
        host = self.host_edit.text().strip()
        password = self.pw_edit.text()
        if not host or not password:
            if not silent:
                QMessageBox.warning(
                    self, "الاتصال",
                    "أدخل عنوان الجهاز الثاني (IP) وكلمة المرور أولاً.")
            return
        port = self.port_spin.value()
        self._ping_inflight = True
        self.connect_btn.setEnabled(False)
        self.connect_btn.setText("جارٍ الاتصال...")

        def ok(data: dict) -> None:
            self._ping_inflight = False
            self.connect_btn.setEnabled(True)
            self.connect_btn.setText("اتصال")
            self._set_online(True, data)

        def err(message: str) -> None:
            self._ping_inflight = False
            self.connect_btn.setEnabled(True)
            self.connect_btn.setText("اتصال")
            self._set_online(False, message)

        self._async(lambda: protocol.call(host, port, password, CMD_PING, timeout=5),
                    on_ok=ok, on_err=err)

    def _set_online(self, online: bool, info) -> None:
        was = self._online
        self._online = online
        if online:
            hostname = str(info.get("hostname") or "جهاز")
            user = str(info.get("user") or "")
            self.status_lbl.setText(f"● متصل — {hostname}" + (f" ({user})" if user else ""))
            self.status_lbl.setStyleSheet("color:#1a7f37;")
            if was is not True:
                self._log(f"✔ تم الاتصال بالجهاز {hostname}")
        else:
            message = str(info or "")
            if len(message) > 110:
                message = message[:110] + "…"
            self.status_lbl.setText(f"● غير متصل — {message}")
            self.status_lbl.setStyleSheet("color:#c62828;")
            if was is None:
                self._log(f"⚠ تعذر الوصول إلى الجهاز: {info}")
            elif was:
                self._log(f"⚠ انقطع الاتصال: {info}")

    # ═══════════════════════════════════════════════════════════════
    #  أوامر التحكم
    # ═══════════════════════════════════════════════════════════════
    def _do_lock(self) -> None:
        params = self._conn_params()
        if params is None:
            return
        host, port, password = params

        def ok(data: dict) -> None:
            self._log(f"✔ {data.get('message', 'تم إرسال الجهاز إلى شاشة القفل')}")

        self._async(lambda: protocol.call(host, port, password, CMD_LOCK, timeout=10),
                    on_ok=ok)
        self._log("… إرسال أمر إقفال الشاشة")

    def _do_power(self, restart: bool) -> None:
        params = self._conn_params()
        if params is None:
            return
        host, port, password = params
        delay = self.delay_spin.value()
        action = "إعادة تشغيل" if restart else "إيقاف تشغيل"
        answer = QMessageBox.question(
            self, "تأكيد العملية",
            f"هل تريد {action} الجهاز «{host}» بعد {delay} ثانية؟\n\n"
            "يمكنك الإلغاء لاحقاً من زر «إلغاء الإيقاف المؤقت».",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        def ok(data: dict) -> None:
            self._log(f"✔ {data.get('message', f'تم جدولة {action}')}")

        cmd = CMD_RESTART if restart else CMD_SHUTDOWN
        self._async(lambda: protocol.call(host, port, password, cmd,
                                          {"delay": delay}, timeout=10), on_ok=ok)
        self._log(f"… إرسال أمر {action}")

    def _do_cancel(self) -> None:
        params = self._conn_params()
        if params is None:
            return
        host, port, password = params

        def ok(data: dict) -> None:
            self._log(f"✔ {data.get('message', 'تم الإلغاء')}")

        self._async(lambda: protocol.call(host, port, password, CMD_CANCEL, timeout=10),
                    on_ok=ok)
        self._log("… إرسال أمر إلغاء الإيقاف المؤقت")

    # ═══════════════════════════════════════════════════════════════
    #  العمليات والتطبيقات
    # ═══════════════════════════════════════════════════════════════
    def _do_refresh(self) -> None:
        if self._refreshing:
            return
        params = self._conn_params()
        if params is None:
            return
        host, port, password = params
        self._refreshing = True
        self.refresh_btn.setEnabled(False)
        self._log("… جاري تحديث قائمة العمليات")

        def ok(data: dict) -> None:
            self._refreshing = False
            self.refresh_btn.setEnabled(True)
            procs = data.get("processes") or []
            self._fill_table(procs)
            self._log(f"✔ العمليات العاملة: {len(procs)}")

        def err(message: str) -> None:
            self._refreshing = False
            self.refresh_btn.setEnabled(True)
            self._log(f"✘ {message}")

        self._async(lambda: protocol.call(host, port, password, CMD_LIST_PROCESSES,
                                          timeout=20), on_ok=ok, on_err=err)

    def _fill_table(self, procs: list[dict]) -> None:
        self.table.setSortingEnabled(False)
        self.table.setRowCount(0)
        for proc in procs:
            row = self.table.rowCount()
            self.table.insertRow(row)

            name_item = QTableWidgetItem(str(proc.get("name") or ""))
            name_item.setData(Qt.ItemDataRole.UserRole, int(proc.get("pid") or 0))
            self.table.setItem(row, 0, name_item)

            self.table.setItem(row, 1, NumericItem(str(proc.get("pid") or "")))
            self.table.setItem(row, 2, QTableWidgetItem(str(proc.get("mem") or "")))
        self.table.setSortingEnabled(True)
        self._apply_filter(self.filter_edit.text())

    def _apply_filter(self, text: str) -> None:
        needle = (text or "").strip().casefold()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            name = (item.text() if item else "").casefold()
            self.table.setRowHidden(row, bool(needle) and needle not in name)

    def _selected_process(self) -> tuple[int, str] | None:
        rows = {index.row() for index in self.table.selectedItems()}
        if not rows:
            QMessageBox.information(self, "التطبيقات",
                                    "اختر تطبيقاً من القائمة أولاً.")
            return None
        row = rows.pop()
        name_item = self.table.item(row, 0)
        pid_item = self.table.item(row, 1)
        if name_item is None or pid_item is None:
            return None
        return int(pid_item.text()), name_item.text()

    def _do_kill_selected(self) -> None:
        selected = self._selected_process()
        if selected is None:
            return
        pid, name = selected
        params = self._conn_params()
        if params is None:
            return
        host, port, password = params
        answer = QMessageBox.question(
            self, "تأكيد الإغلاق",
            f"هل تريد إغلاق «{name}» (PID {pid}) على الجهاز {host}؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        def ok(data: dict) -> None:
            killed = data.get("killed") or []
            self._log(f"✔ تم إغلاق: {', '.join(killed) if killed else name}")
            self._do_refresh()

        self._async(lambda: protocol.call(host, port, password, CMD_KILL,
                                          {"pid": pid}, timeout=20), on_ok=ok)
        self._log(f"… إرسال أمر إغلاق {name}")

    def _do_close_all(self) -> None:
        params = self._conn_params()
        if params is None:
            return
        host, port, password = params
        answer = QMessageBox.question(
            self, "إغلاق كل تطبيقات المستخدم",
            "سيتم إغلاق كل تطبيقاتك المفتوحة على الجهاز الثاني\n"
            "ما عدا العمليات النظامية وخدمات ويندوز ووكيل التحكم.\n\n"
            "هل تريد المتابعة؟",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        def ok(data: dict) -> None:
            killed = data.get("killed") or []
            failed = data.get("failed") or []
            self._log(f"✔ تم إغلاق {len(killed)} تطبيق")
            if killed:
                self._log("   " + "، ".join(killed))
            if failed:
                self._log(f"⚠ تعذر إغلاق {len(failed)}: " + "، ".join(failed))
            self._do_refresh()

        self._async(lambda: protocol.call(host, port, password, CMD_CLOSE_USER_APPS,
                                          timeout=90), on_ok=ok)
        self._log("… إرسال أمر إغلاق كل تطبيقات المستخدم (قد يستغرق بضع ثوانٍ)")

    # ═══════════════════════════════════════════════════════════════
    #  حفظ الإعدادات
    # ═══════════════════════════════════════════════════════════════
    def _load_settings(self) -> None:
        data = load_settings(SETTINGS_NAME)
        self.host_edit.setText(str(data.get("host", "")))
        try:
            port = int(data.get("port", DEFAULT_PORT))
        except (TypeError, ValueError):
            port = DEFAULT_PORT
        self.port_spin.setValue(min(max(port, 1024), 65535))
        remember = bool(data.get("remember_password", False))
        self.remember_cb.setChecked(remember)
        if remember:
            self.pw_edit.setText(str(data.get("password", "")))

    def _save_settings(self) -> None:
        save_settings(SETTINGS_NAME, {
            "host": self.host_edit.text().strip(),
            "port": self.port_spin.value(),
            "remember_password": self.remember_cb.isChecked(),
            "password": self.pw_edit.text() if self.remember_cb.isChecked() else "",
        })

    def closeEvent(self, event) -> None:  # noqa: N802 (اسم Qt)
        self._save_settings()
        super().closeEvent(event)


def main() -> int:
    app = QApplication(sys.argv)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(STYLESHEET)
    window = ControllerWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
