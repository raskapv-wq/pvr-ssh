"""Панель файлов: слева компьютер, справа сервер (SFTP). Перетаскивание, загрузка/скачивание, редактор."""
from __future__ import annotations

import json
import os
import posixpath
import stat
import tempfile
import threading
import time

from PySide6 import QtCore, QtGui, QtWidgets

from . import theme

MIME = "application/x-pvr-ssh-files"


def human(n: int) -> str:
    for u in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or u == "ГБ":
            return f"{n:.0f} {u}" if u == "Б" else f"{n:.1f} {u}"
        n /= 1024
    return str(n)


def ts(t: float) -> str:
    return time.strftime("%d.%m.%y %H:%M", time.localtime(t)) if t else ""


class FileTable(QtWidgets.QTableWidget):
    dropped = QtCore.Signal(str, list)      # side-источник, список путей
    activated_entry = QtCore.Signal(dict)

    def __init__(self, side: str):
        super().__init__(0, 3)
        self.side = side
        self.entries: list[dict] = []
        self.setHorizontalHeaderLabels(["Имя", "Размер", "Изменён"])
        self.verticalHeader().hide()
        self.setShowGrid(False)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDrop)
        self.setDefaultDropAction(QtCore.Qt.CopyAction)
        self.cellDoubleClicked.connect(lambda r, _c: self.activated_entry.emit(self.entries[r]))

    def fill(self, entries: list[dict]):
        self.entries = entries
        self.setRowCount(len(entries))
        icon_dir = self.style().standardIcon(QtWidgets.QStyle.SP_DirIcon)
        icon_file = self.style().standardIcon(QtWidgets.QStyle.SP_FileIcon)
        for i, e in enumerate(entries):
            it = QtWidgets.QTableWidgetItem(icon_dir if e["dir"] else icon_file, e["name"])
            self.setItem(i, 0, it)
            s = QtWidgets.QTableWidgetItem("" if e["dir"] else human(e["size"]))
            s.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            self.setItem(i, 1, s)
            self.setItem(i, 2, QtWidgets.QTableWidgetItem(ts(e["mtime"])))

    def selected_entries(self) -> list[dict]:
        rows = sorted({i.row() for i in self.selectedIndexes()})
        return [self.entries[r] for r in rows if self.entries[r]["name"] != ".."]

    # --- drag & drop между панелями ---
    def startDrag(self, actions):
        sel = self.selected_entries()
        if not sel:
            return
        md = QtCore.QMimeData()
        md.setData(MIME, json.dumps({"side": self.side, "paths": [e["path"] for e in sel]}).encode())
        if self.side == "local":
            md.setUrls([QtCore.QUrl.fromLocalFile(e["path"]) for e in sel])
        d = QtGui.QDrag(self)
        d.setMimeData(md)
        d.exec(QtCore.Qt.CopyAction)

    def dragEnterEvent(self, e):
        md = e.mimeData()
        if md.hasFormat(MIME) or (self.side == "remote" and md.hasUrls()):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        self.dragEnterEvent(e)

    def dropEvent(self, e):
        md = e.mimeData()
        if md.hasFormat(MIME):
            d = json.loads(bytes(md.data(MIME)).decode())
            if d["side"] != self.side:
                self.dropped.emit(d["side"], d["paths"])
        elif md.hasUrls() and self.side == "remote":      # из проводника Windows
            self.dropped.emit("local", [u.toLocalFile() for u in md.urls() if u.isLocalFile()])
        e.acceptProposedAction()


class Pane(QtWidgets.QWidget):
    def __init__(self, title: str, side: str):
        super().__init__()
        self.side = side
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        h = QtWidgets.QHBoxLayout()
        self.title = QtWidgets.QLabel(title, objectName="h")
        h.addWidget(self.title)
        self.path = QtWidgets.QLineEdit()
        h.addWidget(self.path, 1)
        self.btn_up = QtWidgets.QPushButton("↑", objectName="ghost")
        self.btn_up.setToolTip("Вверх")
        self.btn_up.setFixedWidth(34)
        h.addWidget(self.btn_up)
        self.btn_ref = QtWidgets.QPushButton("⟳", objectName="ghost")
        self.btn_ref.setToolTip("Обновить")
        self.btn_ref.setFixedWidth(34)
        h.addWidget(self.btn_ref)
        v.addLayout(h)
        self.table = FileTable(side)
        v.addWidget(self.table, 1)


