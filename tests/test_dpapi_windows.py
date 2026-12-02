"""Проверка настоящего DPAPI (запускается на Windows в GitHub Actions перед сборкой)."""
import json, os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pvr_ssh import secure
from pvr_ssh.store import Store

assert secure.available(), "не Windows"
msg = "проверка шифрования 198.51.100.7".encode()
enc = secure.protect(msg)
assert enc["pvr_enc"] == "dpapi" and secure.unprotect(enc) == msg
d = tempfile.mkdtemp(); p = os.path.join(d, "hosts.json")
json.dump({"hosts": [{"name": "Тест", "host": "198.51.100.7"}]}, open(p, "w", encoding="utf-8"))
s = Store(p)
raw = open(p, encoding="utf-8").read()
assert s.encrypted and "198.51.100.7" not in raw and Store(p).hosts[0].name == "Тест"
print("DPAPI OK")
