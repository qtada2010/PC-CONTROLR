# -*- coding: utf-8 -*-
"""
PC-CONTROLR — اختبار شامل وآمن (بدون إنترنت وبدون أوامر خطرة)
===============================================================
يختبر: التشفير، الربط بالرمز6 أرقام، الأوامر، رفض الرمز الخاطئ،
وواجهات البرنامج (بدون شاشة) بربط حقيقي عبر ناقل وهمي.

التشغيل:  python tests/smoke_test.py
"""

from __future__ import annotations

import os
import platform
import sys
import time

# طباعة UTF-8 آمنة على ويندوز (وإلا تفشل الطباعة العربية)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# يجب ضبطها قبل استيراد protocol
os.environ["PC_CONTROLR_TEST_BUS"] = "1"
os.environ["PC_CONTROLR_KDF_ITERATIONS"] = "1000"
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


def fresh_broker() -> None:
    protocol.FakeBus.reset_broker()


def test_crypto() -> None:
    print("\n[1] التشفير والجلسة")
    import json
    from cryptography.fernet import Fernet, InvalidToken

    s1, s2 = protocol.new_session(), protocol.new_session()
    check("جلستان مختلفتان", s1["id"] != s2["id"])
    try:
        Fernet(s1["key"])
        check("صيغة مفتاح Fernet صحيحة", True)
    except Exception as exc:  # noqa: BLE001
        check("صيغة مفتاح Fernet صحيحة", False, str(exc))

    f = protocol.pairing_fernet("123456", "aabbccdd11223344")
    token = f.encrypt(json.dumps({"x": 1}).encode())
    check("تشفير/فك تشفير بالرمز", json.loads(f.decrypt(token))["x"] == 1)
    try:
        protocol.pairing_fernet("654321", "aabbccdd11223344").decrypt(token)
        check("رفض رمز خاطئ", False, "قبِل الرمز الخاطئ!")
    except InvalidToken:
        check("رفض رمز خاطئ", True)


def test_pair_and_commands() -> None:
    print("\n[2] الربط بالأوامر عبر الناقل الوهمي")
    fresh_broker()

    agent_relay = protocol.Relay(protocol.FakeBus.shared())
    agent_relay.set_cmd_handler(app_mod.handle_command)
    session = protocol.new_session()
    agent_relay.serve(code="123456", agent_id="aabbccdd11223344",
                      session=session, name="TEST-PC")
    check("الوكيل يستمع للاستعلامات", True)

    ctrl = protocol.Relay(protocol.FakeBus.shared())
    paired = ctrl.pair("123456", timeout=5)
    check("الربط بالرمز الصحيح", paired.get("name") == "TEST-PC", str(paired))
    check("جلسة مطابقة للوكيل", paired.get("session_id") == session["id"])

    data = ctrl.request("ping", timeout=5)
    check("أمر ping", bool(data.get("hostname")), str(data))

    data = ctrl.request("list_processes", timeout=10)
    procs = data.get("processes") or []
    check("أمر عرض التطبيقات", len(procs) > 0, f"count={len(procs)}")

    try:
        ctrl.request("explode", timeout=5)
        check("رفض أمر غير معروف", False, "نُفذ!")
    except RemoteError as exc:
        check("رفض أمر غير معروف", "غير معروف" in str(exc), str(exc))

    # رمز خاطئ (بعد فترة الحماية من الاستعلامات1.5 ثانية)
    time.sleep(1.6)
    ctrl2 = protocol.Relay(protocol.FakeBus.shared())
    try:
        ctrl2.pair("000000", timeout=4)
        check("رفض رمز خاطئ عند الربط", False, "نُفذ!")
    except RemoteError as exc:
        check("رفض رمز خاطئ عند الربط", "الرمز" in str(exc), str(exc))

    # بدون وكيل على الإطلاق
    fresh_broker()
    ctrl3 = protocol.Relay(protocol.FakeBus.shared())
    try:
        ctrl3.pair("123456", timeout=2)
        check("انتهت المهلة بلا وكيل", False, "نُفذ!")
    except RemoteError as exc:
        check("انتهت المهلة بلا وكيل", "لم يُعثر" in str(exc), str(exc))

    if not IS_WINDOWS:
        # أوامر خطرة محمية على غير ويندوز
        for cmd, params in (("shutdown", {"delay": 0}),
                            ("close_user_apps", None)):
            try:
                ctrl.request(cmd, params, timeout=5)
                check(f"حماية {cmd}", False, "نُفذ!")
            except (RemoteError, TimeoutError) as exc:
                check(f"حماية {cmd}", "ويندوز" in str(exc), str(exc))

    # انقطاع الوكيل → مهلة
    agent_relay.bus.stop()
    try:
        ctrl.request("ping", timeout=2)
        check("كشف انقطاع الوكيل", False, "نُفذ!")
    except (TimeoutError, RemoteError, ConnectionError):
        check("كشف انقطاع الوكيل", True)


