# -*- coding: utf-8 -*-
"""
تحديث تلقائي من GitHub Releases
=================================
- يفحص الإصدار الأحدث مرة عند التشغيل وبعدها كل6 ساعات
- يحمّل ملف الـ EXE الجديد و يستبدله تلقائياً ثم يعيد تشغيل البرنامج
- بدون أي تدخل من المستخدم: لا نقرات، لا روابط، لا تنبيهات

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
import urllib.error
import urllib.request

APP_VERSION = "1.2.0"
REPO = "qtada2010/PC-CONTROLR"
ASSET = "PC-CONTROLR.exe"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
USER_AGENT = f"PC-CONTROLR/{APP_VERSION}"
MIN_ASSET = 10 * 1024 * 1024          # الـ EXE حوالي54MB — أدنى حد أمان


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
    with urllib.request.urlopen(req, timeout=120) as resp, \
            open(dest, "wb") as fh:
        shutil.copyfileobj(resp, fh, length=1024 * 256)
    if os.path.getsize(dest) < MIN_ASSET:
        raise OSError("ملف التحديث ناقص أو تالف")
    with open(dest, "rb") as fh:
        if fh.read(2) != b"MZ":        # توقيع ملف تنفيذي صالح
            raise OSError("ملف التحديث ليس ملف تنفيذياً صالحاً")


def _apply_and_exit(new_path: str) -> None:
    """كتابة سكربت الاستبدال + إعادة التشغيل ثم إنهاء التطبيق فوراً."""
    current = os.path.abspath(sys.executable)
    pid = os.getpid()
    bat = os.path.join(tempfile.gettempdir(), f"pcctrl-update-{pid}.bat")
    lines = [
        "@echo off",
        "chcp65001 >nul",
        ":wait",
        "timeout /t 1 /nobreak >nul",
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul',
        "if not errorlevel 1 goto wait",
        f'copy /Y "{new_path}" "{current}" >nul',
        f'start "" "{current}"',
        f'del "{new_path}" >nul 2>&1',
        'del "%~f0"',
    ]
    with open(bat, "w", encoding="utf-8", errors="replace") as fh:
        fh.write("\n".join(lines) + "\n")
    kw: dict = {}
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    subprocess.Popen([bat], cwd=os.path.dirname(bat), **kw)
    os._exit(0)


def check_and_apply(status=None, announce: bool = False) -> bool:
    """يعيد True إذا نُفّذ تحديث (والتطبيق انتهى بعده).

    announce=True يعرض رسالة عند الفحص الأول: «آخر إصدار» أو خطأ واضح.
    """
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return False                    # تطوير أو غير ويندوز: لا تحديث
    try:
        info = fetch_latest()
    except urllib.error.HTTPError as exc:
        if exc.code == 404 and status:
            status("⚠ التحديث التلقائي معطّل: اجعل المستودع عاماً (Public)")
            return False
        raise
    if not info:
        return False
    tag = str(info.get("tag_name") or "")
    if not tag or not is_newer(tag, APP_VERSION):
        if announce and status:
            status(f"✔ البرنامج محدّث — أنت على آخر إصدار ({APP_VERSION})")
        return False                    # نحن الأحدث
    url = None
    for asset in info.get("assets") or []:
        if asset.get("name") == ASSET:
            url = asset.get("browser_download_url")
            break
    if not url:
        return False
    if status:
        status(f"🔄 جاري التحديث إلى {tag} — سيُعاد التشغيل تلقائياً…")
    fd, new_path = tempfile.mkstemp(prefix="pcctrl-new-", suffix=".exe")
    os.close(fd)
    try:
        download(url, new_path)
    except Exception:
        try:
            os.unlink(new_path)
        except OSError:
            pass
        if status:
            status("⚠ تعذر التحديث الآن — ستُعاد المحاولة لاحقاً")
        return False
    if status:
        status(f"✔ اكتمل التحديث إلى {tag} — إعادة التشغيل…")
        time.sleep(1.5)                 # لعرض الرسالة قبل الإغلاق
    _apply_and_exit(new_path)
    return True


def updater_loop(status=None, first_delay: float = 2.0) -> None:
    """فحص فوري عند فتح البرنامج (بعد ثانيتين لاستقرار الواجهة)
    ثم كل30 دقيقة ما دام يعمل — للأبد."""
    if first_delay > 0:
        time.sleep(first_delay)
    first = True
    while True:
        try:
            check_and_apply(status=status, announce=first)
        except Exception:
            if first and status:
                status("⚠ تعذر فحص التحديثات — تحقق من اتصال الإنترنت")
        first = False
        time.sleep(30 * 60)
