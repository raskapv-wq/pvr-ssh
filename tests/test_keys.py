"""Ввод с клавиатуры в терминал (без сервера): буквы, кириллица, Enter, стрелки, Ctrl+C.
Запуск: QT_QPA_PLATFORM=offscreen python tests/test_keys.py   (выполняется и в сборке на GitHub)"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from pvr_ssh.terminal import TerminalWidget  # noqa: E402


class FakeChan:
    def __init__(self):
        self.sent = b""

    def send(self, d):
        self.sent += d
        return len(d)

    def recv(self, n):
        import time
        time.sleep(0.05)
        return b""

    def recv_ready(self):
        return False

    def resize_pty(self, *a, **k):
        pass

    def close(self):
        pass

    closed = False
    exit_status_ready = staticmethod(lambda: False)


app = QtWidgets.QApplication(sys.argv)
ch = FakeChan()
t = TerminalWidget(ch)
t._alive = True
t.show()
t.setFocus()
QTest.keyClicks(t, "ls -la")
QTest.keyClick(t, QtCore.Qt.Key_Return)
for ch_ in "привет":   # кириллица: как при русской раскладке (QTest умеет только ASCII)
    QtWidgets.QApplication.sendEvent(t, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, 0, QtCore.Qt.NoModifier, ch_))
QTest.keyClick(t, QtCore.Qt.Key_Up)
QTest.keyClick(t, QtCore.Qt.Key_C, QtCore.Qt.ControlModifier)
got = ch.sent.decode("utf-8", "replace")
print(repr(got))
assert got.startswith("ls -la\rпривет"), got
assert "\x1b[A" in got and got.endswith("\x03"), got
print("KEYS OK")