def test_gui() -> None:
    print("\n[3] الواجهات وربط حقيقي بين النافذتين")
    try:
        from PySide6.QtWidgets import QApplication
    except Exception as exc:  # noqa: BLE001
        print(f"  ⚠ تم تخطي الواجهات: {exc}")
        return

    fresh_broker()
    qapp = QApplication.instance() or QApplication([])

    # منع أي نافذة حوار من التعليق في وضع الاختبار (بدون شاشة)
    from PySide6.QtWidgets import QMessageBox
    QMessageBox.information = lambda *a, **k: QMessageBox.StandardButton.Ok
    QMessageBox.warning = lambda *a, **k: QMessageBox.StandardButton.Ok
    QMessageBox.critical = lambda *a, **k: QMessageBox.StandardButton.Ok
    QMessageBox.question = lambda *a, **k: QMessageBox.StandardButton.Yes

    def pump(seconds: float = 0.3) -> None:
        deadline = time.time() + seconds
        while time.time() < deadline:
            qapp.processEvents()
            time.sleep(0.02)

    def wait_until(cond, timeout: float = 15.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            qapp.processEvents()
            if cond():
                return True
            time.sleep(0.03)
        return cond()

    role = app_mod.RoleWindow(lambda _r: None)
    role.show()
    pump()
    check("نافذة اختيار الدور", role.isVisible())
    role._force_close = True
    role.close()

    ctrl = app_mod.ControllerWindow(lambda _r: None)
    ctrl.show()
    pump(0.5)
    check("نافذة جهاز التحكم", ctrl.isVisible())
    check("الأزرار معطّلة بلا جهاز", not ctrl.lock_btn.isEnabled())
    check("رسالة ترحيب عربية", "اربط" in ctrl.line_lbl.text(),
          ctrl.line_lbl.text())

    # زر إعادة الاتصال + مانع النسخ المكرر
    check("زر إعادة الاتصال موجود", hasattr(ctrl, "reconnect_btn"))
    ctrl._reconnect()
    pump(0.1)
    check("إعادة اتصال بلا جهاز تعطي توجيهاً",
          "لا يوجد جهاز" in ctrl.line_lbl.text(), ctrl.line_lbl.text())
    check("مانع نسخة مكررة (تجاهل خارج ويندوز)",
          app_mod._acquire_single_instance() is True)

    agent = app_mod.AgentWindow(lambda _r: None)
    agent.show()
    pump(0.5)
    check("نافذة الجهاز المُتحكَّم به", agent.isVisible())
    code = (app_mod.SETTINGS.get("code") or "").strip()
    check("رمز من 6 أرقام", len(code) == 6 and code.isdigit(), code)
    check("الوكيل يستمع تلقائياً", agent.relay is not None)

    # ربط حقيقي عبر الناقل الوهمي
    ctrl._pair_with_code(code)
    check("الربط ينجح بين النافذتين",
          wait_until(lambda: ctrl.device_combo.count() >= 1, 15),
          f"devices={ctrl.device_combo.count()}")
    check("الحالة: متصل", wait_until(lambda: ctrl._online is True, 15),
          ctrl.status_lbl.text())
    check("الأزرار تُفعَّل بعد الربط", ctrl.lock_btn.isEnabled())
    check("اسم الجهاز الظاهر", "متصل" in ctrl.status_lbl.text(),
          ctrl.status_lbl.text())

    # جدول التطبيقات
    ctrl._refresh()
    check("تحديث جدول التطبيقات",
          wait_until(lambda: ctrl.table.rowCount() > 0, 20),
          f"rows={ctrl.table.rowCount()}")

    # شريط البحث
    if ctrl.table.rowCount() > 0:
        target = ctrl.table.item(0, 0).text()
        ctrl.search_edit.setText(target)
        pump(0.15)
        rows = range(ctrl.table.rowCount())
        names_ok = all(
            ctrl.table.isRowHidden(r)
            or target.lower() in ctrl.table.item(r, 0).text().lower()
            for r in rows)
        check("شريط البحث يفلتر القائمة",
              names_ok and not ctrl.table.isRowHidden(0))
        ctrl.search_edit.setText("")
        pump(0.15)
        check("إفراغ البحث يعيد كل الصفوف",
              all(not ctrl.table.isRowHidden(r)
                  for r in range(ctrl.table.rowCount())))

    # رمز خاطئ عبر الواجهة
    ctrl._pair_with_code("999999")
    pump(0.2)
    check("رفض رمز خاطئ في الواجهة",
          wait_until(lambda: "فشل" in ctrl.line_lbl.text()
                      or "الرمز" in ctrl.line_lbl.text(), 15),
          ctrl.line_lbl.text())

    # إغلاق فعلي
    ctrl._force_close = True
    ctrl.close()
    agent._force_close = True
    agent.close()
    pump(0.3)
    check("إيقاف ناقل الوكيل عند الإغلاق", not agent.bus.connected)


def test_updater() -> None:
    print("\n[4] منطق التحديث التلقائي")
    import updater
    check("إصدار أحدث يُكتشف", updater.is_newer("v1.2.0", "1.1.0"))
    check("نفس الإصدار ليس جديداً", not updater.is_newer("v1.1.0", "1.1.0"))
    check("إصدار أقدم ليس جديداً", not updater.is_newer("v1.0.0", "1.1.0"))
    check("إصدار بنهايات قصيرة", updater.is_newer("1.1.1", "1.1"))
    check("صيغة قراءة النسخة", updater.parse_version("v2.3.4") == (2, 3, 4))
    check("لا تحديث في وضع التطوير", not updater.check_and_apply())


def test_protection() -> None:
    print("\n[5] حماية تطبيقات ويندوز وبدء التشغيل")
    check("استخراج exe من مسار مقتبس",
          app_mod._exe_names_from_command(
              r'"C:\Program Files\Foo\foo.exe" --min') == {"foo.exe"})
    check("استخراج exe من مسار غير مقتبس",
          app_mod._exe_names_from_command(r"C:\Tools\bar.exe -x") == {"bar.exe"})
    prot = app_mod.protected_images()
    needed = {"svchost.exe", "csrss.exe", "winlogon.exe", "userinit.exe",
              "explorer.exe", "dwm.exe"}
    check("حماية عمليات ويندوز الأساسية", needed <= prot,
          str(needed - prot))
    check("قائمة بدء التشغيل تُقرأ بلا خطأ",
          isinstance(app_mod._startup_images(), set))
    check("رفض إغلاق عملية محمية", app_mod._is_protected("explorer.exe"))
    check("السماح بإغلاق تطبيق عادي",
          not app_mod._is_protected("somegame.exe"))


def test_exit_protection() -> None:
    print("\n[6] حماية الخروج بكلمة مرور + الحارس")
    rec = app_mod.hash_exit_password("سري123")
    check("حفظ والتحقق من كلمة صحيحة",
          app_mod.verify_exit_password("سري123", rec))
    check("رفض كلمة خاطئة", not app_mod.verify_exit_password("خطأ", rec))
    check("رفض سجل تالف",
          not app_mod.verify_exit_password("x", {"salt": "!!"}))
    check("وضع إلغاء التثبيت آمن في التطوير", app_mod._uninstall_mode() == 0)
    check("الحارس يتخطى غير ويندوز", app_mod._watchdog_main() == 0)
    check("مسار علم الإغلاق الشرعي",
          app_mod.EXIT_REQ.endswith("PC-CONTROLR-exit.req"))


def test_rules() -> None:
    print("\n[7] الحظر وحدود الوقت وقائمة التطبيقات")
    procs = app_mod.list_processes()
    check("قائمة التطبيقات فيها معرّفات واسم تنفيذ",
          len(procs) > 0 and all("pid" in p and "proc" in p for p in procs),
          f"n={len(procs)}")
    pid = procs[0]["pid"]
    result = app_mod.handle_command("block_app", {"pid": pid})
    name = result.get("blocked")
    check("تسجيل حظر تطبيق", bool(name), str(result))
    rules = app_mod.handle_command("get_rules", {})
    check("ظهور الحظر في القواعد", name in (rules.get("blocked") or []))
    result = app_mod.handle_command("set_limit", {"pid": pid, "minutes": 30})
    check("تحديد30 دقيقة", result.get("minutes") == 30, str(result))
    rules = app_mod.handle_command("get_rules", {})
    check("ظهور حد الوقت في القواعد", name in (rules.get("limits") or {}))
    try:
        app_mod.handle_command("set_limit", {"pid": pid, "minutes": 0})
        check("رفض مدة0", False, "نُفذت!")
    except app_mod.CommandError:
        check("رفض مدة0", True)
    all_apps = app_mod.handle_command("list_all_apps", {})
    apps = all_apps.get("apps") or []
    procs = [a.get("proc") for a in apps]
    check("كل التطبيقات: قائمة موحّدة بلا تكرار",
          len(apps) > 0 and len(procs) == len(set(procs))
          and all(a.get("name") and a.get("proc") for a in apps),
          f"n={len(apps)}")
    inst = app_mod.handle_command("list_installed", {})
    check("المثبّتة على ويندوز فقط (هنا فارغة/مدعومة)",
          isinstance(inst.get("apps"), list))
    app_mod.handle_command("remove_rule", {"name": name})
    rules = app_mod.handle_command("get_rules", {})
    check("إزالة القاعدتين معاً",
          name not in (rules.get("blocked") or [])
          and name not in (rules.get("limits") or {}))


def test_update_ui() -> None:
    print("\n[8] تحديثات يدوية + قائمة التنظيم ☰")
    cw = app_mod.ControllerWindow(lambda: None)
    aw = app_mod.AgentWindow(lambda: None)
    check("زر التحديث موجود في الطرفين",
          getattr(cw, "upd_btn", None) is not None
          and getattr(aw, "upd_btn", None) is not None)
    check("الشريط الجانبي (Nexus) موجود في الطرفين",
          getattr(cw, "nav_home", None) is not None
          and getattr(cw, "nav_control", None) is not None
          and getattr(aw, "nav_main", None) is not None)
    # طبقة القفل الرمادية
    r = app_mod.handle_command("lock", {})
    check("أمر القفل = رسالة بلا قفل ويندوز",
          "تم قفل الشاشة" in str(r.get("message", "")), str(r))
    aw._show_lock_overlay()
    ov = aw._lock_overlay
    check("طبقة القفل تظهر", ov is not None)
    if ov is not None:
        texts = " ".join(l.text() for l in ov.findChildren(app_mod.QLabel))
        check("رسالة القفل كما طلبها",
              "تم غلق الجهاز من قبل الجهاز الاساسي" in texts, texts[:80])
        check("زر الخروج بكلمة مرور", "كلمة مرور" in ov.unlock_btn.text())
        ov.close()
        check("لا يُغلق بدون كلمة مرور", aw._lock_overlay is not None)
        aw._close_lock_overlay()
        check("الإغلاق الصحيح يزيل الطبقة", aw._lock_overlay is None)
    # تحديث تلقائي كل 3 ثوانٍ + الحفاظ على الاختيار
    check("التحديث التلقائي كل 3 ثوانٍ",
          aw._auto_timer.isActive() and aw._auto_timer.interval() == 3000,
          f"interval={aw._auto_timer.interval()}")
    cb = cw.block_combo
    apps2 = [{"name": "أ", "proc": "a.exe"}, {"name": "ب", "proc": "b.exe"}]
    cw._rebuild_app_combo(cb, apps2)
    check("إعادة البناء تملأ القائمة", cb.count() >= 3, str(cb.count()))
    cb.setCurrentIndex(cb.findData("b.exe"))
    cw._rebuild_app_combo(cb, apps2)
    check("الاختيار محفوظ بعد التحديث",
          cb.currentData() == "b.exe", str(cb.currentData()))
    iss = open("build_installer.iss", encoding="utf-8").read()
    check("المُثبّت يسأل عن مجلد الحفظ", "DisableDirPage=no" in iss)
    check("تنظيف ملفات التحديث العالقة",
          callable(getattr(app_mod, "_cleanup_stale_updates", None)))
    app_mod._cleanup_stale_updates()     # تنفيذ فعلي بلا خطأ
    upd_src = open("updater.py", encoding="utf-8").read()
    check("سكربت التحديث يحمي الحروف غير الإنجليزية",
          "chcp 65001" in upd_src and "_short_path" in upd_src)
    fn = open("app.py", encoding="utf-8").read().split("def settings_path")[1][:900]
    check("الإعدادات في مجلد المستخدم الثابت (يبقى عبر التحديثات)",
          "LOCALAPPDATA" in fn)
    check("مؤشر التحديث الدائري جاهز (بلا نوافذ)",
          callable(getattr(app_mod, "SpinnerWidget", None))
          and callable(getattr(cw, "_show_update_overlay", None))
          and "Nexus" in app_mod.STYLESHEET)
    check("دالة الفحص اليدوي جاهزة",
          callable(getattr(cw, "_check_updates_interactive", None))
          and callable(getattr(aw, "_check_updates_interactive", None)))
    # زر الفتح من المتحكم + بوابة التحديث قبل الربط
    check("زر فتح الشاشة في المتحكم",
          getattr(cw, "unlock_btn", None) is not None)
    r = app_mod.handle_command("unlock", {})
    check("فتح بلا قفل = رسالة مناسبة",
          "غير مقفلة" in str(r.get("message", "")), str(r))
    aw._show_lock_overlay()
    r = app_mod.handle_command("unlock", {})
    check("أمر الفتح يعمل أثناء القفل",
          "تم فتح" in str(r.get("message", "")), str(r))
    aw._ui_q.put(("unlock", None, None))
    aw._drain()
    check("الطبقة انغلقت بأمر المتحكم",
          aw._lock_overlay is None and not app_mod.LOCK_ACTIVE)
    saved_p = app_mod.SETTINGS.pop("paired", None)
    saved_d = app_mod.SETTINGS.pop("devices", None)
    check("التحديث ينتظر اكتمال الربط", not app_mod._can_apply_update())
    app_mod.SETTINGS["paired"] = True
    check("بعد الربط يُسمح بالتحديث", app_mod._can_apply_update())
    app_mod.SETTINGS.pop("paired", None)
    if saved_p is not None:
        app_mod.SETTINGS["paired"] = saved_p
    if saved_d is None:
        app_mod.SETTINGS.pop("devices", None)
    else:
        app_mod.SETTINGS["devices"] = saved_d
    aw._run_command("ping", {})
    check("أول أمر من المتحكم يفعّل التحديث الصامت",
          app_mod.SETTINGS.get("paired") is True)
    app_mod.SETTINGS.pop("paired", None)
    if saved_p is not None:
        app_mod.SETTINGS["paired"] = saved_p
    import inspect as _insp
    import updater as _upd
    check("حلقة التحديث تقبل بوابة can_apply",
          "can_apply" in _insp.signature(_upd.updater_loop).parameters)
    # الشاشة الرئيسية + الأقسام + قائمة التطبيقات المرتبطة
    check("الشاشة الرئيسية هي الافتراضية",
          getattr(cw, "stack", None) is not None
          and cw.stack.currentIndex() == 0)
    check("قائمة التطبيقات المرتبطة موجودة",
          getattr(cw, "devices_list", None) is not None)
    cw._rebuild_combo(select_first=True)
    check("المزامنة: عدد المرتبطين = عدد القائمة",
          cw.devices_list.count() == cw.device_combo.count(),
          f"{cw.devices_list.count()} vs {cw.device_combo.count()}")
    cw._goto_control()
    check("الانتقال لصفحة التحكم", cw.stack.currentIndex() == 1)
    cw._goto_close()
    check("صفحة إغلاق التطبيقات منفصلة", cw.stack.currentIndex() == 2)
    cw._goto_rules()
    check("صفحة القواعد هي السادسة", cw.stack.currentIndex() == 5)
    check("6 صفحات + خلفية متحركة + دوائر",
          cw.stack.count() == 6
          and callable(getattr(app_mod, "AnimatedBackground", None))
          and cw.lock_btn is not None)
    cw._goto_home()
    check("العودة للرئيسية", cw.stack.currentIndex() == 0)
    check("التصميم الجديد (Nexus) والشعار",
          "Nexus" in app_mod.STYLESHEET
          and callable(getattr(app_mod, "logo_pixmap", None))
          and app_mod.logo_pixmap(32) is not None)
    cw.delay_spin.setValue(7)
    check("حفظ مدة التأخير في الإعدادات",
          app_mod.SETTINGS.get("power_delay") == 7,
          str(app_mod.SETTINGS.get("power_delay")))
    app_mod.SETTINGS["power_delay"] = 9999
    app_mod.save_settings()
    app_mod.load_settings()
    check("تطبيع المدة إلى الحد الأقصى600",
          app_mod.SETTINGS.get("power_delay") == 600,
          str(app_mod.SETTINGS.get("power_delay")))
    cw.delay_spin.setValue(30)
    check("زر الإلغاء المجدول مشروح",
          bool(app_mod.ControllerWindow.__dict__.get("_cancel"))
          and "العدّ" in (cw.cancel_btn.toolTip() + cw.delay_spin.toolTip()
                          or ""))
    check("زر «ربط تطبيق» في الشاشة الرئيسية",
          any("ربط تطبيق" in (cw.devices_list.parentWidget() and "") + b.text()
              for b in cw.findChildren(__import__("PySide6.QtWidgets",
                                                  fromlist=["QPushButton"]).QPushButton)))
    cw.close(); aw.close()

    import updater as upd
    # اختيار الملف حسب وضع التثبيت
    orig_mode = upd.is_installed_mode
    upd.is_installed_mode = lambda: True
    check("المثبّت يختار ملف المُثبّت",
          upd.pick_asset() == "PC-CONTROLR-Setup.exe")
    upd.is_installed_mode = lambda: False
    check("المحمول يختار ملف EXE",
          upd.pick_asset() == "PC-CONTROLR.exe")
    # منطق الفحص بمزوّد وهمي (بلا شبكة)
    fake = {"tag_name": "v99.0.0", "assets": [
        {"name": "PC-CONTROLR.exe",
         "browser_download_url": "https://x/exe", "size": 55_000_000},
        {"name": "PC-CONTROLR-Setup.exe",
         "browser_download_url": "https://x/setup", "size": 57_000_000}]}
    orig_fetch = upd.fetch_latest
    upd.fetch_latest = lambda: fake
    upd.is_installed_mode = lambda: True
    info = upd.check_update()
    check("الفحص يعيد معلومات التحديث بالمُثبّت",
          bool(info) and info.get("asset") == "PC-CONTROLR-Setup.exe"
          and info.get("tag") == "v99.0.0", str(info))
    upd.is_installed_mode = lambda: False
    info = upd.check_update()
    check("الفحص يختار EXE في الوضع المحمول",
          bool(info) and info.get("asset") == "PC-CONTROLR.exe")
    upd.fetch_latest = lambda: {"tag_name": upd.APP_VERSION,
                                "assets": fake["assets"]}
    check("لا تحديث عند تطابق الإصدار", upd.check_update() is None)
    upd.fetch_latest = lambda: {"tag_name": "v99.0.0", "assets": [
        {"name": "README.md", "browser_download_url": "https://x",
         "size": 100}]}
    check("تجاهل إصدار بلا أصل صالح", upd.check_update() is None)
    upd.fetch_latest = orig_fetch
    upd.is_installed_mode = orig_mode
    # استيراد تطوري بدون تحديث (وضع التطوير)
    check("لا تحديث في وضع التطوير", upd.check_and_apply() is False)


def main() -> int:
    print("PC-CONTROLR — اختبار شامل")
    print(f"النظام: {platform.platform()}")
    test_crypto()
    test_pair_and_commands()
    test_gui()
    test_updater()
    test_protection()
    test_exit_protection()
    test_rules()
    test_update_ui()
    print(f"\nالنتيجة: {PASS} ناجح، {FAIL} فاشل")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
