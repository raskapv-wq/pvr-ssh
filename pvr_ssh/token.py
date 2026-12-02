"""Рутокен (и любой PKCS#11-токен) через ctypes: поиск токена, вход по PIN, создание RSA-ключа на токене,
подпись для SSH. Приватный ключ создаётся НА токене и никогда его не покидает."""
from __future__ import annotations

import base64
import ctypes
import hashlib
import os
import sys
import threading

import paramiko
from paramiko.message import Message

# ---------- типы PKCS#11 ----------
CK_ULONG = ctypes.c_ulong
CK_RV = CK_ULONG
CK_SESSION_HANDLE = CK_ULONG
CK_OBJECT_HANDLE = CK_ULONG
CK_SLOT_ID = CK_ULONG
PACK = 1 if sys.platform == "win32" else 0   # на Windows структуры PKCS#11 упакованы по 1 байту


class CK_ATTRIBUTE(ctypes.Structure):
    if PACK:
        _pack_ = 1
    _fields_ = [("type", CK_ULONG), ("pValue", ctypes.c_void_p), ("ulValueLen", CK_ULONG)]


class CK_MECHANISM(ctypes.Structure):
    if PACK:
        _pack_ = 1
    _fields_ = [("mechanism", CK_ULONG), ("pParameter", ctypes.c_void_p), ("ulParameterLen", CK_ULONG)]


class CK_VERSION(ctypes.Structure):
    if PACK:
        _pack_ = 1
    _fields_ = [("major", ctypes.c_ubyte), ("minor", ctypes.c_ubyte)]


class CK_TOKEN_INFO(ctypes.Structure):
    if PACK:
        _pack_ = 1
    _fields_ = [("label", ctypes.c_char * 32), ("manufacturerID", ctypes.c_char * 32),
                ("model", ctypes.c_char * 16), ("serialNumber", ctypes.c_char * 16), ("flags", CK_ULONG),
                ("ulMaxSessionCount", CK_ULONG), ("ulSessionCount", CK_ULONG), ("ulMaxRwSessionCount", CK_ULONG),
                ("ulRwSessionCount", CK_ULONG), ("ulMaxPinLen", CK_ULONG), ("ulMinPinLen", CK_ULONG),
                ("ulTotalPublicMemory", CK_ULONG), ("ulFreePublicMemory", CK_ULONG),
                ("ulTotalPrivateMemory", CK_ULONG), ("ulFreePrivateMemory", CK_ULONG),
                ("hardwareVersion", CK_VERSION), ("firmwareVersion", CK_VERSION), ("utcTime", ctypes.c_char * 16)]


# константы
CKU_USER = 1
CKF_RW_SESSION, CKF_SERIAL_SESSION = 2, 4
CKO_PUBLIC_KEY, CKO_PRIVATE_KEY = 2, 3
CKA_CLASS, CKA_TOKEN, CKA_PRIVATE, CKA_LABEL = 0x0, 0x1, 0x2, 0x3
CKA_KEY_TYPE, CKA_ID, CKA_SENSITIVE, CKA_SIGN, CKA_VERIFY = 0x100, 0x102, 0x103, 0x108, 0x10A
CKA_MODULUS, CKA_MODULUS_BITS, CKA_PUBLIC_EXPONENT, CKA_EXTRACTABLE = 0x120, 0x121, 0x122, 0x162
CKK_RSA = 0
CKM_RSA_PKCS_KEY_PAIR_GEN, CKM_RSA_PKCS = 0x0, 0x1
CKF_USER_PIN_COUNT_LOW, CKF_USER_PIN_FINAL_TRY, CKF_USER_PIN_LOCKED = 0x10000, 0x20000, 0x40000
CKF_TOKEN_INITIALIZED = 0x400

