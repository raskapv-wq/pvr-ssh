"""Терминал: эмуляция xterm (pyte) + отрисовка в Qt + ввод с клавиатуры."""
from __future__ import annotations

import threading

import pyte
from pyte import modes as pmodes

DECCKM = getattr(pmodes, "DECCKM", 1 << 5)   # в pyte нет константы: частный режим 1 хранится как 1 << 5
from PySide6 import QtCore, QtGui, QtWidgets

from . import highlight as hl
from . import theme

# 16 базовых цветов (тёмная палитра в духе PVR)
BASE16 = {
    "black": "#1B2430", "red": "#FF6B6B", "green": "#3DD68C", "brown": "#FFB547", "yellow": "#FFB547",
    "blue": "#3DA5F4", "magenta": "#C792EA", "cyan": "#4FD1D9", "white": "#D6DEE8",
    "brightblack": "#5C6B7E", "brightred": "#FF8A8A", "brightgreen": "#6BE6A8", "brightbrown": "#FFD27A",
    "brightyellow": "#FFD27A", "brightblue": "#6CBDFF", "brightmagenta": "#DDB3FF", "brightcyan": "#86E8EE",
    "brightwhite": "#FFFFFF",
}


def _color(name: str, default: str) -> QtGui.QColor:
    if not name or name == "default":
        return QtGui.QColor(default)
    if name in BASE16:
        return QtGui.QColor(BASE16[name])
    if len(name) == 6:
        try:
            return QtGui.QColor("#" + name)
        except Exception:  # noqa: BLE001
            pass
    return QtGui.QColor(default)


class _Reader(QtCore.QObject):
    data = QtCore.Signal(bytes)
    closed = QtCore.Signal(str)


