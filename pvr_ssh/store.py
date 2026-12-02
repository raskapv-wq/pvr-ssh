"""Хранилище подключений: JSON в папке пользователя. Пароли и PIN сюда НЕ пишутся никогда."""
from __future__ import annotations

import json
import os
import shutil
import time
import uuid
from dataclasses import asdict, dataclass, field

from . import secure

AUTH_KEY = "key"          # ключ из файла
AUTH_TOKEN = "token"      # Рутокен / PKCS#11-токен
AUTH_PASSWORD = "password"  # пароль, спрашивается при каждом входе

KIND_SSH = "ssh"          # Linux / любой SSH
KIND_MIKROTIK = "mikrotik"


def app_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, "PVR-SSH")
    os.makedirs(d, exist_ok=True)
    return d


KEYS = os.path.join(os.path.expanduser("~"), ".ssh")   # папка ключей по умолчанию


@dataclass
class Host:
    name: str
    host: str
    port: int = 22
    user: str = "root"
    group: str = "VDS — серверы"
    auth: str = AUTH_KEY
    key_path: str = ""
    kind: str = KIND_SSH
    note: str = ""
    sftp: bool = True
    token_fp: str = ""        # отпечаток ключа на Рутокене, которым входили (пусто — искать на всех токенах)
    token_serial: str = ""    # номер этого Рутокена (для подсказок)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def key_label(self) -> str:
        if self.auth == AUTH_TOKEN:
            return f"Рутокен № {self.token_serial}" if self.token_serial else "Рутокен"
        if self.auth == AUTH_PASSWORD:
            return "пароль"
        return os.path.basename(self.key_path) if self.key_path else "ключ не задан"

    def address(self) -> str:
        a = f"{self.user}@{self.host}" if self.user else self.host
        return a if self.port == 22 else f"{a}:{self.port}"


def k(name: str) -> str:
    return os.path.join(KEYS, name)


DEFAULT_HOSTS: list = []        # программа начинает с пустого списка; ваши серверы — только в hosts.json

GROUPS_ORDER = ["VDS — серверы", "MikroTik", "Внутренние"]


class Store:
    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(app_dir(), "hosts.json")
        self.settings: dict = {"winbox": "", "font_size": 11}
        self.hosts: list[Host] = []
        self.encrypted = False
        self.load()

    def load(self):
        """Читает hosts.json. Если файл повреждён — берёт резервную копию hosts.json.bak.
        Файл никогда не перезаписывается «пустым» поверх существующего: обновления программы его не трогают."""
        if not os.path.exists(self.path) and not os.path.exists(self.path + ".bak"):
            self.hosts = [Host(**asdict(h)) for h in DEFAULT_HOSTS]
            self.save()
            return
        data = None
        for p in (self.path, self.path + ".bak"):
            try:
                with open(p, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and "pvr_enc" in data:       # зашифрованный файл (DPAPI)
                    data = json.loads(secure.unprotect(data).decode("utf-8"))
                    self.encrypted = True
                else:
                    self.encrypted = False                            # старый открытый файл — зашифруется при сохранении
                break
            except (OSError, ValueError):
                data = None
                continue
        if data is None:                       # оба файла испорчены — откладываем их в сторону, ничего не теряем
            stamp = time.strftime("%Y%m%d-%H%M%S")
            for p in (self.path, self.path + ".bak"):
                if os.path.exists(p):
                    os.replace(p, f"{p}.broken-{stamp}")
            data = {}
        self.settings.update(data.get("settings", {}))
        known = {f for f in Host.__dataclass_fields__}
        self.hosts = [Host(**{k2: v for k2, v in h.items() if k2 in known}) for h in data.get("hosts", [])]
        if not self.encrypted and secure.available() and os.path.exists(self.path):
            self.save()                                               # перевод открытого файла в зашифрованный

    def save(self):
        tmp = self.path + ".tmp"
        plain = json.dumps({"settings": self.settings, "hosts": [asdict(h) for h in self.hosts]},
                           ensure_ascii=False, indent=2)
        enc = secure.protect(plain.encode("utf-8"))
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(enc) if enc else plain)
        self.encrypted = bool(enc)
        os.replace(tmp, self.path)
        try:
            shutil.copy2(self.path, self.path + ".bak")        # резервная копия — если основной файл испортится
        except OSError:
            pass

    def groups(self) -> list[str]:
        seen = [g for g in GROUPS_ORDER if any(h.group == g for h in self.hosts)]
        seen += sorted({h.group for h in self.hosts} - set(seen))
        return seen

    def get(self, hid: str) -> Host | None:
        return next((h for h in self.hosts if h.id == hid), None)

    def upsert(self, host: Host):
        for i, h in enumerate(self.hosts):
            if h.id == host.id:
                self.hosts[i] = host
                break
        else:
            self.hosts.append(host)
        self.save()

    def delete(self, hid: str):
        self.hosts = [h for h in self.hosts if h.id != hid]
        self.save()