ERRORS = {
    0xA0: "Неверный PIN", 0xA4: "PIN заблокирован (слишком много неверных попыток)", 0xA2: "Недопустимая длина PIN",
    0xA1: "Неверный формат PIN", 0xE0: "Токен не вставлен", 0x32: "Токен извлечён", 0x30: "Ошибка устройства",
    0x101: "Нужно ввести PIN", 0xB3: "Сессия с токеном потеряна — вставьте токен заново",
    0x31: "Нехватка памяти на токене", 0x130: "Недостаточно места на токене", 0x70: "Механизм не поддерживается",
    0x5: "Общая ошибка токена", 0x6: "Функция не поддерживается", 0xE1: "Токен не распознан",
}
CKR_USER_ALREADY_LOGGED_IN = 0x100
CKR_CRYPTOKI_ALREADY_INITIALIZED = 0x191
CKR_DEVICE_GONE = {0x32, 0xE0, 0xB3, 0xB0, 0x30}

DIGEST_INFO = {
    "sha1": bytes.fromhex("3021300906052b0e03021a05000414"),
    "sha256": bytes.fromhex("3031300d060960864801650304020105000420"),
    "sha512": bytes.fromhex("3051300d060960864801650304020305000440"),
}
SSH_ALG = {"ssh-rsa": "sha1", "rsa-sha2-256": "sha256", "rsa-sha2-512": "sha512"}


class TokenError(Exception):
    def __init__(self, rv: int, where: str = ""):
        self.rv = rv
        super().__init__(ERRORS.get(rv, f"Ошибка токена 0x{rv:X}") + (f" ({where})" if where and rv not in ERRORS else ""))


def default_lib() -> str:
    if sys.platform == "win32":
        return "rtpkcs11ecp.dll"
    if sys.platform == "darwin":
        return "/Library/Frameworks/rtpkcs11ecp.framework/rtpkcs11ecp"
    return "/usr/lib/librtpkcs11ecp.so"


def _bytes(b: bytes):
    buf = ctypes.create_string_buffer(b, len(b))
    return buf, len(b)


def _bool(v: bool):
    return ctypes.c_ubyte(1 if v else 0)


class _Tmpl:
    """Шаблон атрибутов, удерживает буферы живыми."""

    def __init__(self, items):
        self.keep = []
        arr = (CK_ATTRIBUTE * len(items))()
        for i, (t, v) in enumerate(items):
            if isinstance(v, bool):
                c = _bool(v)
                self.keep.append(c)
                arr[i] = CK_ATTRIBUTE(t, ctypes.cast(ctypes.byref(c), ctypes.c_void_p), 1)
            elif isinstance(v, int):
                c = CK_ULONG(v)
                self.keep.append(c)
                arr[i] = CK_ATTRIBUTE(t, ctypes.cast(ctypes.byref(c), ctypes.c_void_p), ctypes.sizeof(c))
            else:
                b = v.encode() if isinstance(v, str) else bytes(v)
                buf, n = _bytes(b)
                self.keep.append(buf)
                arr[i] = CK_ATTRIBUTE(t, ctypes.cast(buf, ctypes.c_void_p), n)
        self.arr, self.n = arr, len(items)


