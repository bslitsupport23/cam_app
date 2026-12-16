"""Theme system: Fusion style + refined light/dark palettes + global QSS.

v2.3 overhaul — higher-contrast, modern surface hierarchy, softer radii,
accent-coloured focus rings, consistent spacing, polished sidebar, status
chips, card look for QGroupBox.  Keeps the public API unchanged:

    from app.ui.theme import apply_theme
    apply_theme(app, mode="system")  # "system" | "light" | "dark"
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette, QGuiApplication, QFont
from PySide6.QtWidgets import QApplication


# Design tokens — kept side-by-side so palette and QSS agree exactly.
_TOKENS = {
    "dark": {
        "bg":          "#0f1217",   # app chrome / outside panels
        "surface":     "#161a21",   # panels, cards, tab bodies
        "surface2":    "#1c2029",   # inputs, hover rows
        "surface3":    "#242934",   # pressed / selected row (non-primary)
        "border":      "#2a303c",
        "border_hi":   "#3a4252",   # focus ring / strong divider
        "text":        "#e9ecf1",
        "text_dim":    "#9ba3b4",
        "text_mute":   "#6b7385",
        "accent":      "#3b82f6",   # primary brand (buttons, selection)
        "accent_hi":   "#60a5fa",
        "accent_dim":  "#1e40af",
        "good":        "#22c55e",
        "warn":        "#f59e0b",
        "bad":         "#ef4444",
        "shadow":      "rgba(0,0,0,0.45)",
    },
    "light": {
        "bg":          "#f3f5f8",
        "surface":     "#ffffff",
        "surface2":    "#f7f9fc",
        "surface3":    "#eef1f6",
        "border":      "#d8dde6",
        "border_hi":   "#b8c0cc",
        "text":        "#111827",
        "text_dim":    "#4b5563",
        "text_mute":   "#6b7280",
        "accent":      "#2563eb",
        "accent_hi":   "#1d4ed8",
        "accent_dim":  "#bfdbfe",
        "good":        "#16a34a",
        "warn":        "#d97706",
        "bad":         "#dc2626",
        "shadow":      "rgba(0,0,0,0.12)",
    },
}


def _qss(t: dict) -> str:
    """Build the full stylesheet from a token map."""
    return f"""
* {{
    font-family: "Segoe UI Variable", "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif;
    font-size: 10pt;
    color: {t["text"]};
}}
QMainWindow, QWidget#centralWidget {{
    background: {t["bg"]};
}}

/* ---------- buttons ---------- */
QPushButton {{
    padding: 7px 16px;
    min-height: 28px;
    border: 1px solid {t["border"]};
    border-radius: 7px;
    background: {t["surface2"]};
    color: {t["text"]};
}}
QPushButton:hover    {{ background: {t["surface3"]}; border-color: {t["border_hi"]}; }}
QPushButton:pressed  {{ background: {t["border"]}; }}
QPushButton:disabled {{ color: {t["text_mute"]}; background: {t["surface"]}; border-color: {t["border"]}; }}
QPushButton:default  {{ background: {t["accent"]}; color: white; border: none; font-weight: 600; }}
QPushButton:default:hover    {{ background: {t["accent_hi"]}; }}
QPushButton:default:pressed  {{ background: {t["accent_dim"]}; }}
QPushButton:focus {{ outline: none; border: 1px solid {t["accent_hi"]}; }}

/* ---------- inputs ---------- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit {{
    padding: 6px 9px;
    border: 1px solid {t["border"]};
    border-radius: 6px;
    background: {t["surface2"]};
    selection-background-color: {t["accent"]};
    selection-color: white;
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus, QPlainTextEdit:focus {{
    border: 1px solid {t["accent_hi"]};
    background: {t["surface3"]};
}}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{
    background: {t["surface2"]};
    border: 1px solid {t["border"]};
    selection-background-color: {t["accent"]};
    selection-color: white;
    outline: none;
    padding: 2px;
}}

/* ---------- group boxes (as cards) ---------- */
QGroupBox {{
    font-weight: 600;
    margin-top: 16px;
    padding: 16px 12px 10px 12px;
    border: 1px solid {t["border"]};
    border-radius: 10px;
    background: {t["surface"]};
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 2px 10px;
    color: {t["text_dim"]};
    background: {t["surface"]};
    font-size: 9pt;
    letter-spacing: 0.4px;
    text-transform: uppercase;
}}

