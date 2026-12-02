"""Два токена (SoftHSM): сервер знает ключ только одного. Вход должен найти нужный и запомнить его.
SOFTHSM2_CONF=/tmp/shsm/conf QT_QPA_PLATFORM=offscreen python3 tests/smoke_two_tokens.py"""
import os, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets  # noqa: E402
from pvr_ssh import theme, ui, token as rt  # noqa: E402
from pvr_ssh.store import AUTH_TOKEN, Host, Store  # noqa: E402

app = QtWidgets.QApplication(sys.argv); app.setStyleSheet(theme.QSS)
asked = []
QtWidgets.QInputDialog.getText = staticmethod(lambda p, t, txt, *a, **k: (asked.append(txt), ("12345678", True))[1])
QtWidgets.QMessageBox.warning = staticmethod(lambda *a, **k: print("WARN", a[2]))
st = Store(os.path.join(tempfile.mkdtemp(), "h.json"))
st.settings["pkcs11_lib"] = "/usr/lib/softhsm/libsofthsm2.so"
L = ui.get_lib(st)
found = L.keys_everywhere(ui.TOKEN_LABEL)
good = [t for t, k in found if t.info["label"] == "TESTRT"][0]
bad = [t for t, k in found if t.info["label"] == "SECOND"][0]
bad_fp = rt.fingerprint(bad.find_key(ui.TOKEN_LABEL))
# привязан к «чужому» токену — программа должна попробовать его, получить отказ и перейти к другому
st.hosts = [Host("Тест", "127.0.0.1", port=2222, user="tester", auth=AUTH_TOKEN, sftp=False, token_fp=bad_fp, token_serial=bad.serial)]
st.save()
w = ui.MainWindow(st); w.show()
def pump(s):
    t = time.time() + s
    while time.time() < t: app.processEvents(); time.sleep(0.02)
pump(0.5)
w.open_item(w.tree.topLevelItem(0).child(0))
for _ in range(300):
    pump(0.05)
    s = w.tabs.currentWidget()
    if s and s.term: break
s = w.tabs.currentWidget()
assert s.term, s.msg.text()
print("PIN спрошен у:", [a.split(":")[-1].strip() for a in asked])
print("привязка теперь:", st.hosts[0].token_serial, "== good" if st.hosts[0].token_serial == good.serial else "!!")
w._fill_token_menu()
print("меню:", [a.text() for a in w.tok_menu.actions() if a.text()])
pump(2.2); print("шапка:", w.tok.text())
print("OK")