class Library:
    """Драйвер PKCS#11 (один на процесс) и все вставленные токены. Токены различаются по серийному номеру."""

    def __init__(self, lib_path: str | None = None):
        self.lib_path = lib_path or default_lib()
        self.lib = None
        self.lock = threading.RLock()
        self.load_error = ""
        self.tokens: dict[str, "Token"] = {}

    def _load(self):
        if self.lib is not None:
            return True
        try:
            self.lib = ctypes.CDLL(self.lib_path)
            rv = self.lib.C_Initialize(None)
            if rv not in (0, CKR_CRYPTOKI_ALREADY_INITIALIZED):
                raise TokenError(rv, "C_Initialize")
            self.load_error = ""
            return True
        except OSError as e:
            self.lib = None
            self.load_error = (f"Не найден драйвер Рутокена ({os.path.basename(self.lib_path)}). "
                               f"Установите «Драйверы Рутокен для Windows». [{e}]")
            return False

    def devices(self) -> list["Token"]:
        """Все вставленные токены (по порядку слотов). Быстро — можно звать раз в 2–3 с."""
        with self.lock:
            if not self._load():
                return []
            n = CK_ULONG(0)
            if self.lib.C_GetSlotList(ctypes.c_ubyte(1), None, ctypes.byref(n)) != 0:
                return []
            slots = (CK_SLOT_ID * max(n.value, 1))()
            if n.value and self.lib.C_GetSlotList(ctypes.c_ubyte(1), slots, ctypes.byref(n)) != 0:
                return []
            seen, out = set(), []
            dec = lambda b: bytes(b).decode("utf-8", "replace").strip()  # noqa: E731
            for i in range(n.value):
                ti = CK_TOKEN_INFO()
                if self.lib.C_GetTokenInfo(CK_SLOT_ID(slots[i]), ctypes.byref(ti)) != 0:
                    continue
                if not (int(ti.flags) & CKF_TOKEN_INITIALIZED):     # пустой (неинициализированный) слот
                    continue
                serial = dec(ti.serialNumber)
                t = self.tokens.get(serial)
                if t is None or t.slot != slots[i]:
                    if t is not None:
                        t._reset()
                    t = self.tokens[serial] = Token(self, slots[i], serial)
                t.info = {"label": dec(ti.label), "model": dec(ti.model), "serial": serial, "flags": int(ti.flags),
                          "slot": int(slots[i]), "manufacturer": dec(ti.manufacturerID)}
                seen.add(serial)
                out.append(t)
            for serial, t in list(self.tokens.items()):
                if serial not in seen:
                    t._reset()
                    del self.tokens[serial]
            return out

    def logout_all(self):
        for t in list(self.tokens.values()):
            t.logout()

    def keys_everywhere(self, label: str) -> list[tuple["Token", dict]]:
        """Где есть ключ с таким именем: [(токен, ключ)] — читается без PIN."""
        res = []
        for t in self.devices():
            try:
                k = t.find_key(label)
            except TokenError:
                continue
            if k:
                res.append((t, k))
        return res