/* ---------- tabs ---------- */
QTabWidget::pane {{
    border: 1px solid {t["border"]};
    border-radius: 10px;
    background: {t["surface"]};
    padding: 6px;
}}
QTabBar::tab {{
    padding: 9px 18px;
    margin-right: 4px;
    border: 1px solid {t["border"]};
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    background: {t["surface2"]};
    color: {t["text_dim"]};
}}
QTabBar::tab:selected {{ background: {t["surface"]}; color: {t["text"]}; font-weight: 600; }}
QTabBar::tab:hover:!selected {{ background: {t["surface3"]}; color: {t["text"]}; }}

/* ---------- lists / tables ---------- */
QListWidget, QTreeWidget, QTableWidget {{
    border: 1px solid {t["border"]};
    border-radius: 8px;
    background: {t["surface"]};
    alternate-background-color: {t["surface2"]};
    outline: none;
}}
QListWidget::item, QTreeWidget::item {{
    padding: 7px 10px;
    border-radius: 6px;
    margin: 1px 4px;
}}
QListWidget::item:selected, QTreeWidget::item:selected {{
    background: {t["accent"]};
    color: white;
}}
QListWidget::item:hover:!selected {{ background: {t["surface3"]}; }}
QHeaderView::section {{
    background: {t["surface2"]};
    border: none;
    border-bottom: 1px solid {t["border"]};
    padding: 6px 10px;
    color: {t["text_dim"]};
    font-weight: 600;
}}

/* ---------- text + status ---------- */
QTextEdit {{
    border: 1px solid {t["border"]};
    border-radius: 8px;
    background: {t["surface"]};
}}
QStatusBar {{
    border-top: 1px solid {t["border"]};
    background: {t["surface2"]};
}}
QStatusBar QLabel {{ padding: 0 8px; color: {t["text_dim"]}; }}

/* ---------- scrollbars (thin, modern) ---------- */
QScrollBar:vertical   {{ background: transparent; width: 11px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 2px; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
    background: {t["border"]};
    border-radius: 5px;
    min-height: 32px;
    min-width: 32px;
}}
QScrollBar::handle:hover {{ background: {t["border_hi"]}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ background: none; border: none; height: 0; width: 0; }}
QScrollArea {{ border: none; background: transparent; }}

/* ---------- progress bars ---------- */
QProgressBar {{
    background: {t["surface2"]};
    border: 1px solid {t["border"]};
    border-radius: 6px;
    text-align: center;
    color: {t["text_dim"]};
    min-height: 6px;
}}
QProgressBar::chunk {{
    background: {t["accent"]};
    border-radius: 5px;
}}

/* ---------- checkboxes + radios ---------- */
QCheckBox, QRadioButton {{ spacing: 8px; color: {t["text"]}; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; }}
QCheckBox::indicator {{
    border: 1px solid {t["border_hi"]};
    border-radius: 4px;
    background: {t["surface2"]};
}}
QCheckBox::indicator:hover {{ border-color: {t["accent_hi"]}; }}
QCheckBox::indicator:checked {{
    background: {t["accent"]};
    border-color: {t["accent"]};
    image: none;
}}
QRadioButton::indicator {{
    border: 1px solid {t["border_hi"]};
    border-radius: 9px;
    background: {t["surface2"]};
}}
QRadioButton::indicator:checked {{
    background: {t["accent"]};
    border: 4px solid {t["surface2"]};
}}

/* ---------- menus + tooltips ---------- */
QMenu {{
    background: {t["surface"]};
    border: 1px solid {t["border"]};
    border-radius: 8px;
    padding: 4px;
}}
QMenu::item {{ padding: 7px 18px; border-radius: 5px; }}
QMenu::item:selected {{ background: {t["accent"]}; color: white; }}
QMenu::separator {{ height: 1px; background: {t["border"]}; margin: 4px 6px; }}
QToolTip {{
    color: {t["text"]};
    background: {t["surface2"]};
    border: 1px solid {t["border_hi"]};
    padding: 6px 10px;
    border-radius: 6px;
}}

/* ---------- sidebar ---------- */
#SideNav {{
    background: {t["surface"]};
    border-right: 1px solid {t["border"]};
}}
#SideNavTitle {{
    font-size: 12pt;
    font-weight: 700;
    color: {t["text"]};
    letter-spacing: 0.2px;
}}
#SideNavSub {{
    color: {t["text_mute"]};
    font-size: 8.5pt;
}}
#SideNavList {{
    border: none;
    background: transparent;
    font-size: 10.5pt;
    outline: none;
}}
#SideNavList::item {{
    padding: 9px 14px;
    border-radius: 9px;
    margin: 3px 0;
    color: {t["text_dim"]};
}}
#SideNavList::item:selected {{
    background: {t["accent"]};
    color: white;
    font-weight: 600;
}}
#SideNavList::item:hover:!selected {{
    background: {t["surface3"]};
    color: {t["text"]};
}}
#SideNavButton {{
    text-align: left;
    padding: 8px 12px;
    border: none;
    background: transparent;
    border-radius: 7px;
    color: {t["text_dim"]};
}}
#SideNavButton:hover {{
    background: {t["surface3"]};
    color: {t["text"]};
}}