class TerminalWidget(QtWidgets.QWidget):
    """Терминал, привязанный к paramiko-каналу."""

    titleChanged = QtCore.Signal(str)
    disconnected = QtCore.Signal(str)

    def __init__(self, channel, font_size: int = 11, parent=None):
        super().__init__(parent)
        self.chan = channel
        self.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.setAttribute(QtCore.Qt.WA_InputMethodEnabled, True)
        self.setAttribute(QtCore.Qt.WA_OpaquePaintEvent)
        self.setCursor(QtCore.Qt.IBeamCursor)
        f = QtGui.QFont()
        f.setFamilies(["Consolas", "Cascadia Mono", "DejaVu Sans Mono", "Courier New"])
        f.setStyleHint(QtGui.QFont.Monospace)
        f.setPointSize(font_size)
        self.font_ = f
        self._metrics()
        self.cols, self.rows = 120, 32
        self.screen = pyte.HistoryScreen(self.cols, self.rows, history=5000, ratio=0.5)
        self.stream = pyte.ByteStream(self.screen)
        self.highlight = True                 # подсветка вывода и строки-приглашения
        self.scroll = 0                       # строк истории вверх от «живого» экрана
        self.sel_a = self.sel_b = None        # (row, col) в координатах вида
        self._alive = True
        self._dirty = False
        self._blink = True
        self.reader = _Reader()
        self.reader.data.connect(self._on_data)
        self.reader.closed.connect(self._on_closed)
        self._timer = QtCore.QTimer(self, interval=16, timeout=self._flush)
        self._timer.start()
        self._cur = QtCore.QTimer(self, interval=550, timeout=self._toggle_cursor)
        self._cur.start()
        self._buf = bytearray()
        self._lock = threading.Lock()
        threading.Thread(target=self._read_loop, daemon=True).start()
        self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    # ---------- геометрия ----------
    def _metrics(self):
        fm = QtGui.QFontMetricsF(self.font_)
        self.cw = fm.horizontalAdvance("M")
        self.ch = fm.height()
        self.asc = fm.ascent()

    def set_font_size(self, size: int):
        self.font_.setPointSize(size)
        self._metrics()
        self._resize_pty()
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._resize_pty()

    def _resize_pty(self):
        cols = max(20, int((self.width() - 8) // self.cw))
        rows = max(5, int((self.height() - 8) // self.ch))
        if (cols, rows) != (self.cols, self.rows):
            self.cols, self.rows = cols, rows
            self.screen.resize(rows, cols)
            try:
                self.chan.resize_pty(width=cols, height=rows)
            except Exception:  # noqa: BLE001
                pass
            self.update()

    # ---------- данные ----------
    def _read_loop(self):
        reason = "соединение закрыто"
        try:
            while True:
                data = self.chan.recv(65536)
                if not data:
                    break
                self.reader.data.emit(data)
        except Exception as e:  # noqa: BLE001
            reason = f"обрыв связи: {e}"
        self.reader.closed.emit(reason)

    def _on_data(self, data: bytes):
        with self._lock:
            self._buf += data

    def _flush(self):
        with self._lock:
            if not self._buf:
                return
            data, self._buf = bytes(self._buf), bytearray()
        try:
            self.stream.feed(data)
        except Exception:  # noqa: BLE001
            pass
        if self.screen.title:
            self.titleChanged.emit(self.screen.title)
        self.scroll = 0
        self.update()

    def _on_closed(self, reason: str):
        self._alive = False
        self.stream.feed(f"\r\n\x1b[33m[{reason}]\x1b[0m\r\n".encode())
        self.update()
        self.disconnected.emit(reason)

    def send(self, data: bytes | str):
        if isinstance(data, str):
            data = data.encode("utf-8")
        if self._alive:
            try:
                self.chan.send(data)
            except Exception:  # noqa: BLE001
                pass

    def close(self):
        self._alive = False
        try:
            self.chan.close()
        except Exception:  # noqa: BLE001
            pass

    # ---------- вид (история + экран) ----------
    def _view_lines(self):
        hist = list(self.screen.history.top)
        buf = [self.screen.buffer[y] for y in range(self.rows)]
        if self.scroll <= 0:
            return buf, False
        n = min(self.scroll, len(hist))
        return (hist[len(hist) - n:] + buf)[: self.rows], True

    def _row_text(self, line, c0=0, c1=None) -> str:
        c1 = self.cols if c1 is None else c1
        return "".join(line[x].data for x in range(c0, c1)).rstrip()

    def _toggle_cursor(self):
        self._blink = not self._blink
        self.update(self._cursor_rect().toRect())

    def _cursor_rect(self) -> QtCore.QRectF:
        cx, cy = self.screen.cursor.x, self.screen.cursor.y
        return QtCore.QRectF(4 + cx * self.cw, 4 + cy * self.ch, self.cw, self.ch)

    def _in_sel(self, r, c) -> bool:
        if not self.sel_a or not self.sel_b:
            return False
        a, b = sorted([self.sel_a, self.sel_b])
        return a <= (r, c) <= b

    def paintEvent(self, _e):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor(theme.TERM_BG))
        p.setFont(self.font_)
        lines, scrolled = self._view_lines()
        fg_def, bg_def = theme.TERM_FG, theme.TERM_BG
        sel_bg = QtGui.QColor("#264F78")
        bg_def_name = QtGui.QColor(bg_def).name()
        for y, line in enumerate(lines):
            top = 4 + y * self.ch
            cells = [line[x] for x in range(self.cols)]
            is_prompt, over = False, None
            if self.highlight:
                is_prompt, over = hl.colorize("".join(c.data or " " for c in cells))
            # эффективные атрибуты ячеек
            eff = []
            for x, ch in enumerate(cells):
                fg = _color(ch.fg, fg_def)
                bg = _color(ch.bg, bg_def)
                bold = bool(ch.bold)
                if ch.reverse:
                    fg, bg = bg, fg
                if ch.bold and ch.fg in BASE16 and not ch.fg.startswith("bright"):
                    fg = _color("bright" + ch.fg, fg_def)
                o = over[x] if over and x < len(over) else None
                if o and not ch.reverse and (is_prompt or (ch.fg == "default" and ch.bg == "default")):
                    fg, bold = QtGui.QColor(o[0]), o[1] or bold
                eff.append((fg.name(), bg.name(), bold, bool(ch.underscore), self._in_sel(y, x)))
            x = 0
            while x < self.cols:
                key = eff[x]
                x2 = x + 1
                while x2 < self.cols and eff[x2] == key:
                    x2 += 1
                fgn, bgn, bold, und, sel = key
                rect = QtCore.QRectF(4 + x * self.cw, top, (x2 - x) * self.cw, self.ch)
                if sel:
                    p.fillRect(rect, sel_bg)
                elif bgn != bg_def_name:
                    p.fillRect(rect, QtGui.QColor(bgn))
                run = [c.data for c in cells[x:x2]]
                if "".join(run).strip():
                    fnt = p.font()
                    fnt.setBold(bold)
                    fnt.setUnderline(und)
                    p.setFont(fnt)
                    p.setPen(QtGui.QColor(fgn))
                    # рисуем посимвольно по сетке, чтобы кириллица/псевдографика не «плыли»
                    for i, s in enumerate(run):
                        if s and s != " ":
                            p.drawText(QtCore.QPointF(4 + (x + i) * self.cw, top + self.asc), s)
                x = x2
        # курсор
        if not scrolled and self._alive and not self.screen.cursor.hidden:
            r = self._cursor_rect()
            if self.hasFocus():
                if self._blink:
                    p.fillRect(r, QtGui.QColor(theme.ACCENT))
                    c = self.screen.buffer[self.screen.cursor.y][self.screen.cursor.x].data
                    if c.strip():
                        p.setPen(QtGui.QColor(theme.TERM_BG))
                        p.drawText(QtCore.QPointF(r.x(), r.y() + self.asc), c)
            else:
                p.setPen(QtGui.QColor(theme.ACCENT))
                p.drawRect(r.adjusted(0, 0, -1, -1))
        if scrolled:
            p.setPen(QtGui.QColor(theme.MUT))
            p.drawText(self.rect().adjusted(0, 4, -12, 0), QtCore.Qt.AlignRight | QtCore.Qt.AlignTop,
                       f"история ↑{self.scroll}  (колёсико вниз — вернуться)")
        p.end()

    # ---------- мышь ----------
    def _cell(self, pos) -> tuple[int, int]:
        c = int(max(0, min(self.cols - 1, (pos.x() - 4) // self.cw)))
        r = int(max(0, min(self.rows - 1, (pos.y() - 4) // self.ch)))
        return r, c

    def mousePressEvent(self, e):
        self.setFocus()
        if e.button() == QtCore.Qt.LeftButton:
            self.sel_a = self.sel_b = self._cell(e.position())
            self.update()
        elif e.button() == QtCore.Qt.MiddleButton:
            self.paste()

    def mouseMoveEvent(self, e):
        if e.buttons() & QtCore.Qt.LeftButton and self.sel_a:
            self.sel_b = self._cell(e.position())
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == QtCore.Qt.LeftButton and self.sel_a == self.sel_b:
            self.sel_a = self.sel_b = None
            self.update()

    def mouseDoubleClickEvent(self, e):
        r, c = self._cell(e.position())
        lines, _ = self._view_lines()
        line = lines[r]
        a = c
        while a > 0 and line[a - 1].data.strip() and line[a - 1].data not in " \t":
            a -= 1
        b = c
        while b < self.cols - 1 and line[b + 1].data.strip():
            b += 1
        self.sel_a, self.sel_b = (r, a), (r, b)
        self.update()

    def wheelEvent(self, e):
        d = e.angleDelta().y()
        if d == 0:
            return
        hist = len(self.screen.history.top)
        step = 3 if abs(d) < 240 else 6
        self.scroll = max(0, min(hist, self.scroll + (step if d > 0 else -step)))
        self.update()

    def selected_text(self) -> str:
        if not self.sel_a or not self.sel_b:
            return ""
        (r0, c0), (r1, c1) = sorted([self.sel_a, self.sel_b])
        lines, _ = self._view_lines()
        out = []
        for r in range(r0, r1 + 1):
            a = c0 if r == r0 else 0
            b = c1 + 1 if r == r1 else self.cols
            out.append(self._row_text(lines[r], a, b))
        return "\n".join(out)

    def copy(self):
        t = self.selected_text()
        if t:
            QtWidgets.QApplication.clipboard().setText(t)

    def paste(self):
        t = QtWidgets.QApplication.clipboard().text()
        if t:
            t = t.replace("\r\n", "\r").replace("\n", "\r")
            self.send(t)

    def _menu(self, pos):
        m = QtWidgets.QMenu(self)
        a1 = m.addAction("Копировать\tCtrl+Shift+C")
        a1.setEnabled(bool(self.selected_text()))
        a2 = m.addAction("Вставить\tCtrl+Shift+V")
        m.addSeparator()
        a3 = m.addAction("Очистить экран")
        act = m.exec(self.mapToGlobal(pos))
        if act == a1:
            self.copy()
        elif act == a2:
            self.paste()
        elif act == a3:
            self.send("clear\r")

    # ---------- клавиатура ----------
    def inputMethodEvent(self, e):
        # ввод через систему ввода Windows (IME, некоторые раскладки) — отправляем готовый текст
        if e.commitString():
            self.sel_a = self.sel_b = None
            self.scroll = 0
            self.send(e.commitString())
        e.accept()

    def inputMethodQuery(self, q):
        if q == QtCore.Qt.ImEnabled:
            return True
        if q == QtCore.Qt.ImCursorRectangle:
            return self._cursor_rect().toRect()
        return super().inputMethodQuery(q)

    def focusNextPrevChild(self, nxt):   # Tab должен уходить в терминал, а не переключать фокус
        return False

    def keyPressEvent(self, e: QtGui.QKeyEvent):
        key, mod, text = e.key(), e.modifiers(), e.text()
        ctrl = bool(mod & QtCore.Qt.ControlModifier)
        shift = bool(mod & QtCore.Qt.ShiftModifier)
        alt = bool(mod & QtCore.Qt.AltModifier)
        if ctrl and shift and key == QtCore.Qt.Key_C:
            return self.copy()
        if (ctrl and shift and key == QtCore.Qt.Key_V) or (shift and key == QtCore.Qt.Key_Insert):
            return self.paste()
        if ctrl and key in (QtCore.Qt.Key_Plus, QtCore.Qt.Key_Equal):
            return self.set_font_size(self.font_.pointSize() + 1)
        if ctrl and key == QtCore.Qt.Key_Minus:
            return self.set_font_size(max(7, self.font_.pointSize() - 1))
        app = DECCKM in self.screen.mode          # режим «стрелки приложения» (mc, vim)
        arrows = {QtCore.Qt.Key_Up: "A", QtCore.Qt.Key_Down: "B", QtCore.Qt.Key_Right: "C", QtCore.Qt.Key_Left: "D"}
        seq = None
        if key in arrows:
            if ctrl or alt or shift:
                m = 1 + (1 if shift else 0) + (2 if alt else 0) + (4 if ctrl else 0)
                seq = f"\x1b[1;{m}{arrows[key]}"
            else:
                seq = ("\x1bO" if app else "\x1b[") + arrows[key]
        else:
            special = {
                QtCore.Qt.Key_Return: "\r", QtCore.Qt.Key_Enter: "\r", QtCore.Qt.Key_Backspace: "\x7f",
                QtCore.Qt.Key_Tab: "\t", QtCore.Qt.Key_Backtab: "\x1b[Z", QtCore.Qt.Key_Escape: "\x1b",
                QtCore.Qt.Key_Home: "\x1b[H", QtCore.Qt.Key_End: "\x1b[F", QtCore.Qt.Key_Insert: "\x1b[2~",
                QtCore.Qt.Key_Delete: "\x1b[3~", QtCore.Qt.Key_PageUp: "\x1b[5~", QtCore.Qt.Key_PageDown: "\x1b[6~",
                QtCore.Qt.Key_F1: "\x1bOP", QtCore.Qt.Key_F2: "\x1bOQ", QtCore.Qt.Key_F3: "\x1bOR",
                QtCore.Qt.Key_F4: "\x1bOS", QtCore.Qt.Key_F5: "\x1b[15~", QtCore.Qt.Key_F6: "\x1b[17~",
                QtCore.Qt.Key_F7: "\x1b[18~", QtCore.Qt.Key_F8: "\x1b[19~", QtCore.Qt.Key_F9: "\x1b[20~",
                QtCore.Qt.Key_F10: "\x1b[21~", QtCore.Qt.Key_F11: "\x1b[23~", QtCore.Qt.Key_F12: "\x1b[24~",
            }
            if shift and key == QtCore.Qt.Key_PageUp:
                self.scroll = min(len(self.screen.history.top), self.scroll + self.rows // 2)
                return self.update()
            if shift and key == QtCore.Qt.Key_PageDown:
                self.scroll = max(0, self.scroll - self.rows // 2)
                return self.update()
            if key in special:
                seq = special[key]
            elif ctrl and QtCore.Qt.Key_A <= key <= QtCore.Qt.Key_Z:
                seq = chr(key - QtCore.Qt.Key_A + 1)
            elif ctrl and key == QtCore.Qt.Key_Space:
                seq = "\x00"
            elif ctrl and key == QtCore.Qt.Key_BracketLeft:
                seq = "\x1b"
            elif ctrl and key == QtCore.Qt.Key_Backslash:
                seq = "\x1c"
            elif text:
                seq = ("\x1b" + text) if alt else text
        if seq:
            self.sel_a = self.sel_b = None
            self.scroll = 0
            self._blink = True
            self.send(seq)
        else:
            super().keyPressEvent(e)
