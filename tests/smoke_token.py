"""Тест входа по токену (SoftHSM2 вместо Рутокена) на локальный sshd 127.0.0.1:2222.
Запуск: SOFTHSM2_CONF=/tmp/shsm/conf QT_QPA_PLATFORM=offscreen python3 tests/smoke_token.py /tmp/out
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets  # noqa: E402

from pvr_ssh import theme, ui  # noqa: E402
from pvr_ssh.store import AUTH_TOKEN, Host, Store  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/out"
os.makedirs(out, exist_ok=True)
app = QtWidgets.QApplication(sys.argv)
app.setStyleSheet(theme.QSS)
pins = iter(["0000", "12345678"])   # сначала неверный, потом верный
asked = []


def fake_get_text(parent, title, text, *a, **k):
    asked.append(text)
    return next(pins), True


QtWidgets.QInputDialog.getText = staticmethod(fake_get_text)
QtWidgets.QMessageBox.warning = staticmethod(lambda *a, **k: print("WARN:", a[2]))
tmp = tempfile.mkdtemp()
st = Store(os.path.join(tmp, "hosts.json"))
st.hosts = [Host("Тест · токен", "127.0.0.1", port=2222, user="tester", auth=AUTH_TOKEN, sftp=False)]
st.settings["pkcs11_lib"] = "/usr/lib/softhsm/libsofthsm2.so"
st.save()
w = MainWindow = ui.MainWindow(st)
w.resize(1400, 860)
w.show()


def pump(sec):
    t = time.time() + sec
    while time.time() < t:
        app.processEvents()
        time.sleep(0.02)


pump(1.0)
print("шапка:", w.tok.text())
w.open_item(w.tree.topLevelItem(0).child(0))
for _ in range(200):
    pump(0.05)
    s = w.tabs.currentWidget()
    if s and s.term:
        break
s = w.tabs.currentWidget()
assert s and s.term, "не вошли: " + s.msg.text()
print("PIN спрошен раз:", len(asked), "| второй запрос с подсказкой:", "Неверный PIN" in asked[-1])
s.term.send("echo TOKEN-LOGIN-$USER\r")
pump(1.5)
txt = "\n".join(s.term._row_text(s.term.screen.buffer[y]) for y in range(s.term.rows))
assert "TOKEN-LOGIN-tester" in txt
pump(2.2)
print("шапка:", w.tok.text())
w._fill_token_menu()
print("меню:", [a.text() for a in w.tok_menu.actions() if a.text()])
w.grab().save(os.path.join(out, "token_main.png"))
w.tok_menu.popup(w.tok.mapToGlobal(w.tok.rect().bottomLeft()))
pump(0.5)
w.tok_menu.grab().save(os.path.join(out, "token_menu.png"))
print("OK")
