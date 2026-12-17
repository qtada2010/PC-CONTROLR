# -*- coding: utf-8 -*-
"""
PC-CONTROLR — اختبار سريع (smoke test)
========================================
يشغّل الوكيل نصياً على منفذ محلي، ثم يجرّب:
  1) أوامر البروتوكول الآمنة (ping / list_processes / أخطاء متوقعة)
  2) رفض كلمة المرور الخاطئة وقائمة السماح
  3) الواجهة الرسومية للوكيل ولوحة التحكم (اختيارياً، بدون شاشة)

التشغيل:  python tests/smoke_test.py
لا يرسل أي أمر إيقاف/إقفال فعلي على أنظمة لينكس (محظورة برمجياً).
"""

from __future__ import annotations

import os
import platform
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import protocol  # noqa: E402
from protocol import (  # noqa: E402
    CMD_LIST_PROCESSES, CMD_LOCK, CMD_PING, CMD_SHUTDOWN, RemoteError,
)

AGENT_PORT = 18999
WHITELIST_PORT = 18997
GUI_AGENT_PORT = 18998
PASSWORD = "test1234"
IS_WINDOWS = platform.system() == "Windows"

PASS_COUNT = 0
FAIL_COUNT = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS_COUNT, FAIL_COUNT
    if condition:
        PASS_COUNT += 1
        print(f"  ✔ {name}")
    else:
        FAIL_COUNT += 1
        print(f"  ✘ {name}  {detail}")


def wait_port(port: int, timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def spawn_agent(port: int, *extra: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "agent.py"),
         "--no-gui", "--port", str(port), "--password", PASSWORD, *extra],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )


def test_protocol() -> None:
    print("\n[1] أوامر البروتوكول الأساسية")
    proc = spawn_agent(AGENT_PORT)
    try:
        check("الوكيل يستمع على المنفذ", wait_port(AGENT_PORT))

        data = protocol.call("127.0.0.1", AGENT_PORT, PASSWORD, CMD_PING, timeout=5)
        check("ping يعيد اسم الجهاز", bool(data.get("hostname")), str(data))

        data = protocol.call("127.0.0.1", AGENT_PORT, PASSWORD,
                             CMD_LIST_PROCESSES, timeout=10)
        procs = data.get("processes") or []
        check("قائمة العمليات غير فارغة", len(procs) > 0, f"count={len(procs)}")
        check("حقول العملية صحيحة",
              bool(procs) and {"name", "pid"} <= set(procs[0]), str(procs[:1]))

        # كلمة مرور خاطئة
        try:
            protocol.call("127.0.0.1", AGENT_PORT, "wrong-pass", CMD_PING, timeout=5)
            check("رفض كلمة المرور الخاطئة", False, "لم يُرفض!")
        except RemoteError as exc:
            check("رفض كلمة المرور الخاطئة", "غير صحيحة" in str(exc), str(exc))

        # أمر إغلاق عملية غير موجود (على ويندوز: يبحث عن الاسم أولاً)
        try:
            protocol.call("127.0.0.1", AGENT_PORT, PASSWORD, "kill",
                          {"pid": 999999999}, timeout=10)
            check("رفض إغلاق عملية غير موجودة", False, "لم يُرفض!")
        except RemoteError as exc:
            expected = "لا توجد" if IS_WINDOWS else "ويندوز"
            check("رفض إغلاق عملية غير موجودة", expected in str(exc), str(exc))

        # أمر غير معروف
        try:
            protocol.call("127.0.0.1", AGENT_PORT, PASSWORD, "explode", timeout=5)
            check("رفض أمر غير معروف", False, "لم يُرفض!")
        except RemoteError as exc:
            check("رفض أمر غير معروف", "غير معروف" in str(exc), str(exc))

        # على ويندوز: جدولة إيقاف ثم إلغاؤها فوراً (آمن). على لينكس: مرفوض برمجياً.
        if IS_WINDOWS:
            data = protocol.call("127.0.0.1", AGENT_PORT, PASSWORD, CMD_SHUTDOWN,
                                 {"delay": 999}, timeout=10)
            check("جدولة إيقاف التشغيل", "جدولة" in str(data.get("message", "")),
                  str(data))
            data = protocol.call("127.0.0.1", AGENT_PORT, PASSWORD, "cancel",
                                 timeout=10)
            check("إلغاء الإيقاف المؤقت", "إلغاء" in str(data.get("message", "")),
                  str(data))
        else:
            try:
                protocol.call("127.0.0.1", AGENT_PORT, PASSWORD, CMD_SHUTDOWN,
                              {"delay": 0}, timeout=5)
                check("حماية الإيقاف على لينكس", False, "نُفذ!")
            except RemoteError as exc:
                check("حماية الإيقاف على لينكس", "ويندوز" in str(exc), str(exc))
            try:
                protocol.call("127.0.0.1", AGENT_PORT, PASSWORD, "close_user_apps",
                              timeout=5)
                check("حماية إغلاق التطبيقات على لينكس", False, "نُفذ!")
            except RemoteError as exc:
                check("حماية إغلاق التطبيقات على لينكس", "ويندوز" in str(exc),
                      str(exc))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_whitelist() -> None:
    print("\n[2] قائمة السماح بالعناوين")
    proc = spawn_agent(WHITELIST_PORT, "--whitelist", "203.0.113.7")
    try:
        check("الوكيل يستمع", wait_port(WHITELIST_PORT))
        try:
            protocol.call("127.0.0.1", WHITELIST_PORT, PASSWORD, CMD_PING, timeout=5)
            check("رفض عنوان خارج القائمة", False, "لم يُرفض!")
        except RemoteError as exc:
            check("رفض عنوان خارج القائمة", "غير مسموح" in str(exc), str(exc))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_gui() -> None:
    print("\n[3] الواجهة الرسومية (بدون شاشة)")
    try:
        from PySide6.QtWidgets import QApplication
        import controller as controller_mod
        import agent as agent_mod
    except Exception as exc:  # PySide6 غير متاح — يتخطى الاختبار
        print(f"  ⚠ تم تخطي اختبار الواجهة: {exc}")
        return

    app = QApplication.instance() or QApplication([])

    def pump(seconds: float) -> None:
        deadline = time.time() + seconds
        while time.time() < deadline:
            app.processEvents()
            time.sleep(0.02)

    def wait_until(cond, timeout: float = 15.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            app.processEvents()
            if cond():
                return True
            time.sleep(0.03)
        return cond()

    # ── نافذة الوكيل ────────────────────────────────────────────────
    agent_win = agent_mod.AgentWindow(default_port=GUI_AGENT_PORT,
                                      default_password=PASSWORD)
    agent_win.show()
    pump(0.3)
    check("نافذة الوكيل تُعرض", agent_win.isVisible())
    agent_win.start_server()
    pump(0.3)
    check("تشغيل خادم الوكيل", agent_win._server is not None)
    check("حالة الخادم في الواجهة", "يعمل" in agent_win.status_lbl.text(),
          agent_win.status_lbl.text())
    check("الوكيل يستقبل اتصالاً فعلياً", wait_port(GUI_AGENT_PORT))

    # ── لوحة التحكم ────────────────────────────────────────────────
    win = controller_mod.ControllerWindow()
    win.host_edit.setText("127.0.0.1")
    win.port_spin.setValue(GUI_AGENT_PORT)
    win.pw_edit.setText(PASSWORD)
    win.show()
    pump(0.3)
    check("نافذة لوحة التحكم تُعرض", win.isVisible())

    win._do_ping()
    check("اتصال لوحة التحكم بالوكيل",
          wait_until(lambda: win._online is True, 10),
          win.status_lbl.text())
    check("حالة الاتصال تعرض اسم الجهاز", "متصل" in win.status_lbl.text(),
          win.status_lbl.text())

    win._do_refresh()
    check("تحديث قائمة العمليات في الجدول",
          wait_until(lambda: win.table.rowCount() > 0, 15),
          f"rows={win.table.rowCount()}")
    check("أعمدة الجدول مملوءة",
          bool(win.table.item(0, 0) and win.table.item(0, 0).text()))

    # فلتر البحث يخفي الصفوف غير المطابقة
    first_name = win.table.item(0, 0).text()
    win.filter_edit.setText("zzz-not-exist-zzz")
    pump(0.2)
    hidden = all(win.table.isRowHidden(r) for r in range(win.table.rowCount()))
    check("فلتر البحث يعمل", hidden)
    win.filter_edit.setText("")
    pump(0.2)

    # كلمة مرور خاطئة → حالة عدم الاتصال
    win.pw_edit.setText("bad-password")
    win._do_ping()
    check("كشف كلمة المرور الخاطئة",
          wait_until(lambda: win._online is False, 10),
          win.status_lbl.text())
    win.pw_edit.setText(PASSWORD)

    # إغلاق
    win.close()
    agent_win.close()
    pump(0.3)
    check("إيقاف خادم الوكيل عند الإغلاق", agent_win._server is None)


def main() -> int:
    print("PC-CONTROLR — اختبار سريع")
    print(f"النظام: {platform.platform()} | بايثون: {platform.python_version()}")
    test_protocol()
    test_whitelist()
    test_gui()
    print(f"\nالنتيجة: {PASS_COUNT} ناجح، {FAIL_COUNT} فاشل")
    return 1 if FAIL_COUNT else 0


if __name__ == "__main__":
    sys.exit(main())