class Token:
    """Один токен (слот). Сессия и вход по PIN — свои у каждого токена."""

    def __init__(self, library: Library, slot: int, serial: str):
        self.L = library
        self.slot = slot
        self.serial = serial
        self.info: dict = {}
        self.session: int | None = None
        self.logged_in = False

    @property
    def lib(self):
        return self.L.lib

    @property
    def lock(self):
        return self.L.lock

    @property
    def title(self) -> str:
        i = self.info
        name = i.get("label") or i.get("model") or "Рутокен"
        return f"{name} № {self.serial}"

    def _ck(self, rv, where):
        if rv != 0:
            if rv in CKR_DEVICE_GONE:
                self._reset()
            raise TokenError(rv, where)

    def _reset(self):
        self.session = None
        self.logged_in = False

    def pin_hint(self) -> str:
        f = self.info.get("flags", 0)
        if f & CKF_USER_PIN_LOCKED:
            return "PIN заблокирован — разблокируйте токен в «Панели управления Рутокен»"
        if f & CKF_USER_PIN_FINAL_TRY:
            return "ОСТОРОЖНО: осталась последняя попытка ввода PIN"
        if f & CKF_USER_PIN_COUNT_LOW:
            return "Были неверные попытки ввода PIN"
        return ""

    def _open(self):
        if self.session is not None:
            return
        if self.serial not in {t.serial for t in self.L.devices()}:
            raise TokenError(0xE0)
        h = CK_SESSION_HANDLE()
        self._ck(self.lib.C_OpenSession(CK_SLOT_ID(self.slot), CK_ULONG(CKF_SERIAL_SESSION | CKF_RW_SESSION),
                                        None, None, ctypes.byref(h)), "C_OpenSession")
        self.session = h.value
        self.logged_in = False

    def login(self, pin: str):
        with self.lock:
            self._open()
            b = pin.encode()
            rv = self.lib.C_Login(CK_SESSION_HANDLE(self.session), CK_ULONG(CKU_USER), ctypes.c_char_p(b), CK_ULONG(len(b)))
            if rv not in (0, CKR_USER_ALREADY_LOGGED_IN):
                self._ck(rv, "C_Login")
            self.logged_in = True

    def logout(self):
        with self.lock:
            if self.session is not None and self.lib is not None:
                try:
                    self.lib.C_Logout(CK_SESSION_HANDLE(self.session))
                    self.lib.C_CloseSession(CK_SESSION_HANDLE(self.session))
                except Exception:  # noqa: BLE001
                    pass
            self._reset()

    def change_pin(self, old: str, new: str):
        with self.lock:
            self._open()
            o, n = old.encode(), new.encode()
            self._ck(self.lib.C_SetPIN(CK_SESSION_HANDLE(self.session), ctypes.c_char_p(o), CK_ULONG(len(o)),
                                       ctypes.c_char_p(n), CK_ULONG(len(n))), "C_SetPIN")

    # ---------- объекты ----------
    def _find(self, items) -> list[int]:
        t = _Tmpl(items)
        s = CK_SESSION_HANDLE(self.session)
        self._ck(self.lib.C_FindObjectsInit(s, t.arr, CK_ULONG(t.n)), "C_FindObjectsInit")
        out = []
        try:
            buf = (CK_OBJECT_HANDLE * 32)()
            while True:
                n = CK_ULONG(0)
                self._ck(self.lib.C_FindObjects(s, buf, CK_ULONG(32), ctypes.byref(n)), "C_FindObjects")
                if n.value == 0:
                    break
                out += [buf[i] for i in range(n.value)]
        finally:
            self.lib.C_FindObjectsFinal(s)
        return out

    def _attr(self, obj: int, atype: int) -> bytes | None:
        s = CK_SESSION_HANDLE(self.session)
        a = (CK_ATTRIBUTE * 1)(CK_ATTRIBUTE(atype, None, 0))
        if self.lib.C_GetAttributeValue(s, CK_OBJECT_HANDLE(obj), a, CK_ULONG(1)) != 0:
            return None
        ln = a[0].ulValueLen
        if ln in (0, CK_ULONG(-1).value):
            return b""
        buf = ctypes.create_string_buffer(ln)
        a[0].pValue = ctypes.cast(buf, ctypes.c_void_p)
        if self.lib.C_GetAttributeValue(s, CK_OBJECT_HANDLE(obj), a, CK_ULONG(1)) != 0:
            return None
        return buf.raw[:a[0].ulValueLen]

    def keys(self) -> list[dict]:
        """RSA-ключи на токене: [{'label','id','n','e','priv'}]. Открытые данные видны и без PIN."""
        with self.lock:
            self._open()
            res = {}
            for obj in self._find([(CKA_CLASS, CKO_PUBLIC_KEY), (CKA_KEY_TYPE, CKK_RSA)]):
                kid = self._attr(obj, CKA_ID) or b""
                n, e = self._attr(obj, CKA_MODULUS), self._attr(obj, CKA_PUBLIC_EXPONENT)
                if not n or not e:
                    continue
                res[kid] = {"label": (self._attr(obj, CKA_LABEL) or b"").decode("utf-8", "replace"), "id": kid,
                            "n": int.from_bytes(n, "big"), "e": int.from_bytes(e, "big"), "priv": None}
            if self.logged_in:
                for obj in self._find([(CKA_CLASS, CKO_PRIVATE_KEY), (CKA_KEY_TYPE, CKK_RSA)]):
                    kid = self._attr(obj, CKA_ID) or b""
                    if kid in res:
                        res[kid]["priv"] = obj
            return list(res.values())

    def find_key(self, label: str) -> dict | None:
        return next((k for k in self.keys() if k["label"] == label), None)

    def generate_rsa(self, label: str, bits: int = 2048) -> dict:
        """Создать ключевую пару НА токене (приватная часть не извлекаемая). Нужен вход по PIN."""
        with self.lock:
            if not self.logged_in:
                raise TokenError(0x101)
            if self.find_key(label):
                raise ValueError(f"На токене уже есть ключ «{label}»")
            kid = os.urandom(8).hex().encode()
            pub = _Tmpl([(CKA_CLASS, CKO_PUBLIC_KEY), (CKA_KEY_TYPE, CKK_RSA), (CKA_TOKEN, True), (CKA_PRIVATE, False),
                         (CKA_LABEL, label), (CKA_ID, kid), (CKA_VERIFY, True), (CKA_MODULUS_BITS, bits),
                         (CKA_PUBLIC_EXPONENT, b"\x01\x00\x01")])
            prv = _Tmpl([(CKA_CLASS, CKO_PRIVATE_KEY), (CKA_KEY_TYPE, CKK_RSA), (CKA_TOKEN, True), (CKA_PRIVATE, True),
                         (CKA_LABEL, label), (CKA_ID, kid), (CKA_SIGN, True), (CKA_SENSITIVE, True),
                         (CKA_EXTRACTABLE, False)])
            mech = CK_MECHANISM(CKM_RSA_PKCS_KEY_PAIR_GEN, None, 0)
            hp, hv = CK_OBJECT_HANDLE(), CK_OBJECT_HANDLE()
            self._ck(self.lib.C_GenerateKeyPair(CK_SESSION_HANDLE(self.session), ctypes.byref(mech), pub.arr,
                                                CK_ULONG(pub.n), prv.arr, CK_ULONG(prv.n), ctypes.byref(hp),
                                                ctypes.byref(hv)), "C_GenerateKeyPair")
            return self.find_key(label)

    def sign_pkcs1(self, priv: int, data: bytes) -> bytes:
        with self.lock:
            if not self.logged_in:
                raise TokenError(0x101)
            s = CK_SESSION_HANDLE(self.session)
            mech = CK_MECHANISM(CKM_RSA_PKCS, None, 0)
            self._ck(self.lib.C_SignInit(s, ctypes.byref(mech), CK_OBJECT_HANDLE(priv)), "C_SignInit")
            buf, n = _bytes(data)
            ln = CK_ULONG(1024)
            out = ctypes.create_string_buffer(1024)
            self._ck(self.lib.C_Sign(s, buf, CK_ULONG(n), out, ctypes.byref(ln)), "C_Sign")
            return out.raw[:ln.value]