class _Sig(QtCore.QObject):
    progress = QtCore.Signal(int, int, str)
    done = QtCore.Signal(str, str)          # (side_to_refresh, error)


class FilesPanel(QtWidgets.QFrame):
    """Две панели: локальная и удалённая (paramiko SFTP)."""

    def __init__(self, sftp, server_name: str, start_local: str | None = None):
        super().__init__(objectName="panel")
        self.sftp = sftp
        self._sftp_lock = threading.Lock()
        self.watch = QtCore.QFileSystemWatcher(self)
        self.watch.fileChanged.connect(self._edited)
        self.edits: dict[str, tuple[str, float]] = {}  # локальный tmp -> (удалённый путь, mtime)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(10, 8, 10, 10)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel(f"<b>Файлы</b> &nbsp;<span style='color:{theme.MUT}'>перетащите мышкой между панелями</span>"))
        top.addStretch(1)
        self.b_up = QtWidgets.QPushButton("⬆ Загрузить", objectName="ghost")
        self.b_dn = QtWidgets.QPushButton("⬇ Скачать", objectName="ghost")
        self.b_ed = QtWidgets.QPushButton("✎ Открыть в редакторе", objectName="ghost")
        self.b_mk = QtWidgets.QPushButton("＋ Папка", objectName="ghost")
        self.b_rm = QtWidgets.QPushButton("🗑 Удалить", objectName="ghost")
        for b in (self.b_up, self.b_dn, self.b_ed, self.b_mk, self.b_rm):
            top.addWidget(b)
        v.addLayout(top)
        self.bar = QtWidgets.QProgressBar()
        self.bar.hide()
        v.addWidget(self.bar)
        row = QtWidgets.QHBoxLayout()
        self.L = Pane("ЭТОТ КОМПЬЮТЕР", "local")
        self.R = Pane(server_name.upper(), "remote")
        row.addWidget(self.L, 1)
        mid = QtWidgets.QVBoxLayout()
        mid.addStretch(1)
        self.b_to_r = QtWidgets.QPushButton("➜", objectName="ghost")
        self.b_to_l = QtWidgets.QPushButton("⬅", objectName="ghost")
        for b in (self.b_to_r, self.b_to_l):
            b.setFixedWidth(42)
            mid.addWidget(b)
        mid.addStretch(1)
        row.addLayout(mid)
        row.addWidget(self.R, 1)
        v.addLayout(row, 1)
        self.sig = _Sig()
        self.sig.progress.connect(self._progress)
        self.sig.done.connect(self._done)
        # события
        self.L.table.activated_entry.connect(lambda e: self._open_entry("local", e))
        self.R.table.activated_entry.connect(lambda e: self._open_entry("remote", e))
        self.L.path.returnPressed.connect(lambda: self.cd_local(self.L.path.text()))
        self.R.path.returnPressed.connect(lambda: self.cd_remote(self.R.path.text()))
        self.L.btn_up.clicked.connect(lambda: self.cd_local(os.path.dirname(self.lpath.rstrip("\\/")) or self.lpath))
        self.R.btn_up.clicked.connect(lambda: self.cd_remote(posixpath.dirname(self.rpath.rstrip("/")) or "/"))
        self.L.btn_ref.clicked.connect(lambda: self.cd_local(self.lpath))
        self.R.btn_ref.clicked.connect(lambda: self.cd_remote(self.rpath))
        self.L.table.dropped.connect(lambda src, paths: self.download(paths) if src == "remote" else None)
        self.R.table.dropped.connect(lambda src, paths: self.upload(paths) if src == "local" else None)
        self.b_up.clicked.connect(lambda: self.upload([e["path"] for e in self.L.table.selected_entries()]))
        self.b_to_r.clicked.connect(self.b_up.click)
        self.b_dn.clicked.connect(lambda: self.download([e["path"] for e in self.R.table.selected_entries()]))
        self.b_to_l.clicked.connect(self.b_dn.click)
        self.b_ed.clicked.connect(self.edit_selected)
        self.b_mk.clicked.connect(self.mkdir)
        self.b_rm.clicked.connect(self.delete)
        self.lpath = start_local or os.path.expanduser("~")
        self.rpath = "/"
        self.cd_local(self.lpath)
        try:
            with self._sftp_lock:
                self.rpath = self.sftp.normalize(".")
        except Exception:  # noqa: BLE001
            pass
        self.cd_remote(self.rpath)

    # ---------- навигация ----------
    def cd_local(self, path: str):
        try:
            names = os.listdir(path)
        except OSError as e:
            return self._err(f"Не открыть папку: {e}")
        self.lpath = os.path.abspath(path)
        ents = [{"name": "..", "dir": True, "size": 0, "mtime": 0, "path": os.path.dirname(self.lpath)}]
        rows = []
        for n in names:
            p = os.path.join(self.lpath, n)
            try:
                st = os.stat(p)
            except OSError:
                continue
            rows.append({"name": n, "dir": os.path.isdir(p), "size": st.st_size, "mtime": st.st_mtime, "path": p})
        rows.sort(key=lambda e: (not e["dir"], e["name"].lower()))
        self.L.table.fill(ents + rows)
        self.L.path.setText(self.lpath)

    def cd_remote(self, path: str):
        try:
            with self._sftp_lock:
                path = self.sftp.normalize(path)
                attrs = self.sftp.listdir_attr(path)
        except Exception as e:  # noqa: BLE001
            return self._err(f"Не открыть папку на сервере: {e}")
        self.rpath = path
        ents = [{"name": "..", "dir": True, "size": 0, "mtime": 0, "path": posixpath.dirname(path.rstrip("/")) or "/"}]
        rows = [{"name": a.filename, "dir": stat.S_ISDIR(a.st_mode or 0), "size": a.st_size or 0,
                 "mtime": a.st_mtime or 0, "path": posixpath.join(path, a.filename)} for a in attrs]
        rows.sort(key=lambda e: (not e["dir"], e["name"].lower()))
        self.R.table.fill(ents + rows)
        self.R.path.setText(self.rpath)

    def _open_entry(self, side, e):
        if e["dir"]:
            return self.cd_local(e["path"]) if side == "local" else self.cd_remote(e["path"])
        if side == "remote":
            self.edit(e["path"])
        else:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(e["path"]))

    # ---------- передача ----------
    def _run(self, title: str, job, refresh: str):
        self.bar.show()
        self.bar.setValue(0)
        self.bar.setFormat(title)
        for b in (self.b_up, self.b_dn, self.b_rm):
            b.setEnabled(False)

        def wrap():
            err = ""
            try:
                with self._sftp_lock:
                    job()
            except Exception as ex:  # noqa: BLE001
                err = str(ex)
            self.sig.done.emit(refresh, err)
        threading.Thread(target=wrap, daemon=True).start()

    def _cb(self, name):
        return lambda done, total: self.sig.progress.emit(done, total or 1, name)

    def _progress(self, done, total, name):
        self.bar.setMaximum(100)
        self.bar.setValue(int(done * 100 / max(total, 1)))
        self.bar.setFormat(f"{name} — {human(done)} из {human(total)}")

    def _done(self, refresh, err):
        self.bar.hide()
        for b in (self.b_up, self.b_dn, self.b_rm):
            b.setEnabled(True)
        if err:
            self._err(err)
        if refresh in ("remote", "both"):
            self.cd_remote(self.rpath)
        if refresh in ("local", "both"):
            self.cd_local(self.lpath)

    def upload(self, paths: list[str]):
        if not paths:
            return
        dest = self.rpath

        def job():
            for p in paths:
                self._put(p, posixpath.join(dest, os.path.basename(p.rstrip("\\/"))))
        self._run("Загрузка…", job, "remote")

    def _put(self, local, remote):
        if os.path.isdir(local):
            try:
                self.sftp.mkdir(remote)
            except OSError:
                pass
            for n in os.listdir(local):
                self._put(os.path.join(local, n), posixpath.join(remote, n))
        else:
            self.sftp.put(local, remote, callback=self._cb(os.path.basename(local)))

    def download(self, paths: list[str]):
        if not paths:
            return
        dest = self.lpath

        def job():
            for p in paths:
                self._get(p, os.path.join(dest, posixpath.basename(p.rstrip("/"))))
        self._run("Скачивание…", job, "local")

    def _get(self, remote, local):
        if stat.S_ISDIR(self.sftp.stat(remote).st_mode or 0):
            os.makedirs(local, exist_ok=True)
            for a in self.sftp.listdir_attr(remote):
                self._get(posixpath.join(remote, a.filename), os.path.join(local, a.filename))
        else:
            self.sftp.get(remote, local, callback=self._cb(posixpath.basename(remote)))

    def mkdir(self):
        name, ok = QtWidgets.QInputDialog.getText(self, "Новая папка", "Имя папки на сервере:")
        if ok and name.strip():
            self._run("Создание папки…", lambda: self.sftp.mkdir(posixpath.join(self.rpath, name.strip())), "remote")

    def delete(self):
        sel = self.R.table.selected_entries()
        side = "remote"
        if not sel or not self.R.table.hasFocus() and self.L.table.selected_entries() and self.L.table.hasFocus():
            sel, side = self.L.table.selected_entries(), "local"
        if not sel:
            return
        names = "\n".join(e["name"] for e in sel[:15]) + ("\n…" if len(sel) > 15 else "")
        where = "на СЕРВЕРЕ" if side == "remote" else "на этом компьютере"
        if QtWidgets.QMessageBox.question(self, "Удалить", f"Удалить {where}:\n\n{names}") != QtWidgets.QMessageBox.Yes:
            return
        if side == "local":
            import shutil
            for e in sel:
                try:
                    shutil.rmtree(e["path"]) if e["dir"] else os.remove(e["path"])
                except OSError as ex:
                    self._err(str(ex))
            return self.cd_local(self.lpath)

        def rm(path, is_dir):
            if is_dir:
                for a in self.sftp.listdir_attr(path):
                    rm(posixpath.join(path, a.filename), stat.S_ISDIR(a.st_mode or 0))
                self.sftp.rmdir(path)
            else:
                self.sftp.remove(path)
        self._run("Удаление…", lambda: [rm(e["path"], e["dir"]) for e in sel], "remote")

    # ---------- редактирование удалённого файла ----------
    def edit_selected(self):
        sel = [e for e in self.R.table.selected_entries() if not e["dir"]]
        if sel:
            self.edit(sel[0]["path"])

    def edit(self, remote: str):
        d = tempfile.mkdtemp(prefix="pvr-ssh-")
        local = os.path.join(d, posixpath.basename(remote))
        try:
            with self._sftp_lock:
                if (self.sftp.stat(remote).st_size or 0) > 20 * 1024 * 1024:
                    return self._err("Файл больше 20 МБ — скачайте его вместо редактирования")
                self.sftp.get(remote, local)
        except Exception as e:  # noqa: BLE001
            return self._err(f"Не скачать файл: {e}")
        self.edits[local] = (remote, os.path.getmtime(local))
        self.watch.addPath(local)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(local))

    def _edited(self, local: str):
        if local not in self.edits or not os.path.exists(local):
            return
        remote, old = self.edits[local]
        m = os.path.getmtime(local)
        if m == old:
            return
        self.edits[local] = (remote, m)
        if local not in self.watch.files():
            self.watch.addPath(local)       # некоторые редакторы пересоздают файл при сохранении
        self._run(f"Сохраняю {posixpath.basename(remote)} на сервер…", lambda: self.sftp.put(local, remote), "remote")

    def _err(self, msg: str):
        QtWidgets.QMessageBox.warning(self, "Файлы", msg)
