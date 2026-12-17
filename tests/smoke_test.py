# -*- coding: utf-8 -*-
"""
PC-CONTROLR — اختبار سريع وآمن
===============================
يشغّل خدمة الوكيل على منفذ محلي ويجرب: الأوامر، رفض الرمز الخاطئ،
البحث التلقائي، ثم يفتح الواجهات بدون شاشة.

التشغيل:  python tests/smoke_test.py
(لا يرسل أي أمر إيقاف حقيقي على أنظمة غير ويندوز — محمي برمجياً)
"""

from __future__ import annotations

import json
import os
import platform
import socket
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import protocol  # noqa: E402
import app as app_mod  # noqa: E402
from protocol import RemoteError  # noqa: E402

IS_WINDOWS = platform.system() == "Windows"
PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ✔ {name}")
    else:
        FAIL += 1
        print(f"  ✘ {name}  {detail}")


def test_service() -> None:
    print("\n[1] خدمة الوكيل والبروتوكول")
    logs: list[str] = []
    svc = app_mod.AgentService(code="123456", emit=logs.append,
                               port=18999, discovery_port=18998)
    svc.start()
    try:
        check("الخادم يستمع", svc.running and svc.port == 18999)

        data = protocol.call("127.0.0.1", 18999, "123456", "ping", timeout=5)
        check("ping يعيد اسم الجهاز", bool(data.get("hostname")), str(data))

        try:
            protocol.call("127.0.0.1", 18999, "000000", "ping", timeout=5)
            check("رفض الرمز الخاطئ", False, "لم يُرفض!")
        except RemoteError as exc:
            check("رفض الرمز الخاطئ", "الرمز" in str(exc), str(exc))

        data = protocol.call("127.0.0.1", 18999, "123456", "list_processes",
                             timeout=10)
        procs = data.get("processes") or []
        check("قائمة التطبيقات", len(procs) > 0, f"count={len(procs)}")

        # الرسائل الكبيرة/الخاطئة لا تُسقط الخادم
        try:
            protocol.call("127.0.0.1", 18999, "123456", "explode", timeout=5)
            check("رفض أمر غير معروف", False, "لم يُرفض!")
        except RemoteError as exc:
            check("رفض أمر غير معروف", "غير معروف" in str(exc), str(exc))

        # الإعل عن نفسه (اكتشاف UDP)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(3)
        try:
            sock.sendto(protocol.DISCOVERY_MAGIC, ("127.0.0.1", 18998))
            reply, _addr = sock.recvfrom(4096)
            info = json.loads(reply.decode("utf-8"))
            check("الإعلان عن نفسه عبر UDP",
                  info.get("app") == "PC-CONTROLR"
                  and info.get("port") == 18999, str(info))
        except (OSError, ValueError) as exc:
            check("الإعلان عن نفسه عبر UDP", False, str(exc))
        finally:
            sock.close()

        found = protocol.discover(timeout=1.0, extra_targets=("127.0.0.1",),
                                  discovery_port=18998)
        check("البحث التلقائي يجد الجهاز",
              any(d.get("host") == "127.0.0.1" and d.get("port") == 18999
                  for d in found), str(found))

        # أوامر خطرة: محمية على غير ويندوز (على ويندوز لا تُختبر لسلامة الجهاز)
        if not IS_WINDOWS:
            for cmd, params in (("shutdown", {"delay": 0}),
                                ("close_user_apps", None)):
                try:
                    protocol.call("127.0.0.1", 18999, "123456", cmd,
                                  params, timeout=5)
                    check(f"حماية {cmd} على ويندوز فقط", False, "نُفذ!")
                except RemoteError as exc:
                    check(f"حماية {cmd} على ويندوز فقط", "ويندوز" in str(exc),
                          str(exc))
    finally:
        svc.stop()
        check("إيقاف الخادم", not svc.running)


def test_gui() -> None:
    print("\n[2] الواجهات (بدون شاشة)")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception as exc:  # noqa: BLE001
        print(f"  ⚠ تم تخطي الواجهات: {exc}")
        return

    qapp = QApplication.instance() or QApplication([])

    def pump(seconds: float = 0.3) -> None:
        import time
        deadline = time.time() + seconds
        while time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.02)

    role = app_mod.RoleWindow(lambda _r: None)
    role.show()
    pump()
    check("نافذة اختيار الدور", role.isVisible())
    role._force_close = True
    role.close()

    ctrl = app_mod.ControllerWindow(lambda _r: None)
    ctrl.show()
    pump()
    check("نافذة جهاز التحكم", ctrl.isVisible())
    check("الأزرار معطّلة بلا جهاز", not ctrl.lock_btn.isEnabled())
    ctrl._ping_done(True, {"hostname": "DESKTOP-DEMO", "user": "ali"})
    check("الأزرار تُفعَّل عند الاتصال", ctrl.lock_btn.isEnabled())
    check("حالة الاتصال تعرض الجهاز", "متصل" in ctrl.status_lbl.text(),
          ctrl.status_lbl.text())
    ctrl._ping_done(False, "انتهت المهلة")
    check("الأزرار تُعطَّل عند الانقطاع", not ctrl.lock_btn.isEnabled())
    ctrl._force_close = True
    ctrl.close()

    agent = app_mod.AgentWindow(lambda _r: None)
    agent.show()
    pump()
    check("نافذة الجهاز المُتحكَّم به", agent.isVisible())
    digits = agent.code_lbl.text().replace(" ", "")
    check("رمز من 6 أرقام", len(digits) == 6 and digits.isdigit(),
          agent.code_lbl.text())
    check("خادم الوكيل يعمل تلقائياً", agent.service.running)
    check("الأيقونة والخردل لا يُسقطان", agent._tray is None or
          agent._tray.isVisible())
    agent._force_close = True
    agent.close()
    pump()
    check("إيقاف الخدمة عند الإغلاق", not agent.service.running)


def main() -> int:
    print("PC-CONTROLR — اختبار سريع")
    print(f"النظام: {platform.platform()}")
    test_service()
    test_gui()
    print(f"\nالنتيجة: {PASS} ناجح، {FAIL} فاشل")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
