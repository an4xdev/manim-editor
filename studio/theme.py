"""The app's look: one dict of colour tokens, a QSS stylesheet and a palette built from it,
and icons from qtawesome."""

from __future__ import annotations

from typing import Any

TOKENS = {
    "bg": "#0E1116",
    "panel": "#151A21",
    "panel_alt": "#1B222B",
    "border": "#262E39",
    "text": "#E6E6E6",
    "muted": "#8B95A3",
    "accent": "#3DD68C",
    "accent_dim": "#1F6B47",
    "warn": "#F2B84B",
    "error": "#F25F5C",
    "hardware": "#F28C28",
}
BEAT_COLORS = ["#3DD68C", "#58C4DD", "#F2B84B", "#C792EA", "#F28C28", "#FF6B9A"]
FONT_STACK = '"Inter", "Noto Sans", "Segoe UI", "Helvetica Neue", sans-serif'
MONO_STACK = '"JetBrains Mono", "Noto Sans Mono", "DejaVu Sans Mono", monospace'
RADIUS = 6


def beat_color(n: int) -> str:
    return BEAT_COLORS[(n - 1) % len(BEAT_COLORS)]


def qss(t: dict[str, str] = TOKENS) -> str:
    return f"""
* {{ font-family: {FONT_STACK}; font-size: 10pt; color: {t["text"]}; }}
QMainWindow, QDialog {{ background: {t["bg"]}; }}
QWidget {{ background: transparent; }}
QDockWidget {{ titlebar-close-icon: none; }}
QDockWidget::title {{
  background: {t["panel_alt"]}; padding: 6px 10px; border-bottom: 1px solid {t["border"]};
  text-transform: uppercase; font-weight: 600; color: {t["muted"]};
}}
QDockWidget > QWidget, #panel {{ background: {t["panel"]}; }}
#centre {{ background: {t["bg"]}; }}
QToolBar {{ background: {t["panel"]}; border: none; border-bottom: 1px solid {t["border"]}; spacing: 4px; padding: 4px 8px; }}
QToolBar::separator {{ background: {t["border"]}; width: 1px; margin: 4px 6px; }}
QToolButton, QPushButton {{
  background: {t["panel_alt"]}; border: 1px solid {t["border"]}; border-radius: {RADIUS}px;
  padding: 5px 10px;
}}
QToolButton:hover, QPushButton:hover {{ border-color: {t["accent"]}; }}
QToolButton:checked, QPushButton:checked {{ background: {t["accent_dim"]}; border-color: {t["accent"]}; }}
QToolButton:disabled, QPushButton:disabled {{ color: {t["muted"]}; }}
QPushButton#primary {{ background: {t["accent"]}; color: {t["bg"]}; font-weight: 600; border: none; }}
QPushButton#primary:hover {{ background: #5BE3A2; }}
QToolButton::menu-indicator {{ image: none; }}
QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
  background: {t["bg"]}; border: 1px solid {t["border"]}; border-radius: {RADIUS}px; padding: 4px 6px;
  selection-background-color: {t["accent_dim"]};
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus {{ border-color: {t["accent"]}; }}
QComboBox QAbstractItemView {{ background: {t["panel"]}; border: 1px solid {t["border"]}; }}
QListWidget, QTreeWidget, QTableWidget, QListView, QTreeView {{
  background: {t["panel"]}; border: none; outline: none; alternate-background-color: {t["panel_alt"]};
}}
QListWidget::item, QTreeWidget::item {{ padding: 6px 8px; border-radius: {RADIUS}px; }}
QListWidget::item:hover, QTreeWidget::item:hover {{ background: {t["panel_alt"]}; }}
QListWidget::item:selected, QTreeWidget::item:selected, QTableWidget::item:selected {{
  background: {t["accent_dim"]}; color: {t["text"]};
}}
QListWidget::item:selected {{ border-left: 3px solid {t["accent"]}; }}
QHeaderView::section {{ background: {t["panel_alt"]}; border: none; padding: 4px 6px; color: {t["muted"]}; }}
QTableWidget {{ gridline-color: {t["border"]}; }}
QScrollBar:vertical, QScrollBar:horizontal {{ background: {t["panel"]}; border: none; width: 10px; height: 10px; }}
QScrollBar::handle {{ background: {t["border"]}; border-radius: 5px; min-height: 24px; min-width: 24px; }}
QScrollBar::handle:hover {{ background: {t["muted"]}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; border: none; }}
QSplitter::handle {{ background: {t["border"]}; }}
QMainWindow::separator {{ background: {t["border"]}; width: 1px; height: 1px; }}
QMainWindow::separator:hover {{ background: {t["accent"]}; }}
QTabBar {{ background: {t["panel"]}; qproperty-drawBase: 0; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QStatusBar {{ background: {t["panel"]}; border-top: 1px solid {t["border"]}; color: {t["muted"]}; }}
QMenu {{ background: {t["panel"]}; border: 1px solid {t["border"]}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: {RADIUS}px; }}
QMenu::item:selected {{ background: {t["accent_dim"]}; }}
QMenuBar {{ background: {t["panel"]}; }}
QMenuBar::item:selected {{ background: {t["panel_alt"]}; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; padding: 6px 12px; color: {t["muted"]}; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {t["text"]}; border-bottom-color: {t["accent"]}; }}
QLabel#muted {{ color: {t["muted"]}; }}
QLabel#heading {{ font-weight: 600; color: {t["muted"]}; text-transform: uppercase; font-size: 9pt; }}
QLabel#mono, QPlainTextEdit#log {{ font-family: {MONO_STACK}; }}
QFrame#banner {{ background: {t["error"]}; border-radius: {RADIUS}px; }}
QFrame#banner QLabel {{ color: #FFFFFF; font-weight: 600; }}
QFrame#banner QPushButton {{ background: rgba(0,0,0,0.25); border: 1px solid rgba(255,255,255,0.5); color: #FFFFFF; }}
QToolTip {{ background: {t["panel_alt"]}; color: {t["text"]}; border: 1px solid {t["border"]}; padding: 4px; }}
"""


def apply(app: Any) -> None:
    """Fusion style + palette + stylesheet on a QApplication."""
    from PySide6.QtGui import QColor, QPalette

    app.setStyle("Fusion")
    pal = QPalette()
    roles = {
        QPalette.ColorRole.Window: "bg",
        QPalette.ColorRole.Base: "bg",
        QPalette.ColorRole.AlternateBase: "panel_alt",
        QPalette.ColorRole.Button: "panel_alt",
        QPalette.ColorRole.Text: "text",
        QPalette.ColorRole.WindowText: "text",
        QPalette.ColorRole.ButtonText: "text",
        QPalette.ColorRole.Highlight: "accent_dim",
        QPalette.ColorRole.HighlightedText: "text",
        QPalette.ColorRole.ToolTipBase: "panel_alt",
        QPalette.ColorRole.ToolTipText: "text",
        QPalette.ColorRole.PlaceholderText: "muted",
    }
    for role, token in roles.items():
        pal.setColor(role, QColor(TOKENS[token]))
    app.setPalette(pal)
    app.setStyleSheet(qss())


def icon(name: str, color: str | None = None) -> Any:
    """An mdi6 icon from qtawesome, in the theme's text colour; an empty icon if missing."""
    from PySide6.QtGui import QIcon

    try:
        import qtawesome as qta

        return qta.icon(
            f"mdi6.{name}",
            color=color or TOKENS["text"],
            color_disabled=TOKENS["muted"],
            color_active=TOKENS["accent"],
        )
    except Exception:
        return QIcon()
