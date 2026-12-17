# -*- coding: utf-8 -*-
"""
تحديث تلقائي صامت تماماً من GitHub Releases
=============================================
- فحص فوري عند فتح البرنامج (بعد ثانيتين) ثم كل30 دقيقة
- تحميل + استبدال ذاتي + إعادة تشغيل — **بدون أي رسالة أو إنذار**
- الملف الجديد يُ.stage بجانب البرنامج (نفس القرص) لاستبدال موثوق،
  وسكربت الاستبدال يعيد المحاولة5 مرات ثم يشغّل النسخة القديمة إن فشل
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

APP_VERSION = "1.5.0"
REPO = "qtada2010/PC-CONTROLR"
ASSET = "PC-CONTROLR.exe"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
USER_AGENT = f"PC-CONTROLR/{APP_VERSION}"
MIN_ASSET = 10 * 1024 * 1024          # الـ EXE حوالي55MB — أدنى حد أمان


def parse_version(text: str) -> tuple[int, ...]:
    """\"v1.2.3\" أو \"1.2\" → (1, 2, 3)"""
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


def fetch_latest() -> dict | None:
    req = urllib.request.Request(
        LATEST_URL,
        headers={"User-Agent": USER_AGENT,
                 "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data if isinstance(data, dict) else None


def download(url: str, dest: str) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=180) as resp, \
            open(dest, "wb") as fh:
        shutil.copyfileobj(resp, fh, length=1024 * 256)
    if os.path.getsize(dest) < MIN_ASSET:
        raise OSError("incomplete download")
    with open(dest, "rb") as fh:
        if fh.read(2) != b"MZ":        # توقيع ملف تنفيذي صالح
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


def _apply_and_exit(new_path: str) -> None:
    """كتابة سكربت الاستبدال الصامت ثم إنهاء التطبيق فوراً."""
    current = os.path.abspath(sys.executable)
    pid = os.getpid()
    bat = os.path.join(tempfile.gettempdir(), f"pcctrl-update-{pid}.bat")
    lines = [
        "@echo off",
        # انتظر خروج البرنامج الحالي تماماً
        ":wait",
        "timeout /t 1 /nobreak >nul",
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul',
        "if not errorlevel 1 goto wait",
        # استبدال مع إعادة محاولة5 مرات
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


def check_and_apply() -> bool:
    """يعيد True إذا نُفّذ تحديث (والتطبيق انتهى بعده). صامت تماماً."""
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return False                    # تطوير أو غير ويندوز: لا تحديث
    try:
        info = fetch_latest()
        if not info:
            return False
        tag = str(info.get("tag_name") or "")
        if not tag or not is_newer(tag, APP_VERSION):
            return False                # نحن الأحدث
        url = None
        for asset in info.get("assets") or []:
            if asset.get("name") == ASSET:
                url = asset.get("browser_download_url")
                break
        if not url:
            return False
        stage = _stage_path(os.path.abspath(sys.executable))
        try:
            download(url, stage)
        except Exception:
            try:
                os.unlink(stage)
            except OSError:
                pass
            return False                # صمت + إعادة محاولة لاحقاً
        _apply_and_exit(stage)
        return True
    except Exception:
        return False                    # أي خطأ: صمت تام


def updater_loop(first_delay: float = 2.0) -> None:
    """فحص فوري عند فتح البرنامج ثم كل30 دقيقة — للأبد وبدون صوت."""
    if first_delay > 0:
        time.sleep(first_delay)
    while True:
        try:
            check_and_apply()
        except Exception:
            pass
        time.sleep(30 * 60)
