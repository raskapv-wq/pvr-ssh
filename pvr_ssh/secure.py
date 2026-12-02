"""Шифрование файла настроек средствами Windows (DPAPI, CryptProtectData).
Ключ привязан к учётной записи Windows: открыть файл можно только под этим пользователем на этом компьютере.
Пароль вводить не нужно. На других ОС (тесты, разработка) данные хранятся как есть."""
from __future__ import annotations

import base64
import ctypes
import sys

ENTROPY = b"PVR-SSH settings v1"
MARK = "dpapi"


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def available() -> bool:
    return sys.platform == "win32"


def _blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))), buf


def _call(fn_name: str, data: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32          # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32        # type: ignore[attr-defined]
    src, _k1 = _blob(data)
    ent, _k2 = _blob(ENTROPY)
    out = _Blob()
    fn = getattr(crypt32, fn_name)
    CRYPTPROTECT_UI_FORBIDDEN = 0x1
    if fn_name == "CryptProtectData":
        ok = fn(ctypes.byref(src), "PVR SSH", ctypes.byref(ent), None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    else:
        ok = fn(ctypes.byref(src), None, ctypes.byref(ent), None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out))
    if not ok:
        raise OSError(f"{fn_name}: ошибка Windows {ctypes.GetLastError()}")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def protect(plain: bytes) -> dict:
    """-> {'pvr_enc': 'dpapi', 'data': base64} или None, если шифрование недоступно."""
    if not available():
        return None
    return {"pvr_enc": MARK, "data": base64.b64encode(_call("CryptProtectData", plain)).decode()}


def unprotect(obj: dict) -> bytes:
    if obj.get("pvr_enc") != MARK:
        raise ValueError("неизвестный формат шифрования")
    if not available():
        raise OSError("Файл настроек зашифрован в Windows — открыть его можно только там же")
    return _call("CryptUnprotectData", base64.b64decode(obj["data"]))
