"""Живой тест на локальном sshd 127.0.0.1:2222 (пользователь tester, ключ /tmp/sshtest/id_ed).
Запуск: QT_QPA_PLATFORM=offscreen python3 tests/smoke_gui.py /tmp/out
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtWidgets  # noqa: E402

from pvr_ssh import theme  # noqa: E402
from pvr_ssh.store import Host, Store  # noqa: E402
from pvr_ssh.ui import MainWindow  # noqa: E402

out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/out"
os.makedirs(out, exist_ok=True)
app = QtWidgets.QApplication(sys.argv)
app.setStyleSheet(theme.QSS)
tmp = tempfile.mkdtemp()
st = Store(os.path.join(tmp, "hosts.json"))
st.hosts = [Host("Тест · локальный sshd", "127.0.0.1", port=2222, user="tester", key_path="/tmp/sshtest/id_ed",
                 note="проверка")] + st.hosts
st.settings["local_dir"] = "/tmp/sshtest"
st.save()
w = MainWindow(st)
w.resize(1400, 880)
w.show()


def pump(sec):
    t = time.time() + sec
    while time.time() < t:
        app.processEvents()
        time.sleep(0.02)


pump(1.5)
it = w.tree.topLevelItem(0).child(0)
w.open_item(it)
for _ in range(200):
    pump(0.05)
    s = w.tabs.currentWidget()
    if s and s.term:
        break
s = w.tabs.currentWidget()
assert s and s.term, "терминал не открылся: " + s.msg.text()
t = s.term
pump(1.0)
t.send("export LANG=C.UTF-8; printf '\\033[1;32mЗЕЛЁНЫЙ\\033[0m \\033[31mкрасный\\033[0m \\033[44m синий фон \\033[0m\\n'; ls -la --color=always ~; echo 'кириллица ок'\r")
pump(2.0)
txt = "\n".join(t._row_text(t.screen.buffer[y]) for y in range(t.rows))
print("---- экран ----\n" + "\n".join(l for l in txt.splitlines() if l.strip())[-1200:])
assert "кириллица ок" in txt, "нет вывода в терминале"
w.grab().save(os.path.join(out, "live_main.png"))
# SFTP: список и передача
f = s.files
assert f is not None, "нет панели файлов"
names = [e["name"] for e in f.R.table.entries]
print("SFTP удалённо:", names)
assert "hello.txt" in names
# скачать
f.download([f.rpath.rstrip("/") + "/hello.txt"])
for _ in range(100):
    pump(0.05)
    if os.path.exists("/tmp/sshtest/hello.txt"):
        break
print("скачан:", open("/tmp/sshtest/hello.txt").read().strip())
# загрузить
open("/tmp/sshtest/up_test.txt", "w").write("upload ok\n")
f.upload(["/tmp/sshtest/up_test.txt"])
pump(1.5)
names = [e["name"] for e in f.R.table.entries]
assert "up_test.txt" in names, names
print("загружен: up_test.txt")
# полноэкранное приложение (top) и клавиши
t.send("top -d 1\r")
pump(2.5)
w.grab().save(os.path.join(out, "live_top.png"))
t.send("q")
pump(0.8)
# прокрутка истории
t.send("seq 1 300\r")
pump(1.5)
t.wheelEvent.__func__  # noqa
t.scroll = 40
t.update()
pump(0.3)
w.grab().save(os.path.join(out, "live_scroll.png"))
t.scroll = 0
s.shutdown()
print("OK")
