# -*- coding: utf-8 -*-
"""
تحديث تلقائي صامت تماماً من GitHub Releases
============================================
- فحص فوري عند فتح البرنامج (بعد ثانيتين) ثم كل30 دقيقة — **بدون أي رسالة**
- فحص يدوي من زر «🔄 تحديثات» — يسألك قبل التحديث (يُغلق ويعيد فتح نفسه)
- وضعان:
  * مُثبّت (يسجّله unins000.dat) → ينزّل PC-CONTROLR-Setup.exe ويشغّله
    بصمت مع /DIR إلى مجلد التطبيق الحالي — **لا استخراج لمجلد مؤقت إطلاقاً**
  * محمول (ملف EXE واحد) → يستبدل الملف كما كان سابقاً
- تحقق صارم: الحجم المطابق تماماً لحجم الأصل على GitHub + توقيع MZ
- أي خطأ شبكة يُبتلع بصمت وتُعاد المحاولة لاحقاً

يعمل فقط داخل الـ EXE المبني (sys.frozen) وعلى ويندوز.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

APP_VERSION = "2.7.0"
REPO = "qtada2010/PC-CONTROLR"
ASSET = "PC-CONTROLR.exe"                # الوضع المحمول (ملف واحد)
ASSET_SETUP = "PC-CONTROLR-Setup.exe"    # الوضع المثبّت (مُثبّت صامت)
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
USER_AGENT = f"PC-CONTROLR/{APP_VERSION}"
MIN_ASSET = 10 * 1024 * 1024          # حوالي55MB — أدنى حد أمان
EXIT_REQ = os.path.join(tempfile.gettempdir(), "PC-CONTROLR-exit.req")


def parse_version(text: str) -> tuple[int, ...]:
    """"v1.2.3" أو "1.2" → (1, 2, 3)"""
    parts: list[int] = []
    for chunk in str(text or "").strip().lstrip("vV").split("."):
        digits = ""
        for ch in chunk:
            if ch.isdigit():
                digits += ch
            else:
                break
        parts.append(int(digits) if digits else 0)
    return tuple(parts) or (0,)


def is_newer(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    n = max(len(a), len(b))
    a += (0,) * (n - len(a))
    b += (0,) * (n - len(b))
    return a > b


def is_installed_mode() -> bool:
    """True إذا كان التطبيق مثبّتاً عبر المُثبّت (unins000.dat بجانبه)."""
    try:
        return os.path.exists(os.path.join(
            os.path.dirname(os.path.abspath(sys.executable)), "unins000.dat"))
    except Exception:
        return False


def pick_asset() -> str:
    """الملف المناسب لوضع التثبيت الحالي."""
    return ASSET_SETUP if is_installed_mode() else ASSET


def fetch_latest() -> dict | None:
    req = urllib.request.Request(
        LATEST_URL,
        headers={"User-Agent": USER_AGENT,
                 "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data if isinstance(data, dict) else None


def check_update() -> dict | None:
    """فحص التحديث المتاح — يعيد المعلومات أو None (صامت تماماً).
    لا يوقّع التطبيق؛ منطق صامت/يدوي يحدده المستدعي."""
    try:
        info = fetch_latest()
        if not info:
            return None
        tag = str(info.get("tag_name") or "")
        if not tag or not is_newer(tag, APP_VERSION):
            return None                    # نحن الأحدث
        want = pick_asset()
        for asset in info.get("assets") or []:
            if asset.get("name") == want:
                url = asset.get("browser_download_url")
                size = int(asset.get("size") or 0)
                if url and size >= MIN_ASSET:
                    return {"tag": tag, "url": url, "size": size,
                            "asset": want}
        return None                        # الأصل غير منشور بعد
    except Exception:
        return None


def download(url: str, dest: str, expected: int = 0) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=300) as resp, \
            open(dest, "wb") as fh:
        shutil.copyfileobj(resp, fh, length=1024 * 256)
    got = os.path.getsize(dest)
    if got < MIN_ASSET:
        raise OSError("incomplete download")
    if expected and got != expected:
        raise OSError("size mismatch")     # حجب التنزيل الناقص/الملوّث
    with open(dest, "rb") as fh:
        if fh.read(2) != b"MZ":            # توقيع ملف تنفيذي صالح
            raise OSError("not an executable")


def _stage_path(current: str) -> str:
    """الملف الجديد يُوضع بجانب البرنامج (نفس القرص = استبدال فوري)،
    ويعود للملف المؤقت إن كانت المجلدات غير قابلة للكتابة."""
    try:
        cand = os.path.join(os.path.dirname(current) or ".",
                            "PC-CONTROLR.update.exe")
        with open(cand, "wb"):
            pass
        os.unlink(cand)
        return cand
    except OSError:
        return os.path.join(tempfile.gettempdir(),
                            f"pcctrl-new-{os.getpid()}.exe")


def _short_path(path: str) -> str:
    """المسار القصير (8.3) ASCII — يمنع تشوّه الحروف العربية/الغير
    إنجليزية عند قراءة cmd للسكربت (سبب المجلدات الغريبة)."""
    if os.name != "nt":
        return path
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetShortPathNameW(path, buf, 32768)
        if 0 < n < 32768 and buf.value:
            return buf.value
    except Exception:
        pass
    return path


def _apply_and_exit(new_path: str) -> None:
    """كتابة سكربت التحديث الصامت ثم إنهاء التطبيق فوراً."""
    current = _short_path(os.path.abspath(sys.executable))
    new_path = _short_path(new_path)
    pid = os.getpid()
    bat = os.path.join(tempfile.gettempdir(), f"pcctrl-update-{pid}.bat")
    # موافقة الحارس: خروج شرعي (التطبيق الجديد يُعاد فتحه بالسكربت)
    try:
        with open(EXIT_REQ, "w", encoding="utf-8"):
            pass
    except OSError:
        pass
    lines = [
        "@echo off",
        "@chcp 65001 >nul",     # حتى لو تعذّر المسار القصير: UTF-8 سليم
        # انتظر خروج البرنامج الحالي تماماً
        ":wait",
        "timeout /t 1 /nobreak >nul",
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul',
        "if not errorlevel 1 goto wait",
    ]
    if is_installed_mode():
        # الوضع المثبّت: تشغيل المُثبّت بصمت في نفس مجلد التطبيق ثم إعادة فتحه
        exe_dir = os.path.dirname(current)
        lines += [
            f'start /wait "" "{new_path}" /VERYSILENT /SUPPRESSMSGBOXES '
            f'/NORESTART /SP- /DIR="{exe_dir}"',
            f'del "{new_path}" >nul 2>&1',
            f'start "" "{current}"',
            'del "%~f0"',
        ]
    else:
        # الوضع المحمول: استبدال الملف مع إعادة محاولة5 مرات
        lines += [
            "set /a tries=0",
            ":copy",
            f'copy /Y "{new_path}" "{current}" >nul',
            "if not errorlevel 1 goto done",
            "set /a tries+=1",
            "if %tries% lss 5 (timeout /t 1 /nobreak >nul & goto copy)",
            # فشل الاستبدال: أبقِ البرنامج القديم وامسح الملف الجديد
            f'start "" "{current}"',
            f'del "{new_path}" >nul 2>&1',
            'del "%~f0"',
            "exit /b 1",
            ":done",
            f'del "{new_path}" >nul 2>&1',
            f'start "" "{current}"',
            'del "%~f0"',
        ]
    with open(bat, "w", encoding="utf-8", errors="replace") as fh:
        fh.write("\n".join(lines) + "\n")
    kw: dict = {}
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    subprocess.Popen([bat], cwd=os.path.dirname(bat), **kw)
    os._exit(0)


def apply_update(info: dict) -> bool:
    """تنزيل + تجهيز + إعادة تشغيل — يعيد False عند الفشل (صامت).
    عند النجاح لا يعود (os._exit داخل _apply_and_exit)."""
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return False                    # تطوير أو غير ويندوز: لا تحديث
    stage = _stage_path(os.path.abspath(sys.executable))
    try:
        download(str(info.get("url") or ""), stage,
                 int(info.get("size") or 0))
    except Exception:
        try:
            os.unlink(stage)
        except OSError:
            pass
        return False                    # صمت + إعادة محاولة لاحقاً
    _apply_and_exit(stage)
    return True


def check_and_apply() -> bool:
    """يعيد True إذا نُفّذ تحديث (والتطبيق انتهى بعده). صامت تماماً."""
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return False
    try:
        info = check_update()
        if not info:
            return False
        return apply_update(info)
    except Exception:
        return False                    # أي خطأ: صمت تام


def updater_loop(first_delay: float = 2.0, can_apply=None) -> None:
    """فحص فوري عند فتح البرنامج ثم كل30 دقيقة — للأبد وبدون صوت.
    can_apply(): بوابة اختيارية — إن أعاد False (قبل اكتمال الربط)
    يُؤجَّل التحديث ويُعاد الفحص بعد دقيقة — لا نقطع شاشة الربط."""
    if first_delay > 0:
        time.sleep(first_delay)
    while True:
        try:
            if can_apply is None or can_apply():
                check_and_apply()
                time.sleep(30 * 60)
            else:
                time.sleep(60)
        except Exception:
            time.sleep(60)
