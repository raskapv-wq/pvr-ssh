"""Кнопка «Ключ Рутокена на сервер»: вход по файлу-ключу → добавить ключ токена → проверочный вход по токену.
SOFTHSM2_CONF=/tmp/shsm/conf QT_QPA_PLATFORM=offscreen python3 tests/smoke_keyinstall.py"""
import os, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets  # noqa: E402
from pvr_ssh import theme, ui  # noqa: E402
from pvr_ssh.store import AUTH_KEY, AUTH_TOKEN, Host, Store  # noqa: E402

app = QtWidgets.QApplication(sys.argv)
app.setStyleSheet(theme.QSS)
log = []
QtWidgets.QInputDialog.getText = staticmethod(lambda *a, **k: ("12345678", True))
QtWidgets.QInputDialog.getItem = staticmethod(lambda p, t, txt, items, *a, **k: (items[-1], True))   # «Все сразу»
QtWidgets.QMessageBox.question = staticmethod(lambda *a, **k: (log.append(("Q", a[2])), QtWidgets.QMessageBox.Yes)[1])
for n in ("information", "warning", "critical"):
    setattr(QtWidgets.QMessageBox, n, staticmethod(lambda *a, n=n, **k: log.append((n, a[2]))))
QtWidgets.QMessageBox.exec = lambda self: log.append(("BOX", self.text()))
tmp = tempfile.mkdtemp()
st = Store(os.path.join(tmp, "hosts.json"))
st.hosts = [Host("Тест", "127.0.0.1", port=2222, user="tester", auth=AUTH_KEY, key_path="/tmp/sshtest/id_ed", sftp=False)]
st.settings["pkcs11_lib"] = "/usr/lib/softhsm/libsofthsm2.so"
w = ui.MainWindow(st); w.show()
def pump(s):
    t = time.time() + s
    while time.time() < t:
        app.processEvents(); time.sleep(0.02)
pump(0.8)
w.open_item(w.tree.topLevelItem(0).child(0))
for _ in range(200):
    pump(0.05)
    if w.tabs.currentWidget() and w.tabs.currentWidget().term:
        break
s = w.tabs.currentWidget(); print("tab:", s and s.msg.text(), s and s.cli)
w.install_token_key()
for kind, text in log:
    print(f"[{kind}] {text[:300]}")
print("auth теперь:", st.hosts[0].auth)
print("ключ на сервере:", "rutoken-pvr-ssh" in open("/home/tester/.ssh/authorized_keys").read())
w.install_token_key()   # повторно — должно сказать «уже был»
print([t[:60] for k, t in log[-2:]])
w.grab().save("/tmp/out/keybtn.png")
