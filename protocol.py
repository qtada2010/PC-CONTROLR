# -*- coding: utf-8 -*-
"""
PC-CONTROLR — بروتوكول الاتصال الدائم عبر الإنترنت
====================================================
التصميم (بدون أي إعداد من المستخدم):

• الجهازين يتصلان بخادم MQTT عام (اتصال خارجي فقط) — لذلك يعملان من
  أي دولة أو شبكة: لا فتح منافذ، لا توجيه راوتر، لا برامج إضافية.
• الربط مرة واحدة برمز من 6 أرقام يظهر على الجهاز المُتحكَّم به،
  ثم يصبح الاتصال دائماً (يعيد الاتصال تلقائياً عند الانقطاع).
• أمان الرسائل: مشتقة مفتاح الجلسة من الرمز عبر PBKDF2 (300 ألف تكرار)
  وكل رسائل الجلسة مشفّرة وموقّعة (Fernet/AES).
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import threading
import time
import uuid
from typing import Callable

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from cryptography.hazmat.backends import default_backend

# ── المواضيع (Topics) ─────────────────────────────────────────────────
PAIR_PREFIX = "pcctrl/v1/pair"        # مواضيع الربط بالرمز
SESS_PREFIX = "pcctrl/v1/s"           # مواضيع الجلسة الدائمة
# في الاختبارات نخفض التكرارات لتسريع العملية (لا يؤثر على الاستخدام العادي)
PBKDF2_ITERATIONS = int(os.environ.get("PC_CONTROLR_KDF_ITERATIONS") or 300_000)

# خوادم MQTT عامة مجانية — نجرب كلها تلقائياً (أولها TLS)
BROKERS: list[tuple[str, int, bool]] = [
    ("broker.emqx.io", 8883, True),
    ("broker.emqx.io", 1883, False),
    ("broker.hivemq.com", 8883, True),
    ("broker.hivemq.com", 1883, False),
    ("test.mosquitto.org", 8883, True),
    ("test.mosquitto.org", 1883, False),
]


class RemoteError(Exception):
    """ردّ خطأ من الطرف الآخر (رمز خاطئ، أمر مرفوض...)."""


# ═══════════════════════════════════════════════════════════════════════
#  التشفير والربط
# ═══════════════════════════════════════════════════════════════════════
def _kdf(code: str, salt_hex: str, iterations: int = PBKDF2_ITERATIONS) -> bytes:
    """مشتقة 32 بايت من الرمز + ملح الجهاز (بطيء عمداً ضد التخمين)."""
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32,
                     salt=bytes.fromhex(salt_hex), iterations=iterations,
                     backend=default_backend())
    return kdf.derive(code.encode("utf-8"))


def _fernet(raw32: bytes) -> Fernet:
    import base64
    return Fernet(base64.urlsafe_b64encode(raw32))


def pairing_fernet(code: str, salt_hex: str, iterations: int = PBKDF2_ITERATIONS) -> Fernet:
    return _fernet(_kdf(code, salt_hex, iterations))


def new_session() -> dict:
    """جلسة دائمة جديدة: معرّف عشوائي + مفتاح سري بصيغة Fernet المعيارية."""
    return {"id": secrets.token_hex(12),
            "key": base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")}


def new_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def format_code(code: str) -> str:
    code = (code or "").strip()
    return f"{code[:3]} {code[3:6]}" if len(code) == 6 else code


# مواضيع الجلسة
def t_cmd(sid: str) -> str: return f"{SESS_PREFIX}/{sid}/cmd"
def t_rsp(sid: str) -> str: return f"{SESS_PREFIX}/{sid}/rsp"
def t_evt(sid: str) -> str: return f"{SESS_PREFIX}/{sid}/evt"
def t_status(sid: str) -> str: return f"{SESS_PREFIX}/{sid}/status"


def describe_error(exc: BaseException) -> str:
    if isinstance(exc, RemoteError):
        return str(exc)
    if isinstance(exc, TimeoutError):
        return "انتهت المهلة — الجهاز غير متاح حالياً"
    if isinstance(exc, ConnectionError):
        return str(exc) or "تعذر الاتصال بالجهاز"
    if isinstance(exc, OSError):
        return f"خطأ شبكة: {exc}"
    return str(exc)


# ═══════════════════════════════════════════════════════════════════════
#  ناقل الرسائل (MQTT حقيقي / وهمي للاختبار)
# ═══════════════════════════════════════════════════════════════════════
class MqttBus:
    """اتصال MQTT دائم بخوادم عامة مع إعادة محاولة تلقائية وتبديل خادم."""

    def __init__(self, brokers: list[tuple[str, int, bool]] | None = None):
        self._brokers = brokers or BROKERS
        self._subs: dict[str, None] = {}
        self._outbox: list[tuple[str, bytes, bool]] = []
        self._on_message: Callable[[str, bytes], None] | None = None
        self._on_conn: Callable[[bool], None] | None = None
        self._client = None
        self._bidx = 0
        self._stop = threading.Event()
        self._connected = threading.Event()
        self._lock = threading.Lock()
        self._sup: threading.Thread | None = None
        self._client_id = f"pcctrl-{uuid.uuid4().hex[:14]}"

    # ── واجهة مشتركة مع FakeBus ───────────────────────────────────
    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    def start(self, on_message, on_conn=None) -> None:
        self._on_message = on_message
        self._on_conn = on_conn
        self._sup = threading.Thread(target=self._supervise, daemon=True)
        self._sup.start()

    def wait_connected(self, timeout: float = 15.0) -> bool:
        return self._connected.wait(timeout)

    def stop(self) -> None:
        self._stop.set()
        try:
            if self._client is not None:
                self._client.loop_stop()
                self._client.disconnect()
        except Exception:
            pass
        self._connected.clear()

    def publish(self, topic: str, payload: bytes, retain: bool = False) -> None:
        with self._lock:
            client = self._client if self._connected.is_set() else None
            if client is None:
                self._outbox.append((topic, payload, retain))
                return
            try:
                client.publish(topic, payload, qos=1, retain=retain)
            except Exception:
                self._outbox.append((topic, payload, retain))

    def subscribe(self, topic: str) -> None:
        with self._lock:
            self._subs[topic] = None
            client = self._client if self._connected.is_set() else None
            if client is not None:
                try:
                    client.subscribe(topic, qos=1)
                except Exception:
                    pass

    def unsubscribe(self, topic: str) -> None:
        with self._lock:
            self._subs.pop(topic, None)
            client = self._client if self._connected.is_set() else None
            if client is not None:
                try:
                    client.unsubscribe(topic)
                except Exception:
                    pass

    # ── داخلي ─────────────────────────────────────────────────────
    def _supervise(self) -> None:
        from paho.mqtt import client as mqtt
        while not self._stop.is_set():
            if self._connected.is_set():
                time.sleep(1)
                continue
            host, port, tls = self._brokers[self._bidx % len(self._brokers)]
            self._bidx += 1
            tls_failed = False
            try:
                client = mqtt.Client(
                    callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                    client_id=self._client_id, protocol=mqtt.MQTTv311,
                )
                client.reconnect_delay_set(min_delay=1, max_delay=30)
                client.on_connect = self._h_connect
                client.on_disconnect = self._h_disconnect
                client.on_message = self._h_message
                if tls:
                    try:
                        import certifi
                        client.tls_set(cafile=certifi.where())
                    except Exception:
                        tls_failed = True       # جرّب المنفذ/الخادم التالي
                if not tls_failed:
                    client.connect(host, port, keepalive=45)
                    client.loop_start()
                    # انتظر نجاح الاتصال قليلاً
                    for _ in range(50):
                        if self._stop.is_set():
                            return
                        if self._connected.is_set():
                            break
                        time.sleep(0.1)
                    if not self._connected.is_set():
                        try:
                            client.loop_stop()
                            client.disconnect()
                        except Exception:
                            pass
            except Exception:
                pass
            # توقف قصير قبل كل محاولة جديدة (منع الحلقة الساخنة)
            self._stop.wait(3)

    def _flush(self) -> None:
        with self._lock:
            client = self._client
            if client is None:
                return
            for topic in list(self._subs):
                try:
                    client.subscribe(topic, qos=1)
                except Exception:
                    pass
            outbox, self._outbox = self._outbox, []
            for topic, payload, retain in outbox:
                try:
                    client.publish(topic, payload, qos=1, retain=retain)
                except Exception:
                    self._outbox.append((topic, payload, retain))

    def _h_connect(self, client, userdata, flags, reason_code, properties) -> None:
        ok = (reason_code == 0 or getattr(reason_code, "value", None) == 0)
        if not ok:
            return
        self._client = client
        self._connected.set()
        self._flush()
        if self._on_conn:
            try:
                self._on_conn(True)
            except Exception:
                pass

    def _h_disconnect(self, client, userdata, *args, **kwargs) -> None:
        self._connected.clear()
        if self._on_conn:
            try:
                self._on_conn(False)
            except Exception:
                pass

    def _h_message(self, client, userdata, msg) -> None:
        if self._on_message:
            try:
                self._on_message(msg.topic, bytes(msg.payload))
            except Exception:
                pass


class _FakeBroker:
    """«الخادم» الوهمي المشترك — يحاكي MQTT: تخزين الرسائل المحفوظة والتوجيه."""

    def __init__(self) -> None:
        self.routes: list[tuple[str, Callable[[str, bytes], None]]] = []
        self.retained: dict[str, bytes] = {}

    @staticmethod
    def match(pattern: str, topic: str) -> bool:
        p, t = pattern.split("/"), topic.split("/")
        return len(p) == len(t) and all(
            a == "+" or a == b for a, b in zip(p, t))

    def publish(self, topic: str, payload: bytes, retain: bool = False) -> None:
        if retain:
            self.retained[topic] = payload
        for pattern, cb in list(self.routes):
            if self.match(pattern, topic):
                try:
                    cb(topic, payload)
                except Exception:
                    pass


class FakeBus:
    """ناقل عميل فوق خادم وهمي مشترك — للاختبار بدون إنترنت."""

    _broker: _FakeBroker | None = None

    @classmethod
    def shared(cls) -> "FakeBus":
        """عميل جديد فوق الخادم الوهمي المشترك (كل نافذة = عميل مستقل)."""
        if cls._broker is None:
            cls._broker = _FakeBroker()
        return cls(cls._broker)

    @classmethod
    def reset_broker(cls) -> None:
        cls._broker = None

    def __init__(self, broker: _FakeBroker) -> None:
        self._broker = broker
        self._mine: list[tuple[str, Callable]] = []
        self._on_message: Callable[[str, bytes], None] | None = None
        self._on_conn: Callable[[bool], None] | None = None
        self.connected = False

    def start(self, on_message, on_conn=None) -> None:
        self._on_message = on_message
        self._on_conn = on_conn
        self.connected = True
        if on_conn:
            on_conn(True)

    def wait_connected(self, timeout: float = 15.0) -> bool:
        return self.connected

    def stop(self) -> None:
        # قطع الاتصال يزيل اشتراكات هذا العميل فقط (كما في MQTT)
        for pattern, cb in self._mine:
            try:
                self._broker.routes.remove((pattern, cb))
            except ValueError:
                pass
        self._mine.clear()
        self.connected = False

    def publish(self, topic: str, payload: bytes, retain: bool = False) -> None:
        self._broker.publish(topic, payload, retain)

    def subscribe(self, topic: str) -> None:
        if self._on_message is None:
            return
        entry = (topic, self._on_message)
        if entry not in self._mine:
            self._mine.append(entry)
            self._broker.routes.append(entry)
        # تسليم الرسائل المحفوظة المناسبة (كما يفعل MQTT عند الاشتراك)
        for rtopic, payload in list(self._broker.retained.items()):
            if _FakeBroker.match(topic, rtopic):
                try:
                    self._on_message(rtopic, payload)
                except Exception:
                    pass

    def unsubscribe(self, topic: str) -> None:
        for pattern, cb in list(self._mine):
            if pattern == topic:
                self._mine.remove((pattern, cb))
                try:
                    self._broker.routes.remove((pattern, cb))
                except ValueError:
                    pass


def new_bus():
    """ينشئ الناقل المناسب: حقيقي للاستخدام، وهمي للاختبار."""
    if os.environ.get("PC_CONTROLR_TEST_BUS") == "1":
        return FakeBus.shared()
    return MqttBus()


# ═══════════════════════════════════════════════════════════════════════
#  Relay — منطق الربط وطلبات/ردود الأوامر
# ═══════════════════════════════════════════════════════════════════════
class Relay:
    def __init__(self, bus):
        self.bus = bus
        self.session_id: str | None = None
        self.key: Fernet | None = None
        self.on_status: Callable[[bool], None] | None = None
        self.on_event: Callable[[str], None] | None = None
        self.on_conn: Callable[[bool], None] | None = None
        self._pending: dict[str, tuple[threading.Event, dict]] = {}
        self._lock = threading.Lock()
        self._pair: dict | None = None       # حالة انتظار رد الربط (controller)
        self._last_probe = 0.0
        bus.start(self._on_message, self._handle_conn)

    # ── حالة الاتصال بالخادم ──────────────────────────────────────
    def _handle_conn(self, ok: bool) -> None:
        if ok and self.session_id:
            # إعادة حجز كل الاشتراكات بعد إعادة الاتصال (MQTT نظيف Session)
            if self._is_agent:
                self.bus.subscribe(f"{PAIR_PREFIX}/+")
                self.bus.subscribe(t_cmd(self.session_id))
                self._publish_status(True)
            else:
                self.bus.subscribe(t_rsp(self.session_id))
                self.bus.subscribe(t_evt(self.session_id))
                self.bus.subscribe(t_status(self.session_id))
        if self.on_conn:
            try:
                self.on_conn(ok)
            except Exception:
                pass

    _is_agent = False

    # ── جانب الجهاز المُتحكَّم به (agent) ─────────────────────────
    def serve(self, code: str, agent_id: str, session: dict, name: str,
              on_probe=None) -> None:
        self._is_agent = True
        self._code, self._agent_id, self._agent_name = code, agent_id, name
        self._session_key_str = session["key"]
        self._on_probe_cb = on_probe
        self.session_id = session["id"]
        self.key = Fernet(session["key"])
        self.bus.subscribe(f"{PAIR_PREFIX}/+")
        self.bus.subscribe(t_cmd(self.session_id))
        self._publish_status(True)

    def set_code(self, code: str) -> None:
        self._code = code

    def _publish_status(self, online: bool) -> None:
        if self.session_id:
            self.bus.publish(t_status(self.session_id),
                             b"online" if online else b"offline", retain=True)

    # ── جانب جهاز التحكم (controller) ──────────────────────────────
    def pair(self, code: str, timeout: float = 10.0) -> dict:
        """يربط بجهاز عبر الرمز: يرسل استعلاماً ويرجع جلسة جاهزة."""
        if self._pair is not None:
            raise RemoteError("توجد محاولة ربط جارية — انتظر قليلاً")
        nonce = secrets.token_hex(16)
        topic = f"{PAIR_PREFIX}/{nonce}"
        done = threading.Event()
        result: dict = {}

        def collect(msg_topic: str, payload: bytes) -> None:
            if msg_topic != topic or not payload:
                return
            try:
                info = json.loads(payload.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return
            if info.get("app") != "PC-CONTROLR" or "enc" not in info:
                return
            salt = str(info.get("salt") or "")
            try:
                inner = json.loads(
                    pairing_fernet(code, salt).decrypt(
                        info["enc"].encode("utf-8")).decode("utf-8"))
            except (InvalidToken, ValueError, Exception):
                result["wrong_code"] = True
                return
            result.update({
                "name": str(inner.get("name") or info.get("name") or "جهاز"),
                "session_id": str(inner.get("session_id") or ""),
                "session_key": str(inner.get("session_key") or ""),
            })
            done.set()

        self._pair = {"topic": topic, "collect": collect}
        self.bus.subscribe(topic)
        if not self.bus.wait_connected(timeout=8):
            self.bus.unsubscribe(topic)
            self._pair = None
            raise ConnectionError("تعذر الاتصال بالإنترنت — أعد المحاولة")
        self.bus.publish(topic, json.dumps({
            "app": "PC-CONTROLR", "type": "probe",
        }).encode("utf-8"))

        if not done.wait(timeout):
            self.bus.unsubscribe(topic)
            self._pair = None
            if result.get("wrong_code"):
                raise RemoteError("الرمز غير صحيح")
            raise RemoteError(
                "لم يُعثر على الجهاز — تأكد أنه مفتوح ومتصل بالإنترنت "
                " وأن الرمز مطابق")
        self.bus.unsubscribe(topic)
        self._pair = None
        if not result.get("session_id"):
            raise RemoteError("الرمز غير صحيح")
        self.bind(result["session_id"], result["session_key"])
        return {"name": result["name"],
                "session_id": result["session_id"],
                "session_key": result["session_key"]}

    def bind(self, session_id: str, session_key: str) -> None:
        """يربط الجلسة الحالية (جهاز تحكم) — ويلغي اشتراك الجلسة السابقة."""
        old = self.session_id
        if old and old != session_id:
            self.bus.unsubscribe(t_cmd(old))
            self.bus.unsubscribe(t_rsp(old))
            self.bus.unsubscribe(t_evt(old))
            self.bus.unsubscribe(t_status(old))
        self.session_id = session_id
        self.key = Fernet(session_key)
        self.bus.subscribe(t_rsp(session_id))
        self.bus.subscribe(t_evt(session_id))
        self.bus.subscribe(t_status(session_id))

    # ── الأوامر ────────────────────────────────────────────────────
    def request(self, cmd: str, params: dict | None = None,
                timeout: float = 10.0) -> dict:
        if not self.session_id or self.key is None:
            raise RemoteError("لا يوجد جهاز مربوط")
        req_id = uuid.uuid4().hex[:16]
        event = threading.Event()
        box: dict = {}
        with self._lock:
            self._pending[req_id] = (event, box)
        payload = self.key.encrypt(json.dumps({
            "t": "cmd", "id": req_id, "cmd": cmd, "p": params or {},
        }, ensure_ascii=False).encode("utf-8"))
        self.bus.publish(t_cmd(self.session_id), payload)
        if not event.wait(timeout):
            with self._lock:
                self._pending.pop(req_id, None)
            raise TimeoutError("انتهت المهلة — الجهاز غير متاح أو بطيء")
        with self._lock:
            self._pending.pop(req_id, None)
        if box.get("ok"):
            return box.get("data") or {}
        raise RemoteError(str(box.get("error") or "خطأ من الجهاز"))

    def publish_event(self, text: str) -> None:
        if not self.session_id or self.key is None:
            return
        payload = self.key.encrypt(json.dumps(
            {"t": "evt", "text": text}, ensure_ascii=False).encode("utf-8"))
        self.bus.publish(t_evt(self.session_id), payload)

    # ── توزيع الرسائل الواردة ──────────────────────────────────────
    def _on_message(self, topic: str, payload: bytes) -> None:
        # 1) رسائل الربط
        if topic.startswith(PAIR_PREFIX + "/"):
            self._handle_pair(topic, payload)
            return
        if not self.session_id or self.key is None:
            return
        # 2) حالة الاتصال
        if topic == t_status(self.session_id):
            if self.on_status:
                try:
                    self.on_status(payload.strip() == b"online")
                except Exception:
                    pass
            return
        # 3) فك تشفير رسائل الجلسة
        try:
            data = json.loads(self.key.decrypt(payload).decode("utf-8"))
        except Exception:
            return
        kind = data.get("t")
        if kind == "rsp" and not self._is_agent:
            event, box = self._pending.get(str(data.get("id")), (None, None))
            if event is not None:
                box.update({"ok": bool(data.get("ok")),
                            "data": data.get("data"),
                            "error": data.get("error")})
                event.set()
        elif kind == "evt" and not self._is_agent and self.on_event:
            try:
                self.on_event(str(data.get("text") or ""))
            except Exception:
                pass
        elif kind == "cmd" and self._is_agent:
            self._handle_cmd(data)

    def _handle_pair(self, topic: str, payload: bytes) -> None:
        # استجابة controller لرسالته الخاصة
        if self._pair is not None and topic == self._pair["topic"]:
            self._pair["collect"](topic, payload)
            return
        # agent: رد على أي استعلام ربط (مع تحكم في التكرار)
        if not self._is_agent or "enc" in payload.decode("utf-8", "ignore"):
            return
        try:
            info = json.loads(payload.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return
        if info.get("app") != "PC-CONTROLR" or info.get("type") != "probe":
            return
        now = time.time()
        if now - self._last_probe < 1.5:
            return                      # حماية من إرهاق المعالج بالاستعلامات
        self._last_probe = now
        cb = getattr(self, "_on_probe_cb", None)
        if cb:
            try:
                cb()                    # تحديث الواجهة: وصل طلب ربط
            except Exception:
                pass
        salt = getattr(self, "_agent_id", "")
        try:
            enc = pairing_fernet(self._code, salt).encrypt(json.dumps({
                "session_id": self.session_id,
                "session_key": getattr(self, "_session_key_str", ""),
                "name": getattr(self, "_agent_name", ""),
            }, ensure_ascii=False).encode("utf-8")).decode("utf-8")
        except Exception:
            return
        self.bus.publish(topic, json.dumps({
            "app": "PC-CONTROLR", "v": 1, "salt": salt,
            "name": getattr(self, "_agent_name", ""), "enc": enc,
        }, ensure_ascii=False).encode("utf-8"))

    def _handle_cmd(self, data: dict) -> None:
        # التنفيذ في خيط منفصل كي لا يتعطّل الاتصال بالخادم أثناء الأمر

        def work() -> None:
            req_id = str(data.get("id") or "")
            cmd = str(data.get("cmd") or "")
            params = data.get("p") or {}
            ok, payload_obj = True, {}
            try:
                handler = getattr(self, "_cmd_handler", None)
                if handler is None:
                    raise RemoteError("الخدمة غير جاهزة")
                payload_obj = handler(cmd, params) or {}
            except Exception as exc:  # noqa: BLE001
                ok, payload_obj = False, str(exc)
            reply = {"t": "rsp", "id": req_id, "ok": ok}
            if ok:
                reply["data"] = payload_obj
            else:
                reply["error"] = payload_obj
            try:
                self.bus.publish(t_rsp(self.session_id),
                                 self.key.encrypt(json.dumps(
                                     reply, ensure_ascii=False).encode("utf-8")))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def set_cmd_handler(self, handler) -> None:
        """handler(cmd, params) -> dict — يُستدعى على جانب الجهاز المُتحكَّم به."""
        self._cmd_handler = handler