# ---------- ключ для paramiko ----------
class TokenRSAKey(paramiko.PKey):
    """RSA-ключ, подписывающий на токене. Для paramiko выглядит как обычный ssh-rsa."""

    def __init__(self, token: Token, key: dict):
        self.token = token
        self.n, self.e = key["n"], key["e"]
        self.priv = key["priv"]
        self.label = key["label"]
        self.public_blob = None

    def asbytes(self):
        m = Message()
        m.add_string("ssh-rsa")
        m.add_mpint(self.e)
        m.add_mpint(self.n)
        return m.asbytes()

    def __str__(self):
        return self.asbytes().decode("latin-1")

    @property
    def _fields(self):
        return (self.e, self.n)

    def get_name(self):
        return "ssh-rsa"

    def get_bits(self):
        return self.n.bit_length()

    def can_sign(self):
        return self.priv is not None

    def sign_ssh_data(self, data, algorithm=None):
        algorithm = algorithm or "ssh-rsa"
        hname = SSH_ALG.get(algorithm, "sha256")
        digest = DIGEST_INFO[hname] + hashlib.new(hname, data).digest()
        sig = self.token.sign_pkcs1(self.priv, digest)
        ln = (self.n.bit_length() + 7) // 8
        sig = sig.rjust(ln, b"\x00")
        m = Message()
        m.add_string(algorithm)
        m.add_string(sig)
        return m


def openssh_line(key: dict, comment: str = "") -> str:
    m = Message()
    m.add_string("ssh-rsa")
    m.add_mpint(key["e"])
    m.add_mpint(key["n"])
    line = "ssh-rsa " + base64.b64encode(m.asbytes()).decode()
    return line + (f" {comment}" if comment else "")


def fingerprint(key: dict) -> str:
    m = Message()
    m.add_string("ssh-rsa")
    m.add_mpint(key["e"])
    m.add_mpint(key["n"])
    return "SHA256:" + base64.b64encode(hashlib.sha256(m.asbytes()).digest()).decode().rstrip("=")
