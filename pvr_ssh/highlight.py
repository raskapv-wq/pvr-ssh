"""Подсветка вывода терминала на стороне программы (сервер ничего не знает).
Красим только «бесцветный» текст: если сервер сам прислал цвет — его не трогаем.
Строка-приглашение (root@host:~#, [user@MikroTik] >) выделяется цветом — видно начало каждого блока."""
from __future__ import annotations

import re
from functools import lru_cache

# цвета (под тёмную тему PVR)
RED, GREEN, YELLOW, BLUE, CYAN, PURPLE, MUTED, WHITE = (
    "#FF6B6B", "#3DD68C", "#FFB547", "#6CBDFF", "#4FD1D9", "#C792EA", "#6E7F95", "#FFFFFF")

_LINUX = re.compile(r"^(\([^)]*\)\s)?([A-Za-z0-9._-]+)(@)([A-Za-z0-9._-]+)(:)(\S*?)\s?([#$])(?=\s|$)")
_ROS = re.compile(r"^(\[)([^\]]+?)(@)([^@\]]+)(\])(\s*\S*?)(\s?>)(?=\s|$)")

RULES: list[tuple[re.Pattern, str, bool]] = [
    (re.compile(r"(?<![\w.:/-])(?:~|\.{1,2})?/[\w.+@%~-]+(?:/[\w.+@%~-]*)*"), BLUE, False),             # пути
    (re.compile(r"\bhttps?://\S+"), BLUE, False),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?\b|\b\d{1,2}:\d{2}:\d{2}\b|"
                r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2}\b|\b\d{2}\.\d{2}\.\d{4}\b"), PURPLE, False),
    (re.compile(r"\b(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\b"), PURPLE, False),                              # MAC
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?(?::\d{1,5})?\b"), CYAN, False),                   # IPv4
    (re.compile(r"(?i)\bactive \((?:running|exited)\)|\b(?:ok|success(?:ful(?:ly)?)?|succeeded|running|enabled|connected|"
                r"established|accepted|done|passed|up to date|готово|успешно)\b"), GREEN, False),
    (re.compile(r"(?i)\b(?:warn(?:ing)?s?|deprecated|degraded|retrying|inactive|disabled|"
                r"предупреждение|внимание)\b"), YELLOW, True),
    (re.compile(r"(?i)\b(?:errors?|failed|failure|fail|fatal|denied|refused|critical|crit|panic|"
                r"timed? ?out|unreachable|invalid|not found|no such file|segfault|killed|"
                r"ошибка|ошибки|не удалось|отказано|недоступ\w*)\b"), RED, True),
]


@lru_cache(maxsize=4096)
def prompt_spans(text: str) -> tuple | None:
    """Если строка — приглашение оболочки: ((start, end, color, bold), ...), иначе None."""
    m = _LINUX.match(text)
    if m:
        user = m.group(2)
        ucol = RED if user == "root" else GREEN
        cols = [(1, MUTED, False), (2, ucol, True), (3, MUTED, False), (4, YELLOW, True), (5, MUTED, False),
                (6, BLUE, True), (7, ucol, True)]
    else:
        m = _ROS.match(text)
        if not m:
            return None
        cols = [(1, MUTED, False), (2, GREEN, True), (3, MUTED, False), (4, YELLOW, True), (5, MUTED, False),
                (6, BLUE, True), (7, BLUE, True)]
    out = [(m.start(g), m.end(g), c, b) for g, c, b in cols if m.group(g)]
    out.append((m.end(), len(text), WHITE, True))          # сама команда — ярко-белым
    return tuple(out)


@lru_cache(maxsize=8192)
def spans(text: str) -> tuple:
    """Подсветка обычной строки: ((start, end, color, bold), ...) — более поздние правила перекрывают ранние."""
    out = []
    for rx, col, bold in RULES:
        for m in rx.finditer(text):
            out.append((m.start(), m.end(), col, bold))
    return tuple(out)


def colorize(text: str) -> tuple[bool, list]:
    """-> (это_приглашение, по символам: None или (color, bold))."""
    attrs: list = [None] * len(text)
    ps = prompt_spans(text)
    for a, b, c, bo in (ps if ps is not None else spans(text)):
        for i in range(a, min(b, len(attrs))):
            attrs[i] = (c, bo)
    return ps is not None, attrs
