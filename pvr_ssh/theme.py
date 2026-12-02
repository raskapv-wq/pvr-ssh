"""Тёмная тема PVR (общая с PVR Видеонаблюдение)."""
BG = "#0B1119"
PANEL = "#111A26"
PANEL2 = "#0E1620"
LINE = "#1E2B3A"
TEXT = "#E7EEF6"
MUT = "#7E8CA0"
ACCENT = "#3DA5F4"
ACCENT2 = "#5CB7FF"
OK = "#3DD68C"
WARN = "#FFB547"
BAD = "#FF5C5C"
TERM_BG = "#070B10"
TERM_FG = "#D6DEE8"

QSS = f"""
* {{ font-family:'Segoe UI','DejaVu Sans',sans-serif; color:{TEXT}; font-size:13px; }}
QWidget#root, QDialog {{ background:{BG}; }}
QFrame#header {{ background:{PANEL2}; border-bottom:1px solid {LINE}; }}
QFrame#side {{ background:{PANEL2}; border-right:1px solid {LINE}; }}
QFrame#panel {{ background:{PANEL}; border:1px solid {LINE}; border-radius:10px; }}
QLabel#muted {{ color:{MUT}; }}
QLabel#h {{ color:{MUT}; font-size:11px; font-weight:700; letter-spacing:1px; }}
QTextBrowser {{ background:{PANEL}; border:1px solid {LINE}; border-radius:8px; padding:10px; color:{TEXT}; }}
QProgressBar {{ background:{PANEL}; border:1px solid {LINE}; border-radius:6px; height:14px; text-align:center; }}
QProgressBar::chunk {{ background:{ACCENT}; border-radius:6px; }}
QLineEdit, QSpinBox {{ background:{PANEL}; border:1px solid {LINE}; border-radius:8px; padding:7px 10px;
   selection-background-color:{ACCENT}; }}
QLineEdit:focus, QSpinBox:focus {{ border:1px solid {ACCENT}; }}
QPushButton#primary {{ background:{ACCENT}; color:#06243E; border:none; border-radius:8px; padding:8px 14px; font-weight:700; }}
QPushButton#primary:hover {{ background:{ACCENT2}; }}
QPushButton#ghost {{ background:transparent; color:{TEXT}; border:1px solid {LINE}; border-radius:8px; padding:7px 12px; }}
QPushButton#ghost:hover {{ border-color:{ACCENT}; }}
QPushButton:disabled {{ color:{MUT}; }}
QTreeWidget {{ background:transparent; border:none; outline:0; }}
QTreeWidget::item {{ padding:5px 2px; }}
QTreeWidget::item:selected {{ background:{PANEL}; border-radius:6px; }}
QTabWidget::pane {{ border:none; }}
QTabBar::tab {{ background:{PANEL2}; color:{MUT}; padding:8px 16px; border:1px solid {LINE}; border-bottom:none;
   border-top-left-radius:8px; border-top-right-radius:8px; margin-right:3px; }}
QTabBar::tab:selected {{ background:{TERM_BG}; color:{TEXT}; border-color:{ACCENT}; }}
QTableWidget {{ background:{PANEL2}; border:1px solid {LINE}; border-radius:8px; gridline-color:transparent; outline:0; }}
QHeaderView::section {{ background:{PANEL}; color:{MUT}; border:none; padding:6px; font-size:12px; }}
QTableWidget::item {{ padding:3px 6px; }}
QTableWidget::item:selected {{ background:#16324A; }}
QComboBox {{ background:{PANEL}; border:1px solid {LINE}; border-radius:8px; padding:7px 10px; }}
QComboBox QAbstractItemView {{ background:{PANEL}; selection-background-color:#16324A; }}
QMenu {{ background:{PANEL}; border:1px solid {LINE}; }}
QMenu::item {{ padding:6px 18px; }}
QMenu::item:selected {{ background:#16324A; }}
QProgressBar {{ background:{PANEL2}; border:1px solid {LINE}; border-radius:6px; text-align:center; height:16px; }}
QProgressBar::chunk {{ background:{ACCENT}; border-radius:6px; }}
QSplitter::handle {{ background:{LINE}; }}
QScrollBar:vertical {{ background:transparent; width:10px; }}
QScrollBar::handle:vertical {{ background:{LINE}; border-radius:5px; min-height:30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height:0; }}
"""
