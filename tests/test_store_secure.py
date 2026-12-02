"""Шифрование hosts.json: имитация DPAPI на Linux. Запуск: python3 tests/test_store_secure.py"""
import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pvr_ssh import secure
from pvr_ssh.store import Store

secure.available = lambda: True
secure._call = lambda fn, data: bytes(b ^ 0x5A for b in data)      # обратимая «шифровка» для теста

d = tempfile.mkdtemp(); p = os.path.join(d, "hosts.json")
# 1) старый открытый файл (как в 0.4/0.5) переводится в зашифрованный, данные на месте
json.dump({"settings": {"font_size": 13}, "hosts": [{"name": "Мой сервер", "host": "198.51.100.7"}]}, open(p, "w", encoding="utf-8"))
s = Store(p)
raw = open(p, encoding="utf-8").read()
assert s.hosts[0].name == "Мой сервер" and s.settings["font_size"] == 13
assert '"pvr_enc": "dpapi"' in raw and "198.51.100.7" not in raw and "Мой сервер" not in raw, raw[:200]
assert "198.51.100.7" not in open(p + ".bak", encoding="utf-8").read()
# 2) повторное открытие — читается
s2 = Store(p); assert [h.name for h in s2.hosts] == ["Мой сервер"] and s2.encrypted
# 3) основной файл испорчен — берётся резервная копия
open(p, "w").write("{oops"); s3 = Store(p); assert s3.hosts[0].host == "198.51.100.7"
print("OK: перевод в шифр, чтение, восстановление из .bak")
