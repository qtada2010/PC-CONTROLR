# -*- coding: utf-8 -*-
"""
PC-CONTROLR — البروتوكول المشترك بين الوكيل (الجهاز الثانوي) ولوحة التحكم (الجهاز الأساسي).

طريقة الاتصال: TCP، ورسالة JSON واحدة لكل سطر (تنتهي بـ newline).

    طلب:  {"v": 1, "auth": "<sha256 لكلمة المرور>", "cmd": "...", ...معاملات}
    رد:   {"ok": true,  "data": {...}}
          {"ok": false, "error": "..."}
"""

from __future__ import annotations

import hashlib
import json
import socket

PROTOCOL_VERSION = 1
DEFAULT_PORT = 8765
DEFAULT_TIMEOUT = 8.0
ENCODING = "utf-8"
MAX_MESSAGE_BYTES = 4 * 1024 * 1024  # 4 ميجابايت كحد أقصى لرسالة واحدة

# ── أوامر التحكم ────────────────────────────────────────────────────────
CMD_PING = "ping"                      # فحص الاتصال + معلومات الجهاز
CMD_LOCK = "lock"                      # إقفال الشاشة
CMD_SHUTDOWN = "shutdown"              # إيقاف التشغيل
CMD_RESTART = "restart"                # إعادة التشغيل
CMD_CANCEL = "cancel"                  # إلغاء إيقاف/إعادة التشغيل المجدول
CMD_LIST_PROCESSES = "list_processes"  # قائمة العمليات العاملة
CMD_KILL = "kill"                      # إغلاق عملية محددة (بالاسم أو المعرف)
CMD_CLOSE_USER_APPS = "close_user_apps"  # إغلاق كل تطبيقات المستخدم (غير النظامية)


class RemoteError(Exception):
    """ردّ خطأ من الطرف الآخر مثل كلمة مرور خاطئة أو أمر مرفوض."""


def hash_password(password: str) -> str:
    """بصمة SHA-256 لكلمة المرور (تُرسل البصمة لا النص الأصلي)."""
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def encode_message(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode(ENCODING)


def read_message(sock: socket.socket) -> dict | None:
    """يقرأ رسالة JSON واحدة تنتهي بـ \\n، ويعيد None إذا أُغلق الاتصال."""
    buf = bytearray()
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            if not buf:
                return None
            raise ConnectionError("انتهى الاتصال قبل اكتمال الرسالة")
        buf.extend(chunk)
        if len(buf) > MAX_MESSAGE_BYTES:
            raise ValueError("الرسالة كبيرة جداً")
        nl = buf.find(b"\n")
        if nl != -1:
            try:
                obj = json.loads(bytes(buf[:nl]).decode(ENCODING))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("رسالة غير صالحة من الطرف الآخر") from exc
            if not isinstance(obj, dict):
                raise ValueError("الرسالة غير صالحة")
            return obj


def send_message(sock: socket.socket, obj: dict) -> None:
    sock.sendall(encode_message(obj))


def call(host: str, port: int, password: str, cmd: str,
         params: dict | None = None, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """
    يرسل أمراً واحداً إلى الوكيل ويعيد بيانات الرد.
    يرمي RemoteError إذا رفض الطرف الآخر الأمر، أو استثناء اتصال عند الفشل.
    """
    msg: dict = {"v": PROTOCOL_VERSION, "auth": hash_password(password), "cmd": cmd}
    if params:
        msg.update(params)
    with socket.create_connection((str(host), int(port)), timeout=timeout) as sock:
        sock.settimeout(timeout)
        send_message(sock, msg)
        resp = read_message(sock)
    if resp is None:
        raise ConnectionError("لم يصل أي رد من الجهاز الآخر")
    if not resp.get("ok"):
        raise RemoteError(str(resp.get("error") or "خطأ غير معروف من الطرف الآخر"))
    data = resp.get("data")
    return data if isinstance(data, dict) else {}


def describe_error(exc: BaseException) -> str:
    """يحوّل أي استثناء إلى رسالة خطأ عربية واضحة للمستخدم."""
    if isinstance(exc, RemoteError):
        return str(exc)
    if isinstance(exc, ConnectionRefusedError):
        return ("رفض الاتصال — تأكد أن الوكيل (PC-CONTROLR-Agent) يعمل "
                "على الجهاز الثاني وأن المنفذ صحيح")
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "انتهت مهلة الاتصال — تحقق من عنوان IP واتصال الإنترنت وجدار الحماية"
    if isinstance(exc, ConnectionResetError):
        return "انقطع الاتصال أثناء التنفيذ"
    if isinstance(exc, ConnectionError):
        return f"خطأ في الاتصال: {exc}"
    if isinstance(exc, OSError):
        return f"تعذر الوصول إلى الجهاز: {exc}"
    return str(exc)