/* ---------- status pills (used via objectName) ---------- */
QLabel#StatusPillGood {{
    background: rgba(34,197,94,0.14);
    color: {t["good"]};
    border: 1px solid rgba(34,197,94,0.35);
    border-radius: 10px;
    padding: 2px 10px;
    font-weight: 600;
    font-size: 9pt;
}}
QLabel#StatusPillWarn {{
    background: rgba(245,158,11,0.14);
    color: {t["warn"]};
    border: 1px solid rgba(245,158,11,0.35);
    border-radius: 10px;
    padding: 2px 10px;
    font-weight: 600;
    font-size: 9pt;
}}
QLabel#StatusPillBad {{
    background: rgba(239,68,68,0.14);
    color: {t["bad"]};
    border: 1px solid rgba(239,68,68,0.35);
    border-radius: 10px;
    padding: 2px 10px;
    font-weight: 600;
    font-size: 9pt;
}}
QLabel#StatusPillInfo {{
    background: rgba(59,130,246,0.14);
    color: {t["accent_hi"]};
    border: 1px solid rgba(59,130,246,0.35);
    border-radius: 10px;
    padding: 2px 10px;
    font-weight: 600;
    font-size: 9pt;
}}

/* ---------- card headings ---------- */
QLabel#CardTitle {{ font-size: 11pt; font-weight: 700; color: {t["text"]}; }}
QLabel#CardSub   {{ font-size: 9pt;  color: {t["text_mute"]}; }}
QLabel#Hint      {{ font-size: 9pt;  color: {t["text_mute"]}; }}
QFrame#Divider   {{ background: {t["border"]}; min-height: 1px; max-height: 1px; border: none; }}

/* ---------- splitters ---------- */
QSplitter::handle {{ background: {t["border"]}; }}
QSplitter::handle:horizontal {{ width: 2px; }}
QSplitter::handle:vertical   {{ height: 2px; }}
"""


def _build_palette(t: dict, is_dark: bool) -> QPalette:
    p = QPalette()
    bg = QColor(t["bg"])
    base = QColor(t["surface"])
    text = QColor(t["text"])
    mid = QColor(t["border"])
    highlight = QColor(t["accent"])
    p.setColor(QPalette.ColorRole.Window, bg)
    p.setColor(QPalette.ColorRole.WindowText, text)
    p.setColor(QPalette.ColorRole.Base, base)
    p.setColor(QPalette.ColorRole.AlternateBase, QColor(t["surface2"]))
    p.setColor(QPalette.ColorRole.Text, text)
    p.setColor(QPalette.ColorRole.Button, QColor(t["surface2"]))
    p.setColor(QPalette.ColorRole.ButtonText, text)
    p.setColor(QPalette.ColorRole.BrightText, QColor(t["bad"]))
    p.setColor(QPalette.ColorRole.ToolTipBase, base)
    p.setColor(QPalette.ColorRole.ToolTipText, text)
    p.setColor(QPalette.ColorRole.Highlight, highlight)
    p.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    p.setColor(QPalette.ColorRole.Link, QColor(t["accent_hi"]))
    p.setColor(QPalette.ColorRole.Mid, mid)
    p.setColor(QPalette.ColorRole.Midlight, QColor(t["surface3"]))
    p.setColor(QPalette.ColorRole.PlaceholderText, QColor(t["text_mute"]))
    dis_text = QColor(t["text_mute"])
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, dis_text)
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, dis_text)
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, dis_text)
    return p


def _resolve_mode(mode: str) -> str:
    if mode in ("light", "dark"):
        return mode
    try:
        scheme = QGuiApplication.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return "dark"
    except Exception:
        pass
    return "light"


def apply_theme(app: QApplication, mode: str = "system"):
    """Apply theme to the running QApplication."""
    resolved = _resolve_mode(mode)
    t = _TOKENS[resolved]
    app.setStyle("Fusion")
    # Slightly larger default font — reads crisper on modern 1440p+ displays.
    f = app.font()
    f.setFamily("Segoe UI Variable")
    f.setPointSizeF(max(10.0, f.pointSizeF()))
    f.setHintingPreference(QFont.HintingPreference.PreferDefaultHinting)
    app.setFont(f)
    app.setPalette(_build_palette(t, is_dark=(resolved == "dark")))
    app.setStyleSheet(_qss(t))


__all__ = ["apply_theme"]
