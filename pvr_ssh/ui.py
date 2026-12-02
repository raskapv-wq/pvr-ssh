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
from . import scanner
from .store import AUTH_KEY, AUTH_PASSWORD, AUTH_TOKEN, KEYS, KIND_MIKROTIK, KIND_SSH, Host, Store
from .terminal import TerminalWidget


def assets() -> str:
    if getattr(sys, "frozen", False):
        return os.path.join(sys._MEIPASS, "assets")  # type: ignore[attr-defined]
    return os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets")


def _doc(name: str, missing: str) -> str:
    base = sys._MEIPASS if getattr(sys, "frozen", False) else os.path.dirname(os.path.dirname(__file__))  # type: ignore[attr-defined]
    try:
        with open(os.path.join(base, name), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return missing


def changelog_text() -> str:
    return _doc("CHANGELOG.md", "История изменений недоступна.")


def manual_sections() -> list[tuple[str, str]]:
    """Руководство (MANUAL.md) по разделам «## …»: [(заголовок, текст)]."""
    text = _doc("MANUAL.md", "# Руководство\n\nФайл руководства не найден.")
    parts, title, buf = [], "Введение", []
    for line in text.splitlines():
        if line.startswith("## "):
            if "".join(buf).strip():
                parts.append((title, "\n".join(buf)))
            title, buf = line[3:].strip(), []
        elif not line.startswith("# "):
            buf.append(line)
    if "".join(buf).strip():
        parts.append((title, "\n".join(buf)))
    return parts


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
        tr = QtWidgets.QHBoxLayout()
        tr.addSpacing(24)
        tr.addWidget(QtWidgets.QLabel("Какой Рутокен:", objectName="muted"))
        self.e_tok = QtWidgets.QComboBox()
        self.e_tok.addItem("Автоматически — найти токен с ключом", "|")
        try:
            for t, k in get_lib(store).keys_everywhere(TOKEN_LABEL):
                self.e_tok.addItem(f"{t.title} · {rt.fingerprint(k)[:19]}…", f"{rt.fingerprint(k)}|{t.serial}")
        except Exception:  # noqa: BLE001
            pass
        cur = f"{self.h.token_fp}|{self.h.token_serial}"
        if self.h.token_fp and self.e_tok.findData(cur) < 0:
            self.e_tok.addItem(f"Рутокен № {self.h.token_serial or '?'} (не вставлен)", cur)
        self.e_tok.setCurrentIndex(max(0, self.e_tok.findData(cur)))
        tr.addWidget(self.e_tok, 1)
        bl.addLayout(tr)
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
        h.token_fp, h.token_serial = (self.e_tok.currentData() or "|").split("|", 1)
        h.sftp = self.e_sftp.isChecked() and h.kind != KIND_MIKROTIK
        h.note = self.e_note.text().strip()
        self.store.upsert(h)
        self.accept()


# ======================================================================= сканирование сети
class _ScanSig(QtCore.QObject):
    found = QtCore.Signal(object)
    progress = QtCore.Signal(int, int)
    done = QtCore.Signal()


class ScanDialog(QtWidgets.QDialog):
    """Ищет в подсети адреса с открытым портом SSH и добавляет выбранные в список."""

    def __init__(self, store: Store, parent=None):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("Сканирование сети")
        self.resize(900, 640)
        self.scan = None
        self.added = 0
        v = QtWidgets.QVBoxLayout(self)
        f = QtWidgets.QFormLayout()
        self.e_net = QtWidgets.QComboBox()
        self.e_net.setEditable(True)
        nets = scanner.local_networks()
        self.e_net.addItems(nets or ["192.168.1.0/24"])
        self.e_net.setToolTip("Подсеть (192.168.1.0/24), диапазон (10.0.0.1-50) или несколько через запятую")
        f.addRow("Сеть", self.e_net)
        self.e_port = QtWidgets.QLineEdit("22")
        self.e_port.setToolTip("Можно несколько портов через запятую, например 22, 10022")
        f.addRow("Порты SSH", self.e_port)
        v.addLayout(f)
        r = QtWidgets.QHBoxLayout()
        self.b_go = QtWidgets.QPushButton("Сканировать", objectName="primary")
        self.b_go.clicked.connect(self.toggle)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setFormat("%v из %m")
        self.l_st = QtWidgets.QLabel("", objectName="muted")
        r.addWidget(self.b_go)
        r.addWidget(self.bar, 1)
        r.addWidget(self.l_st)
        v.addLayout(r)
        self.tbl = QtWidgets.QTableWidget(0, 5)
        self.tbl.setHorizontalHeaderLabels(["", "Адрес", "Что это", "Имя в сети", "Ответ сервера"])
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(4, QtWidgets.QHeaderView.Stretch)
        self.tbl.setColumnWidth(0, 30)
        self.tbl.setColumnWidth(1, 160)
        self.tbl.setColumnWidth(2, 140)
        self.tbl.setColumnWidth(3, 200)
        self.tbl.verticalHeader().hide()
        self.tbl.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.tbl.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        v.addWidget(self.tbl, 1)
        g = QtWidgets.QHBoxLayout()
        g.addWidget(QtWidgets.QLabel("Группа:"))
        self.e_group = QtWidgets.QComboBox()
        self.e_group.setEditable(True)
        self.e_group.addItems(["Найдено при сканировании"] + [x for x in store.groups() if x != "Найдено при сканировании"])
        g.addWidget(self.e_group, 1)
        g.addWidget(QtWidgets.QLabel("Пользователь:"))
        self.e_user = QtWidgets.QLineEdit("root")
        self.e_user.setFixedWidth(160)
        self.e_user.setToolTip("Для MikroTik, если поле оставить root, будет подставлен admin")
        g.addWidget(self.e_user)
        g.addWidget(QtWidgets.QLabel("Вход:"))
        self.e_auth = QtWidgets.QComboBox()
        self.e_auth.addItem("Ключ из файла", AUTH_KEY)
        self.e_auth.addItem("Рутокен", AUTH_TOKEN)
        self.e_auth.addItem("Пароль", AUTH_PASSWORD)
        g.addWidget(self.e_auth)
        v.addLayout(g)
        b = QtWidgets.QHBoxLayout()
        a1 = QtWidgets.QPushButton("Отметить все", objectName="ghost")
        a1.clicked.connect(lambda: self._mark_all(True))
        a2 = QtWidgets.QPushButton("Снять все", objectName="ghost")
        a2.clicked.connect(lambda: self._mark_all(False))
        b.addWidget(a1)
        b.addWidget(a2)
        b.addStretch(1)
        self.b_add = QtWidgets.QPushButton("Добавить отмеченные", objectName="primary")
        self.b_add.clicked.connect(self.add_selected)
        close = QtWidgets.QPushButton("Закрыть", objectName="ghost")
        close.clicked.connect(self.reject)
        b.addWidget(self.b_add)
        b.addWidget(close)
        v.addLayout(b)
        self.sig = _ScanSig()
        self.sig.found.connect(self._found)
        self.sig.progress.connect(lambda d, t: (self.bar.setMaximum(t), self.bar.setValue(d)))
        self.sig.done.connect(self._done)
        self.rows: list[dict] = []
        self.known = {(h.host, int(h.port)) for h in store.hosts}

    def toggle(self):
        if self.scan:
            self.scan.stop.set()
            self.b_go.setEnabled(False)
            self.l_st.setText("останавливаю…")
            return
        try:
            ips = scanner.parse_targets(self.e_net.currentText())
            ports = scanner.parse_ports(self.e_port.text())
        except ValueError as e:
            QtWidgets.QMessageBox.warning(self, "Сканирование", str(e))
            return
        if not ips:
            return
        if len(ips) * len(ports) > 4096 and QtWidgets.QMessageBox.question(
                self, "Сканирование", f"Будет проверено {len(ips) * len(ports)} адресов/портов — это может занять несколько минут. "
                "Продолжить?") != QtWidgets.QMessageBox.Yes:
            return
        self.tbl.setRowCount(0)
        self.rows = []
        self.scan = scanner.Scan(ips, ports)
        self.bar.setMaximum(len(self.scan.jobs))
        self.bar.setValue(0)
        self.b_go.setText("Остановить")
        self.l_st.setText("ищу…")
        self.scan.run(self.sig.found.emit, self.sig.progress.emit, self.sig.done.emit)

    def _found(self, r):
        known = (r["ip"], r["port"]) in self.known
        self.rows.append(r)
        i = self.tbl.rowCount()
        self.tbl.insertRow(i)
        chk = QtWidgets.QTableWidgetItem()
        chk.setFlags(QtCore.Qt.ItemIsUserCheckable | QtCore.Qt.ItemIsEnabled)
        chk.setCheckState(QtCore.Qt.Unchecked if known else QtCore.Qt.Checked)
        self.tbl.setItem(i, 0, chk)
        addr = r["ip"] + ("" if r["port"] == 22 else f":{r['port']}")
        self.tbl.setItem(i, 1, QtWidgets.QTableWidgetItem(addr + ("  (уже в списке)" if known else "")))
        self.tbl.setItem(i, 2, QtWidgets.QTableWidgetItem(r["kind"]))
        self.tbl.setItem(i, 3, QtWidgets.QTableWidgetItem(r["name"]))
        self.tbl.setItem(i, 4, QtWidgets.QTableWidgetItem(r["banner"]))
        if known:
            for c in range(1, 5):
                self.tbl.item(i, c).setForeground(QtGui.QColor(theme.MUT))
        self.l_st.setText(f"найдено: {len(self.rows)}")

    def _done(self):
        stopped = self.scan and self.scan.stop.is_set()
        self.scan = None
        self.b_go.setEnabled(True)
        self.b_go.setText("Сканировать")
        self.l_st.setText(("остановлено" if stopped else "готово") + f" · найдено: {len(self.rows)}")
        self.tbl.sortItems(1)
        order = {self.tbl.item(i, 1).text().split()[0]: i for i in range(self.tbl.rowCount())}
        self.rows.sort(key=lambda r: order.get(r["ip"] + ("" if r["port"] == 22 else f":{r['port']}"), 0))

    def _mark_all(self, on: bool):
        for i in range(self.tbl.rowCount()):
            self.tbl.item(i, 0).setCheckState(QtCore.Qt.Checked if on else QtCore.Qt.Unchecked)

    def add_selected(self):
        group = self.e_group.currentText().strip() or "Найдено при сканировании"
        user = self.e_user.text().strip() or "root"
        auth = self.e_auth.currentData()
        key = next((os.path.join(KEYS, n) for n in ("id_ed25519", "id_ecdsa", "id_rsa")
                    if os.path.exists(os.path.join(KEYS, n))), "")
        n = 0
        for i in range(self.tbl.rowCount()):
            if self.tbl.item(i, 0).checkState() != QtCore.Qt.Checked:
                continue
            addr = self.tbl.item(i, 1).text().split()[0]
            ip, _, port = addr.partition(":")
            port = int(port or 22)
            if (ip, port) in self.known:
                continue
            kind = self.tbl.item(i, 2).text()
            name = self.tbl.item(i, 3).text().split(".")[0] or ip
            mt = kind == "MikroTik"
            self.store.hosts.append(Host(name=name, host=ip, port=port, group=group,
                                         user=("admin" if mt and user == "root" else user), auth=auth,
                                         key_path=key if auth == AUTH_KEY else "",
                                         kind=KIND_MIKROTIK if mt else KIND_SSH, sftp=not mt,
                                         note=f"найден сканированием: {kind}"))
            self.known.add((ip, port))
            self.tbl.item(i, 0).setCheckState(QtCore.Qt.Unchecked)
            self.tbl.item(i, 1).setText(addr + "  (добавлен)")
            n += 1
        if n:
            self.store.save()
            self.added += n
        QtWidgets.QMessageBox.information(self, "Сканирование", f"Добавлено в группу «{group}»: {n}." if n else
                                          "Ничего не отмечено (или уже есть в списке).")

    def reject(self):
        if self.scan:
            self.scan.stop.set()
        super().reject()


# ======================================================================= сессия
# ======================================================================= Рутокен
LIB: rt.Library | None = None
TOKEN_LABEL = "PVR-SSH"


def get_lib(store: Store) -> rt.Library:
    global LIB
    path = store.settings.get("pkcs11_lib") or rt.default_lib()
    if LIB is None or LIB.lib_path != path:
        if LIB is not None:
            LIB.logout_all()
        LIB = rt.Library(path)
    return LIB


def token_login(parent, t: rt.Token) -> bool:
    """Спросить PIN этого токена, если ещё не вошли. True — вход выполнен."""
    if t.logged_in:
        return True
    hint = t.pin_hint()
    while True:
        txt = f"PIN пользователя: {t.title}"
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
                QtWidgets.QMessageBox.critical(parent, "Рутокен", f"{t.title}: {e}")
                return False
            hint = f"{e}. {t.pin_hint()}".strip(". ")


def choose_token(parent, tokens: list, title: str, text: str, allow_all: bool = False):
    """Выбор токена из нескольких. -> токен, 'all' или None."""
    if len(tokens) == 1 and not allow_all:
        return tokens[0]
    items = [t.title for t in tokens] + (["Все сразу"] if allow_all and len(tokens) > 1 else [])
    if len(items) == 1:
        return tokens[0]
    it, ok = QtWidgets.QInputDialog.getItem(parent, title, text, items, 0, False)
    if not ok:
        return None
    return "all" if it == "Все сразу" else tokens[items.index(it)]


def token_candidates(parent, store: Store, h: Host | None):
    """Ключи PVR-SSH на всех вставленных токенах; привязанный к серверу — первым.
    -> [(токен, ключ)] или None (с сообщением), если ключей нет."""
    L = get_lib(store)
    found = L.keys_everywhere(TOKEN_LABEL)
    if not found:
        msg = L.load_error or ("Рутокен не вставлен" if not L.devices() else
                               f"Ни на одном вставленном Рутокене нет SSH-ключа «{TOKEN_LABEL}».\n"
                               "Создайте его: кнопка «Рутокен» в шапке → «Создать SSH-ключ на токене».")
        QtWidgets.QMessageBox.warning(parent, "Рутокен", msg)
        return None
    if h and h.token_fp:
        bound = [c for c in found if rt.fingerprint(c[1]) == h.token_fp]
        if not bound:
            r = QtWidgets.QMessageBox.question(
                parent, "Рутокен", f"К серверу «{h.name}» привязан Рутокен № {h.token_serial or '?'}, а он не вставлен.\n\n"
                "Попробовать ключи на других вставленных Рутокенах?")
            if r != QtWidgets.QMessageBox.Yes:
                return None
        found = bound + [c for c in found if c not in bound]
    return found


def token_pkey(parent, t: rt.Token):
    """Ключ PVR-SSH конкретного токена, с входом по PIN. -> TokenRSAKey или None."""
    if not token_login(parent, t):
        return None
    try:
        k = t.find_key(TOKEN_LABEL)
    except rt.TokenError as e:
        QtWidgets.QMessageBox.warning(parent, "Рутокен", f"{t.title}: {e}")
        return None
    if not k or k["priv"] is None:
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
            if not getattr(self, "_cands", None):
                self._cands = token_candidates(self, self.store, h) or []
                if not self._cands:
                    return self._show("Вход по Рутокену: ключ не найден")
            t, _k = self._cands.pop(0)
            pkey = token_pkey(self, t)
            if pkey is None:
                self._cands = []
                return self._show("Вход по Рутокену отменён")
            self._cur_token = t
        self._show(f"Подключение к {h.address()}…" + (f"<br><span style='font-size:12px'>{self._cur_token.title}</span>"
                                                       if h.auth == AUTH_TOKEN else ""))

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
        if isinstance(e, conn.AuthRejected) and self.host.auth == AUTH_TOKEN and getattr(self, "_cands", None):
            return self.start()                     # этот Рутокен не подошёл — пробуем следующий
        self._cands = []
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
        self._cands = []
        if self.host.auth == AUTH_TOKEN and getattr(self, "_cur_token", None):
            k = self._cur_token.find_key(TOKEN_LABEL)
            fp = rt.fingerprint(k) if k else ""
            if fp and (self.host.token_fp != fp or self.host.token_serial != self._cur_token.serial):
                self.host.token_fp, self.host.token_serial = fp, self._cur_token.serial   # запоминаем, каким токеном вошли
                self.store.upsert(self.host)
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
        self.b_help = QtWidgets.QPushButton("?", objectName="ghost")
        self.b_help.setToolTip("Руководство пользователя (F1)")
        self.b_help.setFixedWidth(40)
        self.b_help.clicked.connect(self.manual)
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
        for b in (self.b_new, self.b_rec, self.b_key, self.b_win, self.b_set, self.b_help):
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
        sr = QtWidgets.QHBoxLayout()
        sr.addWidget(self.search, 1)
        self.b_scan = QtWidgets.QPushButton("⌕ Сеть", objectName="ghost")
        self.b_scan.setToolTip("Сканировать подсеть: найти серверы с открытым SSH и добавить их в список")
        self.b_scan.clicked.connect(self.scan_network)
        sr.addWidget(self.b_scan)
        sl.addLayout(sr)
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
        self.tabs.setTabsClosable(False)          # свой крестик (стандартный в теме обрезается)
        self.tabs.setMovable(True)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.tabs.tabBar().setStyleSheet("QTabBar::tab { padding:8px 4px 8px 16px; min-width:90px; }")
        self.tabs.tabBar().installEventFilter(self)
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
        QtGui.QShortcut(QtGui.QKeySequence("F1"), self, activated=self.manual)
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
        a_scan = m.addAction("Сканировать сеть…")
        act = m.exec(self.tree.viewport().mapToGlobal(pos))
        if not act:
            return
        if act == a_new:
            return self.new_host()
        if act == a_scan:
            return self.scan_network()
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

    def eventFilter(self, obj, ev):
        # закрыть вкладку щелчком колёсика
        if obj is self.tabs.tabBar() and ev.type() == QtCore.QEvent.MouseButtonRelease \
                and ev.button() == QtCore.Qt.MiddleButton:
            i = obj.tabAt(ev.position().toPoint())
            if i >= 0:
                self.close_tab(i)
                return True
        return super().eventFilter(obj, ev)

    def scan_network(self):
        d = ScanDialog(self.store, self)
        d.exec()
        if d.added:
            self.fill_tree()
            self.check_all()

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
        x = QtWidgets.QToolButton()
        x.setIcon(QtGui.QIcon(os.path.join(assets(), "tab_close.svg")))
        x.setIconSize(QtCore.QSize(14, 14))
        x.setFixedSize(20, 20)
        x.setToolTip("Закрыть вкладку (Ctrl+Shift+W, или щелчок колёсиком по вкладке)")
        x.setCursor(QtCore.Qt.PointingHandCursor)
        x.setStyleSheet(f"QToolButton{{border:none;border-radius:5px;margin:0;padding:0;background:transparent}}"
                        f"QToolButton:hover{{background:{theme.BAD}}}")
        x.clicked.connect(lambda _=False, s=s: self.close_tab(self.tabs.indexOf(s)))
        # Qt ставит кнопку по краю вкладки без учёта её отступа (margin-right) — сдвигаем крестик внутрь рамки
        box = QtWidgets.QWidget()
        box.setFixedSize(20 + 10, 20)
        bl_ = QtWidgets.QHBoxLayout(box)
        bl_.setContentsMargins(0, 0, 10, 0)
        bl_.addWidget(x)
        self.tabs.tabBar().setTabButton(i, QtWidgets.QTabBar.RightSide, box)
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

    def manual(self):
        d = QtWidgets.QDialog(self)
        d.setWindowTitle(f"Руководство — PVR SSH {__version__}")
        d.resize(1000, 700)
        v = QtWidgets.QVBoxLayout(d)
        sp = QtWidgets.QSplitter()
        lst = QtWidgets.QListWidget()
        lst.setStyleSheet(f"QListWidget{{background:{theme.PANEL};border:1px solid {theme.LINE};border-radius:8px;padding:6px}}"
                          f"QListWidget::item{{padding:7px 8px;border-radius:6px}}"
                          f"QListWidget::item:selected{{background:{theme.ACCENT};color:#06243E}}")
        lst.setWordWrap(True)
        lst.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        tb = QtWidgets.QTextBrowser()
        tb.setOpenExternalLinks(True)
        secs = manual_sections()
        for title, _ in secs:
            lst.addItem(title)
        lst.currentRowChanged.connect(lambda i: tb.setMarkdown(f"## {secs[i][0]}\n\n{secs[i][1]}") if 0 <= i < len(secs) else None)
        sp.addWidget(lst)
        sp.addWidget(tb)
        sp.setSizes([300, 700])
        v.addWidget(sp, 1)
        bb = QtWidgets.QHBoxLayout()
        bb.addWidget(QtWidgets.QLabel(f"Руководство для версии {__version__} · F1 — открыть в любой момент", objectName="muted"))
        bb.addStretch(1)
        ok = QtWidgets.QPushButton("Закрыть", objectName="primary")
        ok.clicked.connect(d.accept)
        bb.addWidget(ok)
        v.addLayout(bb)
        lst.setCurrentRow(0)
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
            f"<a style='color:{theme.ACCENT}' href='{CONTACTS[2]}'>GitHub</a> &nbsp; · &nbsp; лицензия MIT<br><br>"
            f"<span style='color:{theme.OK}'>♥</span> Программа бесплатная. Если она вам помогла и вы хотите поблагодарить автора — "
            f"напишите на <a style='color:{theme.ACCENT}' href='mailto:{CONTACTS[1]}?subject=PVR%20SSH'>{CONTACTS[1]}</a>.")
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
        found = get_lib(self.store).keys_everywhere(TOKEN_LABEL)
        if not found:
            QtWidgets.QMessageBox.warning(self, "Ключ на сервер", "Рутокен не вставлен или на нём нет SSH-ключа «PVR-SSH».\n"
                                          "Вставьте токен; если ключа нет — «Рутокен» → «Создать SSH-ключ на токене».")
            return
        pick = choose_token(self, [t for t, _ in found], "Ключ на сервер",
                            "Ключ какого Рутокена добавить на сервер?", allow_all=True)
        if pick is None:
            return
        chosen = found if pick == "all" else [c for c in found if c[0] is pick]
        ros = ki.is_routeros(cli)
        try:
            user = h.user if ros else self._bg(lambda: ki.linux_user(cli), "Определяю пользователя…")
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Ключ на сервер", str(e))
            return
        what = "\n".join(f"• {t.title}: {rt.fingerprint(k)}" for t, k in chosen)
        if QtWidgets.QMessageBox.question(
                self, "Ключ на сервер",
                f"Добавить SSH-ключ Рутокена пользователю «{user}» на {'роутере' if ros else 'сервере'} {h.name} ({h.host})?\n\n"
                f"{what}\n\nСтарые ключи и пароль пока остаются.") != QtWidgets.QMessageBox.Yes:
            return
        states = []
        for t, k in chosen:
            line = rt.openssh_line(k, ki.TAG)
            try:
                states.append(self._bg(lambda: ki.ros_add(cli, user, line) if ros else ki.linux_add(cli, line),
                                       f"Добавляю ключ {t.title}…"))
            except Exception as e:  # noqa: BLE001
                QtWidgets.QMessageBox.critical(self, "Ключ на сервер", f"{t.title}: не получилось: {e}")
                return
        msg = "Ключ добавлен." if "added" in states else "Этот ключ на сервере уже был."
        if len(chosen) > 1:
            msg = f"Ключи {len(chosen)} Рутокенов на сервере."
        # проверка входа по каждому выбранному токену отдельным подключением
        from dataclasses import replace
        th = replace(h, auth=AUTH_TOKEN, user=user)
        ok_tok = []
        for t, k in chosen:
            pkey = token_pkey(self, t)
            if pkey is None:
                QtWidgets.QMessageBox.information(self, "Ключ на сервер", msg + f"\n\nВход по {t.title} не проверен (не введён PIN). "
                                                  "Отключать пароль без проверки не предлагаю.")
                return
            try:
                c2 = self._bg(lambda: conn.connect(th, pkey=pkey), f"Проверяю вход по {t.title}…")
                c2.close()
                ok_tok.append((t, k))
            except Exception as e:  # noqa: BLE001
                QtWidgets.QMessageBox.warning(self, "Ключ на сервер", msg + f"\n\nНО проверочный вход по {t.title} НЕ удался:\n{e}\n\n"
                                              "Пароль не трогаю.")
                return
        pkey = token_pkey(self, ok_tok[0][0])
        if h.user == user:
            h.token_fp, h.token_serial = rt.fingerprint(ok_tok[0][1]), ok_tok[0][0].serial
            self.store.upsert(h)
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
        L = get_lib(self.store)
        if not L.lock.acquire(blocking=False):
            return
        try:
            devs = L.devices()
        finally:
            L.lock.release()
        if not devs:
            state = ("none", "нет драйвера" if L.load_error else "не вставлен")
            color = theme.MUT if L.load_error else theme.WARN
        else:
            n_in = sum(1 for t in devs if t.logged_in)
            if len(devs) == 1:
                t = devs[0]
                state = ("one", ("вход выполнен" if t.logged_in else "вставлен") + f" · {t.serial[-6:]}")
            else:
                state = ("many", f"{len(devs)} шт" + (f" · вход {n_in}" if n_in else ""))
            color = theme.OK if n_in else theme.WARN
        if state != self._tok_state:
            self._tok_state = state
            self.tok.setText(f"●  Рутокен — {state[1]}  ▾")
            self._tok_css(color)
            self.tok.setToolTip(L.load_error or "\n".join(f"{t.title}{' — вход выполнен' if t.logged_in else ''}" for t in devs))

    def _fill_token_menu(self):
        m = self.tok_menu
        m.clear()
        L = get_lib(self.store)
        devs = L.devices()
        if not devs:
            a = m.addAction(L.load_error or "Рутокен не вставлен")
            a.setEnabled(False)
            m.addSeparator()
            m.addAction("Путь к драйверу PKCS#11…", self.settings)
            return
        for t in devs:
            try:
                k = t.find_key(TOKEN_LABEL)
            except rt.TokenError:
                k = None
            sub = m.addMenu(f"{t.title}" + ("  ✔ вход" if t.logged_in else "") + ("  · ключ есть" if k else "  · ключа нет"))
            if t.logged_in:
                sub.addAction("Выйти (забыть PIN)", lambda t=t: (t.logout(), self._poll_token()))
            else:
                sub.addAction("Войти (ввести PIN)", lambda t=t: (token_login(self, t), self._poll_token()))
            sub.addSeparator()
            if k:
                sub.addAction("Скопировать открытый ключ", lambda t=t: self._token_pub(t, copy=True))
                sub.addAction("Сохранить открытый ключ в файл…", lambda t=t: self._token_pub(t, copy=False))
            else:
                sub.addAction("Создать SSH-ключ на этом токене…", lambda t=t: self._token_generate(t))
            sub.addSeparator()
            sub.addAction("Сменить PIN пользователя…", lambda t=t: self._token_change_pin(t))
        m.addSeparator()
        m.addAction("Создать SSH-ключ на токене…", lambda: self._token_generate(None))

    def _token_generate(self, t):
        L = get_lib(self.store)
        if t is None:
            devs = L.devices()
            if not devs:
                QtWidgets.QMessageBox.warning(self, "Рутокен", L.load_error or "Рутокен не вставлен")
                return
            t = choose_token(self, devs, "Создать SSH-ключ", "На каком Рутокене создать SSH-ключ?")
            if t is None:
                return
        try:
            k = t.find_key(TOKEN_LABEL)
        except rt.TokenError as e:
            QtWidgets.QMessageBox.warning(self, "Рутокен", f"{t.title}: {e}")
            return
        if k:
            QtWidgets.QMessageBox.information(self, "Рутокен", f"На {t.title} SSH-ключ «{TOKEN_LABEL}» уже есть:\n"
                                              f"{rt.fingerprint(k)}\n\nВторой создавать не нужно.")
            return
        r = QtWidgets.QMessageBox.question(
            self, "Создать SSH-ключ на токене",
            f"На {t.title} будет создан ключ RSA-2048 с именем «{TOKEN_LABEL}».\n\n"
            "• Закрытая часть создаётся внутри токена и никогда его не покидает — скопировать её нельзя.\n"
            "• Уже записанные на токене подписи и сертификаты (ЭЦП) не затрагиваются, форматирование НЕ выполняется.\n"
            "• Нужен PIN пользователя этого токена.\n\nСоздать?")
        if r != QtWidgets.QMessageBox.Yes or not token_login(self, t):
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            k = t.generate_rsa(TOKEN_LABEL)
        except (rt.TokenError, ValueError) as e:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.critical(self, "Рутокен", f"Не удалось создать ключ: {e}")
            return
        QtWidgets.QApplication.restoreOverrideCursor()
        QtWidgets.QApplication.clipboard().setText(rt.openssh_line(k, f"rutoken-pvr-ssh-{t.serial}"))
        QtWidgets.QMessageBox.information(self, "Рутокен", f"Ключ создан на {t.title}: {rt.fingerprint(k)}\n\n"
                                          "Открытый ключ скопирован в буфер обмена — его добавляют на серверы "
                                          "(или кнопкой «Ключ Рутокена на сервер»).")
        self._poll_token()

    def _token_pub(self, t, copy: bool):
        try:
            k = t.find_key(TOKEN_LABEL)
        except rt.TokenError as e:
            QtWidgets.QMessageBox.warning(self, "Рутокен", f"{t.title}: {e}")
            return
        if not k:
            QtWidgets.QMessageBox.information(self, "Рутокен", f"На {t.title} нет ключа «{TOKEN_LABEL}». Сначала создайте его.")
            return
        line = rt.openssh_line(k, ki.TAG)
        if copy:
            QtWidgets.QApplication.clipboard().setText(line)
            self.sb.setText(f"Открытый ключ {t.title} скопирован · {rt.fingerprint(k)}")
            return
        start = os.path.join(KEYS if os.path.isdir(KEYS) else os.path.expanduser("~"), f"rutoken_{t.serial}.pub")
        p, _ = QtWidgets.QFileDialog.getSaveFileName(self, f"Открытый ключ {t.title}", start, "*.pub")
        if p:
            with open(p, "w", encoding="ascii", newline="\n") as f:
                f.write(line + "\n")
            self.sb.setText(f"Сохранено: {p}")

    def _token_change_pin(self, t):
        old, ok = QtWidgets.QInputDialog.getText(self, "Сменить PIN", f"{t.title}\nТекущий PIN пользователя:", QtWidgets.QLineEdit.Password)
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
        if LIB is not None:
            LIB.logout_all()
        for i in range(self.tabs.count()):
            self.tabs.widget(i).shutdown()
        super().closeEvent(e)
