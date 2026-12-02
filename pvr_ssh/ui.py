"""Главное окно PVR SSH: список серверов, вкладки-сессии (терминал + файлы), диалоги."""
from __future__ import annotations

import os
import subprocess
import sys
import threading

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtSvgWidgets import QSvgWidget

from . import __version__, conn, theme
from .files import FilesPanel
from . import token as rt
from . import keyinstall as ki
from . import updater
from .store import AUTH_KEY, AUTH_PASSWORD, AUTH_TOKEN, KEYS, KIND_MIKROTIK, KIND_SSH, Host, Store
from .terminal import TerminalWidget


def assets() -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(sys._MEIPASS, "assets")  # type: ignore[attr-defined]
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")


def changelog_text() -> str:
    base = sys._MEIPASS if getattr(sys, "frozen", False) else os.path.dirname(os.path.dirname(__file__))  # type: ignore[attr-defined]
    try:
        with open(os.path.join(base, "CHANGELOG.md"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return "История изменений недоступна."


CONTACTS = ("PVR · ИП Раскатов Павел Викторович", "1@456200.ru", updater.PAGE)


def svg(name, w, h):
    s = QSvgWidget(os.path.join(assets(), name))
    s.setFixedSize(w, h)
    s.setStyleSheet("background:transparent")
    return s


def dot(color: str) -> QtGui.QIcon:
    pm = QtGui.QPixmap(12, 12)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setBrush(QtGui.QColor(color))
    p.setPen(QtCore.Qt.NoPen)
    p.drawEllipse(2, 2, 8, 8)
    p.end()
    return QtGui.QIcon(pm)


# ======================================================================= диалог сервера
class HostDialog(QtWidgets.QDialog):
    def __init__(self, store: Store, host: Host | None = None, parent=None):
        super().__init__(parent)
        self.store = store
        self.h = host or Host(name="", host="", key_path=next(
            (os.path.join(KEYS, n) for n in ("id_ed25519", "id_ecdsa", "id_rsa") if os.path.exists(os.path.join(KEYS, n))), ""))
        self.setWindowTitle("Сервер" if host else "Новое подключение")
        self.resize(560, 640)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 20)
        v.setSpacing(8)
        t = QtWidgets.QLabel("Изменить подключение" if host else "Новое подключение")
        t.setStyleSheet("font-size:18px;font-weight:800")
        v.addWidget(t)

        def lbl(s):
            x = QtWidgets.QLabel(s, objectName="muted")
            x.setStyleSheet("font-size:12px")
            v.addWidget(x)
        lbl("Название")
        self.e_name = QtWidgets.QLineEdit(self.h.name)
        v.addWidget(self.e_name)
        lbl("Группа")
        self.e_group = QtWidgets.QComboBox()
        self.e_group.setEditable(True)
        self.e_group.addItems(store.groups() or ["VDS — серверы", "MikroTik", "Внутренние"])
        self.e_group.setCurrentText(self.h.group)
        v.addWidget(self.e_group)
        lbl("Адрес и порт")
        r = QtWidgets.QHBoxLayout()
        self.e_host = QtWidgets.QLineEdit(self.h.host)
        self.e_host.setPlaceholderText("IP или имя")
        self.e_port = QtWidgets.QSpinBox()
        self.e_port.setRange(1, 65535)
        self.e_port.setValue(int(self.h.port))
        self.e_port.setFixedWidth(100)
        r.addWidget(self.e_host, 1)
        r.addWidget(self.e_port)
        v.addLayout(r)
        lbl("Пользователь")
        self.e_user = QtWidgets.QLineEdit(self.h.user)
        v.addWidget(self.e_user)
        self.e_mt = QtWidgets.QCheckBox("Это MikroTik (кнопка Winbox, без панели файлов)")
        self.e_mt.setChecked(self.h.kind == KIND_MIKROTIK)
        v.addWidget(self.e_mt)
        lbl("Чем входить")
        box = QtWidgets.QFrame(objectName="panel")
        bl = QtWidgets.QVBoxLayout(box)
        bl.setContentsMargins(14, 12, 14, 12)
        self.r_key = QtWidgets.QRadioButton("Ключ из файла")
        bl.addWidget(self.r_key)
        kr = QtWidgets.QHBoxLayout()
        self.e_key = QtWidgets.QLineEdit(self.h.key_path)
        kb = QtWidgets.QPushButton("…", objectName="ghost")
        kb.setFixedWidth(40)
        kb.clicked.connect(self._pick_key)
        kr.addWidget(self.e_key, 1)
        kr.addWidget(kb)
        bl.addLayout(kr)
        self.r_tok = QtWidgets.QRadioButton("Рутокен (ключ на токене, PIN спрашивается один раз за запуск)")
        bl.addWidget(self.r_tok)
        self.r_pwd = QtWidgets.QRadioButton("Пароль (спрашивается при каждом входе, не сохраняется)")
        bl.addWidget(self.r_pwd)
        {AUTH_KEY: self.r_key, AUTH_TOKEN: self.r_tok, AUTH_PASSWORD: self.r_pwd}.get(self.h.auth, self.r_key).setChecked(True)
        v.addWidget(box)
        self.e_sftp = QtWidgets.QCheckBox("Открывать вместе с терминалом панель файлов (SFTP)")
        self.e_sftp.setChecked(self.h.sftp)
        v.addWidget(self.e_sftp)
        lbl("Заметка")
        self.e_note = QtWidgets.QLineEdit(self.h.note)
        v.addWidget(self.e_note)
        v.addStretch(1)
        b = QtWidgets.QHBoxLayout()
        self.b_test = QtWidgets.QPushButton("Проверить связь", objectName="ghost")
        self.b_test.clicked.connect(self._test)
        b.addWidget(self.b_test)
        self.l_test = QtWidgets.QLabel("", objectName="muted")
        b.addWidget(self.l_test, 1)
        c = QtWidgets.QPushButton("Отмена", objectName="ghost")
        c.clicked.connect(self.reject)
        ok = QtWidgets.QPushButton("Сохранить", objectName="primary")
        ok.clicked.connect(self._save)
        b.addWidget(c)
        b.addWidget(ok)
        v.addLayout(b)

    def _pick_key(self):
        p, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Файл ключа", os.path.dirname(self.e_key.text()) or KEYS)
        if p:
            self.e_key.setText(os.path.normpath(p))

    def _test(self):
        ok = conn.tcp_alive(self.e_host.text().strip(), self.e_port.value())
        self.l_test.setText(f"<span style='color:{theme.OK if ok else theme.BAD}'>●</span> "
                            + ("порт открыт" if ok else "нет ответа на порт"))

    def _save(self):
        if not self.e_name.text().strip() or not self.e_host.text().strip():
            QtWidgets.QMessageBox.warning(self, "Сервер", "Укажите название и адрес")
            return
        h = self.h
        h.name, h.host = self.e_name.text().strip(), self.e_host.text().strip()
        h.port, h.user = self.e_port.value(), self.e_user.text().strip()
        h.group = self.e_group.currentText().strip() or "Прочее"
        h.kind = KIND_MIKROTIK if self.e_mt.isChecked() else KIND_SSH
        h.auth = AUTH_PASSWORD if self.r_pwd.isChecked() else (AUTH_TOKEN if self.r_tok.isChecked() else AUTH_KEY)
        h.key_path = self.e_key.text().strip()
        h.sftp = self.e_sftp.isChecked() and h.kind != KIND_MIKROTIK
        h.note = self.e_note.text().strip()
        self.store.upsert(h)
        self.accept()


# ======================================================================= сессия
# ======================================================================= Рутокен
TOKEN: rt.Token | None = None
TOKEN_LABEL = "PVR-SSH"


def get_token(store: Store) -> rt.Token:
    global TOKEN
    lib = store.settings.get("pkcs11_lib") or rt.default_lib()
    if TOKEN is None or TOKEN.lib_path != lib:
        if TOKEN is not None:
            TOKEN.logout()
        TOKEN = rt.Token(lib)
    return TOKEN


def token_login(parent, store: Store) -> bool:
    """Спросить PIN, если ещё не вошли. True — вход выполнен."""
    t = get_token(store)
    if t.logged_in:
        return True
    info = t.present()
    if info is None:
        QtWidgets.QMessageBox.warning(parent, "Рутокен", t.load_error or "Рутокен не вставлен")
        return False
    hint = t.pin_hint()
    while True:
        txt = f"PIN пользователя Рутокена «{info['label'] or info['model']}» (№ {info['serial']}):"
        if hint:
            txt += f"\n\n⚠ {hint}"
        pin, ok = QtWidgets.QInputDialog.getText(parent, "Рутокен — PIN", txt, QtWidgets.QLineEdit.Password)
        if not ok:
            return False
        try:
            t.login(pin)
            return True
        except rt.TokenError as e:
            if e.rv == 0xA4:
                QtWidgets.QMessageBox.critical(parent, "Рутокен", str(e))
                return False
            hint = f"{e}. {t.pin_hint()}".strip(". ")


def token_pkey(parent, store: Store):
    if not token_login(parent, store):
        return None
    t = get_token(store)
    try:
        k = t.find_key(TOKEN_LABEL)
    except rt.TokenError as e:
        QtWidgets.QMessageBox.warning(parent, "Рутокен", str(e))
        return None
    if not k or k["priv"] is None:
        QtWidgets.QMessageBox.warning(parent, "Рутокен", f"На токене нет SSH-ключа «{TOKEN_LABEL}».\n"
                                      "Создайте его: кнопка «Рутокен» в шапке → «Создать SSH-ключ на токене».")
        return None
    return rt.TokenRSAKey(t, k)


class _ConnSig(QtCore.QObject):
    ok = QtCore.Signal(object)
    fail = QtCore.Signal(object)


class Session(QtWidgets.QWidget):
    """Вкладка: подключение → терминал (+ файлы)."""
    status = QtCore.Signal(str)
    closed = QtCore.Signal()

    def __init__(self, host: Host, store: Store, parent=None):
        super().__init__(parent)
        self.host = host
        self.store = store
        self.cli = None
        self.term: TerminalWidget | None = None
        self.files: FilesPanel | None = None
        self.v = QtWidgets.QVBoxLayout(self)
        self.v.setContentsMargins(0, 0, 0, 0)
        self.msg = QtWidgets.QLabel()
        self.msg.setAlignment(QtCore.Qt.AlignCenter)
        self.msg.setStyleSheet(f"background:{theme.TERM_BG}; color:{theme.MUT}; font-size:14px; border:1px solid {theme.LINE};")
        self.v.addWidget(self.msg)
        self.sig = _ConnSig()
        self.sig.ok.connect(self._connected)
        self.sig.fail.connect(self._failed)
        self.start()

    def start(self, password=None, passphrase=None):
        h = self.host
        if h.auth == AUTH_PASSWORD and password is None:
            pw, ok = QtWidgets.QInputDialog.getText(self, h.name, f"Пароль для {h.address()}:",
                                                    QtWidgets.QLineEdit.Password)
            if not ok:
                return self._show("Отменено")
            password = pw
        pkey = None
        if h.auth == AUTH_TOKEN:
            pkey = token_pkey(self, self.store)
            if pkey is None:
                return self._show("Вход по Рутокену отменён или ключ не найден")
        self._show(f"Подключение к {h.address()}…")

        def work():
            try:
                cli = conn.connect(h, password=password, passphrase=passphrase, pkey=pkey)
                self.sig.ok.emit(cli)
            except Exception as e:  # noqa: BLE001
                self.sig.fail.emit(e)
        threading.Thread(target=work, daemon=True).start()

    def _show(self, text):
        self.msg.setText(text)
        self.msg.show()

    def _failed(self, e):
        if isinstance(e, conn.NeedPassphrase):
            pp, ok = QtWidgets.QInputDialog.getText(self, self.host.name, "Парольная фраза ключа:",
                                                    QtWidgets.QLineEdit.Password)
            if ok:
                return self.start(passphrase=pp)
        self._show(f"<span style='color:{theme.BAD}'>✖</span> {e}<br><br>"
                   f"<span style='font-size:12px'>Нажмите F5 или «Переподключить»</span>")
        self.status.emit(f"<span style='color:{theme.BAD}'>●</span> {self.host.name}: {e}")

    def _connected(self, cli):
        self.cli = cli
        self.msg.hide()
        try:
            chan = cli.invoke_shell(term="xterm-256color", width=120, height=32)
        except Exception as e:  # noqa: BLE001
            return self._failed(conn.ConnError(f"Не открыть оболочку: {e}"))
        self.term = TerminalWidget(chan, font_size=int(self.store.settings.get("font_size", 11)))
        self.term.highlight = bool(self.store.settings.get("highlight", True))
        self.term.disconnected.connect(lambda r: self.status.emit(
            f"<span style='color:{theme.WARN}'>●</span> {self.host.name} — {r}"))
        if self.host.sftp:
            sp = QtWidgets.QSplitter(QtCore.Qt.Vertical)
            sp.addWidget(self.term)
            try:
                sftp = cli.open_sftp()
                self.files = FilesPanel(sftp, self.host.name, self.store.settings.get("local_dir") or None)
                sp.addWidget(self.files)
                sp.setSizes([600, 340])
            except Exception as e:  # noqa: BLE001
                self.status.emit(f"SFTP недоступен: {e}")
            self.v.addWidget(sp, 1)
        else:
            self.v.addWidget(self.term, 1)
        self.term.setFocus()
        tr = cli.get_transport()
        cipher = tr.remote_cipher if tr else ""
        self.status.emit(f"<span style='color:{theme.OK}'>●</span> {self.host.name} — подключено · "
                         f"{self.host.address()} · {cipher} · ключ: {self.host.key_label()}")

    def reconnect(self):
        self.shutdown()
        for w in (self.term, self.files):
            if w:
                w.setParent(None)
        sp = self.findChild(QtWidgets.QSplitter)
        if sp:
            sp.setParent(None)
        self.term = self.files = None
        self.start()

    def shutdown(self):
        try:
            if self.term:
                self.term.close()
            if self.cli:
                self.cli.close()
        except Exception:  # noqa: BLE001
            pass


# ======================================================================= главное окно
class _UpdSig(QtCore.QObject):
    result = QtCore.Signal(object, bool)


class _StatusSig(QtCore.QObject):
    result = QtCore.Signal(dict)


class MainWindow(QtWidgets.QWidget):
    def __init__(self, store: Store):
        super().__init__(objectName="root")
        self.store = store
        self.alive: dict[str, bool | None] = {}
        self.setWindowTitle(f"PVR SSH {__version__}")
        self.setWindowIcon(QtGui.QIcon(os.path.join(assets(), "app.ico")))
        self.resize(1500, 920)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        # ---- шапка
        hd = QtWidgets.QFrame(objectName="header")
        hd.setFixedHeight(60)
        hl = QtWidgets.QHBoxLayout(hd)
        hl.setContentsMargins(16, 0, 16, 0)
        hl.addWidget(svg("pvr_mark.svg", 34, 34))
        t = QtWidgets.QLabel("PVR SSH")
        t.setStyleSheet("font-size:18px;font-weight:800;margin-left:8px")
        hl.addWidget(t)
        s = QtWidgets.QLabel("  терминал · файлы · ключи", objectName="muted")
        hl.addWidget(s)
        hl.addStretch(1)
        self.b_new = QtWidgets.QPushButton("＋ Новое подключение", objectName="primary")
        self.b_new.clicked.connect(self.new_host)
        self.b_rec = QtWidgets.QPushButton("⟳ Переподключить", objectName="ghost")
        self.b_rec.clicked.connect(self.reconnect_current)
        self.b_win = QtWidgets.QPushButton("▣ Winbox", objectName="ghost")
        self.b_win.clicked.connect(self.winbox)
        self.b_set = QtWidgets.QPushButton("⚙", objectName="ghost")
        self.b_set.setToolTip("Настройки")
        self.b_set.clicked.connect(self.settings)
        self.b_key = QtWidgets.QPushButton("🔑 Ключ Рутокена на сервер", objectName="ghost")
        self.b_key.setToolTip("Добавить SSH-ключ с Рутокена на сервер текущей вкладки, проверить вход и при желании отключить пароль")
        self.b_key.clicked.connect(self.install_token_key)
        self.b_upd = QtWidgets.QPushButton("", objectName="primary")
        self.b_upd.setStyleSheet(f"background:{theme.OK};color:#05301C")
        self.b_upd.hide()
        self.b_upd.clicked.connect(lambda: self.offer_update(self._upd))
        self._upd = None
        hl.addWidget(self.b_upd)
        for b in (self.b_new, self.b_rec, self.b_key, self.b_win, self.b_set):
            hl.addWidget(b)
        self.tok = QtWidgets.QToolButton()
        self.tok.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self._tok_css(theme.MUT)
        self.tok_menu = QtWidgets.QMenu(self)
        self.tok_menu.aboutToShow.connect(self._fill_token_menu)
        self.tok.setMenu(self.tok_menu)
        hl.addWidget(self.tok)
        self._tok_state = None
        self._tok_timer = QtCore.QTimer(self, interval=2000, timeout=self._poll_token)
        self._tok_timer.start()
        QtCore.QTimer.singleShot(100, self._poll_token)
        v.addWidget(hd)
        body = QtWidgets.QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        v.addLayout(body, 1)
        # ---- список серверов
        side = QtWidgets.QFrame(objectName="side")
        side.setFixedWidth(330)
        sl = QtWidgets.QVBoxLayout(side)
        sl.setContentsMargins(12, 12, 12, 12)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("🔍  Поиск сервера…")
        self.search.textChanged.connect(self.fill_tree)
        sl.addWidget(self.search)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.setIconSize(QtCore.QSize(12, 12))
        self.tree.itemDoubleClicked.connect(lambda it, _c: self.open_item(it))
        self.tree.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.tree_menu)
        sl.addWidget(self.tree, 1)
        leg = QtWidgets.QLabel(f"<span style='color:{theme.OK}'>●</span> на связи &nbsp; "
                               f"<span style='color:{theme.BAD}'>●</span> не отвечает &nbsp; "
                               f"<span style='color:{theme.MUT}'>●</span> проверяю", objectName="muted")
        leg.setStyleSheet("font-size:11px")
        sl.addWidget(leg)
        hint = QtWidgets.QLabel("Двойной клик — подключиться · правый клик — меню", objectName="muted")
        hint.setStyleSheet("font-size:11px")
        sl.addWidget(hint)
        self.b_ver = QtWidgets.QPushButton(f"PVR SSH v{__version__}  ·  что нового", objectName="ghost")
        self.b_ver.setToolTip("О программе, история изменений, проверка обновлений")
        self.b_ver.setStyleSheet("font-size:11px;padding:5px 8px;text-align:left")
        self.b_ver.clicked.connect(self.about)
        sl.addWidget(self.b_ver)
        body.addWidget(side)
        # ---- вкладки
        mw = QtWidgets.QWidget()
        ml = QtWidgets.QVBoxLayout(mw)
        ml.setContentsMargins(12, 10, 12, 8)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._tab_changed)
        empty = QtWidgets.QLabel("Выберите сервер слева двойным кликом")
        empty.setAlignment(QtCore.Qt.AlignCenter)
        empty.setStyleSheet(f"color:{theme.MUT}; font-size:15px;")
        self.empty = empty
        ml.addWidget(self.empty, 1)
        ml.addWidget(self.tabs, 1)
        self.tabs.hide()
        self.sb = QtWidgets.QLabel("", objectName="muted")
        self.sb.setStyleSheet("font-size:12px")
        ml.addWidget(self.sb)
        body.addWidget(mw, 1)
        self.statuses: dict[int, str] = {}
        # горячие клавиши
        QtGui.QShortcut(QtGui.QKeySequence("F5"), self, activated=self.reconnect_current)
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+Shift+W"), self,
                        activated=lambda: self.close_tab(self.tabs.currentIndex()))
        # проверка доступности
        self.ssig = _StatusSig()
        self.ssig.result.connect(self._apply_status)
        self.fill_tree()
        self._check_timer = QtCore.QTimer(self, interval=60000, timeout=self.check_all)
        self._check_timer.start()
        QtCore.QTimer.singleShot(300, self.check_all)
        # обновления: через 4 с после запуска и раз в 6 часов
        self.usig = _UpdSig()
        self.usig.result.connect(self._update_found)
        self._upd_timer = QtCore.QTimer(self, interval=6 * 3600 * 1000, timeout=lambda: self.check_update(False))
        self._upd_timer.start()
        QtCore.QTimer.singleShot(4000, lambda: self.check_update(False))

    # ---------------- список
    def fill_tree(self):
        q = self.search.text().strip().lower()
        cur = self.tree.currentItem().data(0, QtCore.Qt.UserRole) if self.tree.currentItem() else None
        self.tree.clear()
        for g in self.store.groups():
            hs = [h for h in self.store.hosts if h.group == g and (not q or q in (h.name + h.host + h.note).lower())]
            if not hs:
                continue
            gi = QtWidgets.QTreeWidgetItem([g.upper()])
            f = gi.font(0)
            f.setBold(True)
            f.setPointSize(8)
            gi.setFont(0, f)
            gi.setForeground(0, QtGui.QColor(theme.MUT))
            gi.setFlags(QtCore.Qt.ItemIsEnabled)
            self.tree.addTopLevelItem(gi)
            for h in hs:
                it = QtWidgets.QTreeWidgetItem([f"{h.name}\n{h.address()} · 🔑 {h.key_label()}"])
                it.setData(0, QtCore.Qt.UserRole, h.id)
                st = self.alive.get(h.id)
                it.setIcon(0, dot(theme.MUT if st is None else (theme.OK if st else theme.BAD)))
                tip = h.note or ""
                it.setToolTip(0, tip)
                gi.addChild(it)
                if h.id == cur:
                    self.tree.setCurrentItem(it)
            gi.setExpanded(True)

    def check_all(self):
        hosts = [(h.id, h.host, h.port) for h in self.store.hosts]

        def work():
            res = {}
            for hid, host, port in hosts:
                res[hid] = conn.tcp_alive(host, port, timeout=3)
            self.ssig.result.emit(res)
        threading.Thread(target=work, daemon=True).start()

    def _apply_status(self, res: dict):
        self.alive.update(res)
        self.fill_tree()

    def tree_menu(self, pos):
        it = self.tree.itemAt(pos)
        hid = it.data(0, QtCore.Qt.UserRole) if it else None
        m = QtWidgets.QMenu(self)
        if hid:
            h = self.store.get(hid)
            a_open = m.addAction("Подключиться")
            a_win = m.addAction("Открыть в Winbox") if h and h.kind == KIND_MIKROTIK else None
            a_copy = m.addAction("Скопировать команду ssh")
            m.addSeparator()
            a_edit = m.addAction("Изменить…")
            a_dup = m.addAction("Дублировать")
            a_del = m.addAction("Удалить")
        a_new = m.addAction("Новое подключение…")
        act = m.exec(self.tree.viewport().mapToGlobal(pos))
        if not act:
            return
        if act == a_new:
            return self.new_host()
        if not hid:
            return
        if act == a_open:
            self.open_item(it)
        elif a_win and act == a_win:
            self.winbox(h)
        elif act == a_copy:
            key = f'-i "{h.key_path}" ' if h.auth == AUTH_KEY and h.key_path else ""
            port = f"-p {h.port} " if h.port != 22 else ""
            QtWidgets.QApplication.clipboard().setText(f"ssh {key}{port}{h.user}@{h.host}")
        elif act == a_edit:
            if HostDialog(self.store, h, self).exec():
                self.fill_tree()
        elif act == a_dup:
            from dataclasses import replace
            import uuid
            self.store.upsert(replace(h, id=uuid.uuid4().hex[:12], name=h.name + " (копия)"))
            self.fill_tree()
        elif act == a_del:
            if QtWidgets.QMessageBox.question(self, "Удалить", f"Удалить «{h.name}» из списка?") == QtWidgets.QMessageBox.Yes:
                self.store.delete(hid)
                self.fill_tree()

    def new_host(self):
        if HostDialog(self.store, None, self).exec():
            self.fill_tree()
            self.check_all()

    # ---------------- сессии
    def open_item(self, it):
        hid = it.data(0, QtCore.Qt.UserRole) if it else None
        h = self.store.get(hid) if hid else None
        if not h:
            return
        s = Session(h, self.store)
        i = self.tabs.addTab(s, h.name)
        s.status.connect(lambda txt, s=s: self._set_status(s, txt))
        self.tabs.setCurrentIndex(i)
        self.empty.hide()
        self.tabs.show()

    def _set_status(self, s, txt):
        self.statuses[id(s)] = txt
        if self.tabs.currentWidget() is s:
            self.sb.setText(txt)

    def _tab_changed(self, i):
        w = self.tabs.widget(i)
        self.sb.setText(self.statuses.get(id(w), "") if w else "")
        if w and getattr(w, "term", None):
            w.term.setFocus()

    def close_tab(self, i):
        w = self.tabs.widget(i)
        if not w:
            return
        w.shutdown()
        self.tabs.removeTab(i)
        w.deleteLater()
        if self.tabs.count() == 0:
            self.tabs.hide()
            self.empty.show()
            self.sb.setText("")

    def reconnect_current(self):
        w = self.tabs.currentWidget()
        if w:
            w.reconnect()

    # ---------------- Winbox / настройки
    def winbox(self, h: Host | None = None):
        if h is None:
            w = self.tabs.currentWidget()
            h = w.host if w else None
            if h is None and self.tree.currentItem():
                h = self.store.get(self.tree.currentItem().data(0, QtCore.Qt.UserRole))
        exe = self.store.settings.get("winbox") or ""
        if not exe or not os.path.exists(exe):
            exe, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Где лежит winbox.exe?", "C:\\", "Winbox (*.exe)")
            if not exe:
                return
            self.store.settings["winbox"] = exe
            self.store.save()
        args = [exe]
        if h:
            args += [h.host, h.user]
        try:
            subprocess.Popen(args, close_fds=True)
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, "Winbox", str(e))

    def settings(self):
        d = QtWidgets.QDialog(self)
        d.setWindowTitle("Настройки")
        f = QtWidgets.QFormLayout(d)
        fs = QtWidgets.QSpinBox()
        fs.setRange(8, 24)
        fs.setValue(int(self.store.settings.get("font_size", 11)))
        f.addRow("Размер шрифта терминала", fs)
        wb = QtWidgets.QLineEdit(self.store.settings.get("winbox", ""))
        f.addRow("Путь к winbox.exe", wb)
        ld = QtWidgets.QLineEdit(self.store.settings.get("local_dir", ""))
        ld.setPlaceholderText("папка, открываемая слева в файлах (по умолчанию — домашняя)")
        f.addRow("Стартовая папка", ld)
        hlc = QtWidgets.QCheckBox("Подсвечивать вывод и строку-приглашение (root@сервер)")
        hlc.setChecked(bool(self.store.settings.get("highlight", True)))
        f.addRow("Раскраска", hlc)
        auc = QtWidgets.QCheckBox("Проверять обновления на GitHub при запуске")
        auc.setChecked(bool(self.store.settings.get("auto_update", True)))
        f.addRow("Обновления", auc)
        pk = QtWidgets.QLineEdit(self.store.settings.get("pkcs11_lib", ""))
        pk.setPlaceholderText(f"по умолчанию {rt.default_lib()}")
        f.addRow("Драйвер Рутокена (PKCS#11)", pk)
        info = QtWidgets.QLabel(f"Список серверов: {self.store.path}", objectName="muted")
        info.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        f.addRow(info)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        f.addRow(bb)
        if d.exec():
            self.store.settings.update(font_size=fs.value(), winbox=wb.text().strip(), local_dir=ld.text().strip(),
                                       pkcs11_lib=pk.text().strip(), highlight=hlc.isChecked(),
                                       auto_update=auc.isChecked())
            self.store.save()
            for i in range(self.tabs.count()):
                w = self.tabs.widget(i)
                if getattr(w, "term", None):
                    w.term.set_font_size(fs.value())
                    w.term.highlight = hlc.isChecked()
                    w.term.update()

    # ---------------- о программе и обновления
    def check_update(self, manual: bool):
        if not manual and not self.store.settings.get("auto_update", True):
            return

        def work():
            try:
                self.usig.result.emit(updater.latest(), manual)
            except Exception as e:  # noqa: BLE001
                self.usig.result.emit(e, manual)
        threading.Thread(target=work, daemon=True).start()

    def _update_found(self, info, manual: bool):
        if isinstance(info, Exception):
            if manual:
                QtWidgets.QMessageBox.warning(self, "Обновления", f"Не удалось проверить обновления:\n{info}")
            return
        if info.get("url") and updater.newer(info["version"], __version__):
            self._upd = info
            self.b_upd.setText(f"⬆ Обновить до {info['version']}")
            self.b_upd.show()
            if manual:
                self.offer_update(info)
        elif manual:
            QtWidgets.QMessageBox.information(self, "Обновления", f"У вас последняя версия — {__version__}.")

    def offer_update(self, info):
        if not info:
            return
        d = QtWidgets.QDialog(self)
        d.setWindowTitle("Доступно обновление")
        d.resize(620, 480)
        v = QtWidgets.QVBoxLayout(d)
        t = QtWidgets.QLabel(f"<b style='font-size:16px'>PVR SSH {info['version']}</b>"
                             f"<br><span style='color:{theme.MUT}'>у вас {__version__}</span>")
        v.addWidget(t)
        tb = QtWidgets.QTextBrowser()
        tb.setOpenExternalLinks(True)
        tb.setMarkdown(info.get("notes") or "Без описания.")
        v.addWidget(tb, 1)
        note = QtWidgets.QLabel("Список серверов и настройки сохранятся. Программа закроется, установит новую версию и откроется снова.",
                                objectName="muted")
        note.setWordWrap(True)
        v.addWidget(note)
        bar = QtWidgets.QProgressBar()
        bar.hide()
        v.addWidget(bar)
        bb = QtWidgets.QHBoxLayout()
        later = QtWidgets.QPushButton("Позже", objectName="ghost")
        go = QtWidgets.QPushButton("Обновить сейчас", objectName="primary")
        bb.addStretch(1)
        bb.addWidget(later)
        bb.addWidget(go)
        v.addLayout(bb)
        later.clicked.connect(d.reject)

        def do():
            go.setEnabled(False)
            later.setEnabled(False)
            bar.show()
            box = {}

            def prog(got, total):
                box["p"] = (got, total)

            def work():
                try:
                    box["path"] = updater.download(info["url"], prog)
                except Exception as e:  # noqa: BLE001
                    box["err"] = e
            th = threading.Thread(target=work, daemon=True)
            th.start()
            while th.is_alive():
                got, total = box.get("p", (0, 0))
                bar.setMaximum(max(total, 1))
                bar.setValue(got)
                QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 50)
                th.join(0.05)
            if "err" in box:
                QtWidgets.QMessageBox.critical(d, "Обновление", f"Не удалось скачать: {box['err']}")
                go.setEnabled(True)
                later.setEnabled(True)
                return
            try:
                updater.run_installer(box["path"])
            except OSError as e:
                QtWidgets.QMessageBox.critical(d, "Обновление", f"Не удалось запустить установщик: {e}")
                return
            d.accept()
            self.close()
            QtWidgets.QApplication.quit()
        go.clicked.connect(do)
        d.exec()

    def about(self):
        d = QtWidgets.QDialog(self)
        d.setWindowTitle("О программе")
        d.resize(700, 600)
        v = QtWidgets.QVBoxLayout(d)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(svg("pvr_mark.svg", 64, 64))
        info = QtWidgets.QLabel(
            f"<b style='font-size:20px'>PVR SSH</b> &nbsp;<span style='color:{theme.MUT}'>версия {__version__}</span><br>"
            "SSH-клиент: терминал с подсветкой, файлы (SFTP), вход по ключу и по Рутокену, MikroTik/Winbox.<br><br>"
            f"{CONTACTS[0]}<br>✉ <a style='color:{theme.ACCENT}' href='mailto:{CONTACTS[1]}'>{CONTACTS[1]}</a> &nbsp; · &nbsp;"
            f"<a style='color:{theme.ACCENT}' href='{CONTACTS[2]}'>GitHub</a> &nbsp; · &nbsp; лицензия MIT")
        info.setOpenExternalLinks(True)
        info.setWordWrap(True)
        top.addWidget(info, 1)
        v.addLayout(top)
        h = QtWidgets.QLabel("ЧТО НОВОГО", objectName="muted")
        h.setStyleSheet("font-size:11px;font-weight:700;letter-spacing:1px;margin-top:8px")
        v.addWidget(h)
        tb = QtWidgets.QTextBrowser()
        tb.setOpenExternalLinks(True)
        tb.setMarkdown(changelog_text())
        v.addWidget(tb, 1)
        bb = QtWidgets.QHBoxLayout()
        chk = QtWidgets.QPushButton("Проверить обновления", objectName="ghost")
        chk.clicked.connect(lambda: self.check_update(True))
        ok = QtWidgets.QPushButton("Закрыть", objectName="primary")
        ok.clicked.connect(d.accept)
        bb.addWidget(chk)
        bb.addStretch(1)
        bb.addWidget(ok)
        v.addLayout(bb)
        d.exec()

    # ---------------- ключ Рутокена на сервер
    def _bg(self, fn, text):
        """Выполнить fn() в фоне, не замораживая окно. Возвращает результат или бросает исключение."""
        box = {}

        def work():
            try:
                box["r"] = fn()
            except BaseException as e:  # noqa: BLE001
                box["e"] = e
        th = threading.Thread(target=work, daemon=True)
        th.start()
        self.sb.setText(text)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            while th.is_alive():
                QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 50)
                th.join(0.03)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        if "e" in box:
            raise box["e"]
        return box.get("r")

    def install_token_key(self):
        s = self.tabs.currentWidget()
        if not s or not getattr(s, "cli", None) or not s.cli.get_transport() or not s.cli.get_transport().is_active():
            QtWidgets.QMessageBox.information(self, "Ключ на сервер", "Сначала подключитесь к серверу (откройте вкладку с терминалом).")
            return
        h, cli = s.host, s.cli
        k = self._token_key()
        if not k:
            QtWidgets.QMessageBox.warning(self, "Ключ на сервер", "Рутокен не вставлен или на нём нет SSH-ключа «PVR-SSH».\n"
                                          "Вставьте токен; если ключа нет — «Рутокен» → «Создать SSH-ключ на токене».")
            return
        line = rt.openssh_line(k, ki.TAG)
        ros = ki.is_routeros(cli)
        try:
            user = h.user if ros else self._bg(lambda: ki.linux_user(cli), "Определяю пользователя…")
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Ключ на сервер", str(e))
            return
        if QtWidgets.QMessageBox.question(
                self, "Ключ на сервер",
                f"Добавить SSH-ключ Рутокена пользователю «{user}» на {'роутере' if ros else 'сервере'} {h.name} ({h.host})?\n\n"
                f"Ключ: {rt.fingerprint(k)}\nСтарые ключи и пароль пока остаются.") != QtWidgets.QMessageBox.Yes:
            return
        try:
            st = self._bg(lambda: ki.ros_add(cli, user, line) if ros else ki.linux_add(cli, line), "Добавляю ключ…")
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Ключ на сервер", f"Не получилось: {e}")
            return
        msg = "Ключ добавлен." if st == "added" else "Этот ключ на сервере уже был."
        # проверка входа по токену отдельным подключением
        from dataclasses import replace
        th = replace(h, auth=AUTH_TOKEN, user=user)
        pkey = token_pkey(self, self.store)
        if pkey is None:
            QtWidgets.QMessageBox.information(self, "Ключ на сервер", msg + "\n\nВход по Рутокену не проверен (не введён PIN). "
                                              "Отключать пароль без проверки не предлагаю.")
            return
        try:
            c2 = self._bg(lambda: conn.connect(th, pkey=pkey), "Проверяю вход по Рутокену…")
            c2.close()
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Ключ на сервер", msg + f"\n\nНО проверочный вход по Рутокену НЕ удался:\n{e}\n\n"
                                          "Пароль не трогаю.")
            return
        if h.user == user and h.auth != AUTH_TOKEN:
            h.auth = AUTH_TOKEN
            self.store.upsert(h)
            self.fill_tree()
        if ros:
            q = (f"{msg} Вход по Рутокену проверен — работает ✔\n\n"
                 "Отключить вход по SSH с паролем на этом роутере?\n\n"
                 "• Касается всех пользователей SSH роутера; Winbox и API с паролем продолжат работать.\n"
                 "• Функции MikroMon, которые ходят на роутер по SSH с паролем (скрипты, Safe Mode), перестанут работать.\n"
                 "• Вернуть: /ip ssh set password-authentication=yes-if-no-key (через Winbox).")
        else:
            q = (f"{msg} Вход по Рутокену проверен — работает ✔\n\n"
                 "Отключить вход по логину и паролю на этом сервере?\n\n"
                 "• После этого по SSH пустит только по ключам (Рутокен и прежние ключи).\n"
                 f"• Вернуть пароль: через консоль хостера удалить {ki.DROPIN} и перезапустить ssh.")
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, "Удалить вход по паролю?", q, parent=self)
        yes = box.addButton("Да, отключить пароль", QtWidgets.QMessageBox.YesRole)
        box.addButton("Нет, оставить", QtWidgets.QMessageBox.NoRole)
        box.exec()
        if box.clickedButton() is not yes:
            self.sb.setText(f"{h.name}: ключ Рутокена добавлен, вход проверен; пароль оставлен.")
            return
        try:
            if ros:
                res = self._bg(lambda: ki.ros_disable_password(cli), "Отключаю пароль…")
            else:
                try:
                    res = self._bg(lambda: ki.linux_disable_password(cli), "Отключаю пароль…")
                except ki.InstallError as e:
                    if str(e) != "NEED_SUDO":
                        raise
                    pw, ok = QtWidgets.QInputDialog.getText(self, "sudo", f"Пароль sudo для {user}:", QtWidgets.QLineEdit.Password)
                    if not ok:
                        return
                    res = self._bg(lambda: ki.linux_disable_password(cli, pw), "Отключаю пароль…")
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Удалить вход по паролю", f"Не получилось: {e}")
            return
        # контрольный вход по Рутокену уже после отключения пароля
        try:
            c3 = self._bg(lambda: conn.connect(th, pkey=pkey), "Контрольный вход по Рутокену…")
            c3.close()
            chk = "Контрольный вход по Рутокену после отключения — работает ✔"
        except Exception as e:  # noqa: BLE001
            chk = f"⚠ Контрольный вход по Рутокену НЕ удался: {e}\nНЕ закрывайте эту вкладку — через неё можно вернуть пароль."
        QtWidgets.QMessageBox.information(self, "Готово", f"{res}\n\n{chk}")
        self.sb.setText(f"{h.name}: {res}")

    # ---------------- Рутокен
    def _tok_css(self, color):
        self.tok.setStyleSheet(f"QToolButton{{background:{theme.PANEL};border:1px solid {theme.LINE};border-radius:8px;"
                               f"padding:7px 12px;margin-left:10px;color:{color};font-weight:600}}"
                               "QToolButton::menu-indicator{image:none}")

    def _poll_token(self):
        t = get_token(self.store)
        if not t.lock.acquire(blocking=False):
            return
        try:
            info = t.present()
        finally:
            t.lock.release()
        if info is None:
            state = ("none", t.load_error and "нет драйвера" or "не вставлен")
            color = theme.MUT if t.load_error else theme.WARN
        elif t.logged_in:
            state, color = ("in", f"вход выполнен · {info['serial'][-6:]}"), theme.OK
        else:
            state, color = ("ok", f"вставлен · {info['serial'][-6:]}"), theme.WARN
        if state != self._tok_state:
            self._tok_state = state
            self.tok.setText(f"●  Рутокен — {state[1]}  ▾")
            self._tok_css(color)
            self.tok.setToolTip(t.load_error or (info and f"{info['manufacturer']} {info['model']} · № {info['serial']}") or "")

    def _fill_token_menu(self):
        m = self.tok_menu
        m.clear()
        t = get_token(self.store)
        info = t.present()
        if info is None:
            a = m.addAction(t.load_error or "Рутокен не вставлен")
            a.setEnabled(False)
            m.addSeparator()
            m.addAction("Путь к драйверу PKCS#11…", self.settings)
            return
        a = m.addAction(f"{info['label'] or info['model']} · № {info['serial']}")
        a.setEnabled(False)
        m.addSeparator()
        if t.logged_in:
            m.addAction("Выйти (забыть PIN)", lambda: (t.logout(), self._poll_token()))
        else:
            m.addAction("Войти (ввести PIN)", lambda: (token_login(self, self.store), self._poll_token()))
        m.addSeparator()
        m.addAction("Создать SSH-ключ на токене…", self._token_generate)
        m.addAction("Скопировать открытый ключ", lambda: self._token_pub(copy=True))
        m.addAction("Сохранить открытый ключ в файл…", lambda: self._token_pub(copy=False))
        m.addSeparator()
        m.addAction("Сменить PIN пользователя…", self._token_change_pin)

    def _token_key(self, need_login=False):
        t = get_token(self.store)
        if need_login and not token_login(self, self.store):
            return None
        try:
            return t.find_key(TOKEN_LABEL)
        except rt.TokenError as e:
            QtWidgets.QMessageBox.warning(self, "Рутокен", str(e))
            return None

    def _token_generate(self):
        k = self._token_key()
        if k:
            QtWidgets.QMessageBox.information(self, "Рутокен", f"SSH-ключ «{TOKEN_LABEL}» уже есть на токене:\n"
                                              f"{rt.fingerprint(k)}\n\nВторой создавать не нужно.")
            return
        r = QtWidgets.QMessageBox.question(
            self, "Создать SSH-ключ на токене",
            f"На Рутокене будет создан ключ RSA-2048 с именем «{TOKEN_LABEL}».\n\n"
            "• Закрытая часть создаётся внутри токена и никогда его не покидает — скопировать её нельзя.\n"
            "• Уже записанные на токене подписи и сертификаты (ЭЦП) не затрагиваются, форматирование НЕ выполняется.\n"
            "• Нужен PIN пользователя.\n\nСоздать?")
        if r != QtWidgets.QMessageBox.Yes or not token_login(self, self.store):
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            k = get_token(self.store).generate_rsa(TOKEN_LABEL)
        except (rt.TokenError, ValueError) as e:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.critical(self, "Рутокен", f"Не удалось создать ключ: {e}")
            return
        QtWidgets.QApplication.restoreOverrideCursor()
        QtWidgets.QApplication.clipboard().setText(rt.openssh_line(k, "rutoken-pvr-ssh"))
        QtWidgets.QMessageBox.information(self, "Рутокен", f"Ключ создан: {rt.fingerprint(k)}\n\n"
                                          "Открытый ключ скопирован в буфер обмена — его добавляют на серверы.")
        self._poll_token()

    def _token_pub(self, copy: bool):
        k = self._token_key()
        if not k:
            QtWidgets.QMessageBox.information(self, "Рутокен", f"На токене нет ключа «{TOKEN_LABEL}». Сначала создайте его.")
            return
        line = rt.openssh_line(k, "rutoken-pvr-ssh")
        if copy:
            QtWidgets.QApplication.clipboard().setText(line)
            self.sb.setText(f"Открытый ключ Рутокена скопирован · {rt.fingerprint(k)}")
            return
        start = os.path.join(KEYS if os.path.isdir(KEYS) else os.path.expanduser("~"), "rutoken_pvr_ssh.pub")
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Открытый ключ Рутокена", start, "*.pub")
        if p:
            with open(p, "w", encoding="ascii", newline="\n") as f:
                f.write(line + "\n")
            self.sb.setText(f"Сохранено: {p}")

    def _token_change_pin(self):
        t = get_token(self.store)
        old, ok = QtWidgets.QInputDialog.getText(self, "Сменить PIN", "Текущий PIN пользователя:", QtWidgets.QLineEdit.Password)
        if not ok:
            return
        new, ok = QtWidgets.QInputDialog.getText(self, "Сменить PIN", "Новый PIN (от 6 символов):", QtWidgets.QLineEdit.Password)
        if not ok:
            return
        new2, ok = QtWidgets.QInputDialog.getText(self, "Сменить PIN", "Новый PIN ещё раз:", QtWidgets.QLineEdit.Password)
        if not ok:
            return
        if new != new2 or len(new) < 6:
            QtWidgets.QMessageBox.warning(self, "Сменить PIN", "PIN не совпали или короче 6 символов")
            return
        try:
            t.change_pin(old, new)
            QtWidgets.QMessageBox.information(self, "Сменить PIN", "PIN изменён. Запомните его: после 10 неверных попыток токен блокируется.")
        except rt.TokenError as e:
            QtWidgets.QMessageBox.critical(self, "Сменить PIN", str(e))

    def closeEvent(self, e):
        if TOKEN is not None:
            TOKEN.logout()
        for i in range(self.tabs.count()):
            self.tabs.widget(i).shutdown()
        super().closeEvent(e)
