"""PVR SSH — запуск."""
import sys

from PySide6 import QtWidgets

from . import theme
from .store import Store
from .ui import MainWindow


def main():
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName("PVR SSH")
    app.setStyleSheet(theme.QSS)
    w = MainWindow(Store())
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
