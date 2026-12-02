"""SSH-подключение: ключ из файла / пароль, проверка ключа сервера (запоминаем при первом входе)."""
from __future__ import annotations

import os
import socket

import paramiko

from .store import AUTH_KEY, AUTH_PASSWORD, AUTH_TOKEN, Host, app_dir

KNOWN_HOSTS = os.path.join(app_dir(), "known_hosts")


class ConnError(Exception):
    pass


class NeedPassphrase(ConnError):
    """Ключ зашифрован — нужна парольная фраза."""


class HostKeyChanged(ConnError):
    pass


class AuthRejected(ConnError):
    """Сервер не принял ключ/пароль (можно попробовать другой ключ)."""


class _RememberPolicy(paramiko.MissingHostKeyPolicy):
    """Первый вход — запоминаем ключ сервера. Ключ сменился — отказ (защита от подмены)."""

    def missing_host_key(self, client, hostname, key):
        client.get_host_keys().add(hostname, key.get_name(), key)
        try:
            client.save_host_keys(KNOWN_HOSTS)
        except OSError:
            pass


def load_private_key(path: str, passphrase: str | None = None) -> paramiko.PKey:
    if not path or not os.path.exists(path):
        raise ConnError(f"Файл ключа не найден: {path or '(не задан)'}")
    last = None
    for cls in (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey):
        try:
            return cls.from_private_key_file(path, password=passphrase)
        except paramiko.PasswordRequiredException:
            raise NeedPassphrase("Ключ защищён парольной фразой")
        except paramiko.SSHException as e:
            last = e
            continue
    raise ConnError(f"Не удалось прочитать ключ {os.path.basename(path)}: {last}")


RSA_FALLBACKS = (None, {"pubkeys": ["rsa-sha2-512"]}, {"pubkeys": ["rsa-sha2-512", "rsa-sha2-256"]})


def _connect_with_fallback(cli, kw, rsa_token: bool):
    """Для RSA-ключа токена: если сервер (старый MikroTik/OpenSSH) не понял подпись SHA-512,
    пробуем SHA-256, затем классический ssh-rsa (SHA-1)."""
    if not rsa_token:
        return cli.connect(**kw)
    last = None
    for dis in RSA_FALLBACKS:
        try:
            return cli.connect(**kw, **({"disabled_algorithms": dis} if dis else {}))
        except paramiko.AuthenticationException as e:
            last = e
            cli.close()
        except paramiko.SSHException as e:
            cli.close()
            if last is not None and "pubkey algorithms" in str(e):   # сервер не умеет старый ssh-rsa — дальше пробовать нечего
                break
            raise
    raise last


def connect(h: Host, password: str | None = None, passphrase: str | None = None,
            timeout: float = 12, pkey: paramiko.PKey | None = None) -> paramiko.SSHClient:
    cli = paramiko.SSHClient()
    try:
        cli.load_host_keys(KNOWN_HOSTS)
    except (FileNotFoundError, OSError):
        pass
    cli.set_missing_host_key_policy(_RememberPolicy())
    kw = dict(hostname=h.host, port=int(h.port), username=h.user, timeout=timeout, banner_timeout=timeout,
              auth_timeout=timeout, look_for_keys=False, allow_agent=False)
    if h.auth == AUTH_KEY:
        kw["pkey"] = load_private_key(h.key_path, passphrase)
    elif h.auth == AUTH_PASSWORD:
        if not password:
            raise ConnError("Нужен пароль")
        kw["password"] = password
    elif h.auth == AUTH_TOKEN:
        if pkey is None:
            raise ConnError("Рутокен: не выполнен вход по PIN или на токене нет SSH-ключа")
        kw["pkey"] = pkey
    try:
        _connect_with_fallback(cli, kw, h.auth == AUTH_TOKEN)
    except paramiko.BadHostKeyException as e:
        cli.close()
        raise HostKeyChanged(
            f"Ключ сервера {h.host} ИЗМЕНИЛСЯ с прошлого входа. Возможна подмена сервера. "
            f"Если сервер переустанавливали — удалите строку {h.host} из файла {KNOWN_HOSTS}.") from e
    except paramiko.AuthenticationException as e:
        cli.close()
        what = {AUTH_KEY: "ключ", AUTH_TOKEN: "ключ с Рутокена"}.get(h.auth, "пароль")
        extra = (" — открытый ключ токена ещё не добавлен на этот сервер (меню «Рутокен» → «Скопировать открытый ключ»)"
                 if h.auth == AUTH_TOKEN else "")
        raise AuthRejected(f"Сервер не принял {what} (пользователь {h.user}){extra}") from e
    except (socket.timeout, TimeoutError) as e:
        cli.close()
        raise ConnError(f"Нет ответа от {h.host}:{h.port} (тайм-аут)") from e
    except (OSError, paramiko.SSHException) as e:
        cli.close()
        raise ConnError(f"Не удалось подключиться к {h.host}:{h.port}: {e}") from e
    tr = cli.get_transport()
    if tr:
        tr.set_keepalive(25)
    return cli


def tcp_alive(host: str, port: int, timeout: float = 3) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def describe(cli: paramiko.SSHClient) -> str:
    tr = cli.get_transport()
    if not tr:
        return ""
    try:
        return f"{tr.remote_cipher} · {tr.host_key_type}" if hasattr(tr, "host_key_type") else tr.remote_cipher
    except Exception:  # noqa: BLE001
        return ""
