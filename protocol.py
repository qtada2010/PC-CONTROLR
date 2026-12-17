# -*- coding: utf-8 -*-
"""
PC-CONTROLR — البروتوكول البسيط
===============================
• أوامر التحكم: JSON واحد لكل سطر عبر TCP (منفذ ثابت 8765).
• البحث التلقائي عن الأجهزة: رسالة UDP قصيرة (منفذ 8766).
• المصادقة: رمز اتصال من 6 أرقام يظهر على شاشة الجهاز المُتحكَّم به.
"""

from __future__ import annotations

import hashlib
import json
import socket
import time

PORT = 8765                  # منفذ أوامر التحكم
DISCOVERY_PORT = 8766        # منفذ البحث التلقائي (UDP)
DISCOVERY_MAGIC = b"PC-CONTROLR-DISCOVER"
ENCODING = "utf-8"
MAX_MSG = 4 * 1024 * 1024


class RemoteError(Exception):
    """ردّ خطأ من الجهاز الآخر (رمز خاطئ، أمر مرفوض...)."""


def auth_hash(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def encode(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode(ENCODING)


def read_msg(sock: socket.socket) -> dict | None:
    """يقرأ رسالة JSON واحدة تنتهي بـ \\n، أو None إذا أُغلق الاتصال."""
    buf = bytearray()
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            if not buf:
                return None
            raise ConnectionError("انتهى الاتصال قبل اكتمال الرسالة")
        buf.extend(chunk)
        if len(buf) > MAX_MSG:
            raise ValueError("الرسالة كبيرة جداً")
        nl = buf.find(b"\n")
        if nl != -1:
            try:
                obj = json.loads(bytes(buf[:nl]).decode(ENCODING))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("رسالة غير صالحة") from exc
            if not isinstance(obj, dict):
                raise ValueError("رسالة غير صالحة")
            return obj


def send_msg(sock: socket.socket, obj: dict) -> None:
    sock.sendall(encode(obj))


def call(host: str, port: int, code: str, cmd: str,
         params: dict | None = None, timeout: float = 8.0) -> dict:
    """يرسل أمراً واحداً ويعيد بيانات الرد، أو يرمي RemoteError عند الفشل."""
    msg: dict = {"auth": auth_hash(code), "cmd": cmd}
    if params:
        msg.update(params)
    with socket.create_connection((str(host), int(port)), timeout=timeout) as sock:
        sock.settimeout(timeout)
        send_msg(sock, msg)
        resp = read_msg(sock)
    if resp is None:
        raise ConnectionError("لم يصل أي رد من الجهاز الآخر")
    if not resp.get("ok"):
        raise RemoteError(str(resp.get("error") or "خطأ غير معروف"))
    data = resp.get("data")
    return data if isinstance(data, dict) else {}


def describe_error(exc: BaseException) -> str:
    """رسالة خطأ عربية بسيطة للمستخدم."""
    if isinstance(exc, RemoteError):
        return str(exc)
    if isinstance(exc, ConnectionRefusedError):
        return "الجهاز غير متاح — تأكد أنه مُشغَّل وعلى نفس الشبكة"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "انتهت مهلة الاتصال — تحقق من الشبكة أو من العنوان"
    if isinstance(exc, ConnectionResetError):
        return "انقطع الاتصال"
    if isinstance(exc, (ConnectionError, OSError)):
        return f"تعذر الوصول إلى الجهاز: {exc}"
    return str(exc)


def discover(timeout: float = 2.0, extra_targets: tuple = (),
             discovery_port: int = DISCOVERY_PORT) -> list[dict]:
    """
    يبحث تلقائياً عن أجهزة PC-CONTROLR على الشبكة المحلية.
    يُرجع قائمة: [{"name": ..., "host": ..., "port": ...}]
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(timeout)
        for target in ("255.255.255.255", *extra_targets):
            try:
                sock.sendto(DISCOVERY_MAGIC, (target, discovery_port))
            except OSError:
                continue
        found: dict[str, dict] = {}
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                break
            sock.settimeout(left)
            try:
                data, addr = sock.recvfrom(4096)
            except (socket.timeout, TimeoutError, OSError):
                break
            try:
                info = json.loads(data.decode(ENCODING, "replace"))
            except ValueError:
                continue
            if info.get("app") == "PC-CONTROLR" and info.get("name"):
                found[addr[0]] = {
                    "name": str(info["name"]),
                    "host": addr[0],
                    "port": int(info.get("port") or PORT),
                }
        return sorted(found.values(), key=lambda d: d["name"].lower())
    finally:
        sock.close()


def local_ips() -> list[str]:
    """عناوين IPv4 لهذا الجهاز (تُعرض على شاشة الجهاز المُتحكَّم به)."""
    ips: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))  # لا يرسل باكتات — يحدد مسار الشبكة فقط
            ips.add(sock.getsockname()[0])
        finally:
            sock.close()
    except OSError:
        pass
    ips.discard("127.0.0.1")
    return sorted(ips)
