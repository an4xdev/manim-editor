"""Edit → Preferences…: the app's options, kept in QSettings("Studio", "Studio")."""

from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from studio import logs
from studio.render import QUALITIES

LOG_LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR"]
DEFAULTS: dict[str, Any] = {
    "auto_preview": True,
    "preview_delay_s": 2.0,
    "export_quality": "l",
    "wheel_needs_focus": True,
    "log_level": "INFO",
    "log_dir": "",  # empty: the default folder
    "backup_every": 10,  # edits between scene backups; 0: off
}


def keep_splitter(split: QSplitter, name: str) -> None:
    """Restore a splitter's sizes from the last run and save them whenever it is dragged."""
    sizes = QSettings("Studio", "Studio").value(f"layout/{name}")
    if isinstance(sizes, list) and len(sizes) == split.count():
        split.setSizes([int(x) for x in sizes])
    split.splitterMoved.connect(
        lambda *_: QSettings("Studio", "Studio").setValue(f"layout/{name}", split.sizes())
    )


def keep_geometry(widget: QWidget, name: str) -> None:
    """Restore a window's size and place from the last run and save them every few seconds
    while it is open, so a killed app keeps them too. A main window keeps its docks as well."""
    settings = QSettings("Studio", "Studio")
    if settings.value(f"layout/{name}"):
        widget.restoreGeometry(settings.value(f"layout/{name}"))
    save_state = getattr(widget, "saveState", None)
    restore_state = getattr(widget, "restoreState", None)
    has_state = callable(save_state) and callable(restore_state)
    if has_state and restore_state and settings.value(f"layout/{name}_state"):
        restore_state(settings.value(f"layout/{name}_state"))

    def save() -> None:
        s = QSettings("Studio", "Studio")
        s.setValue(f"layout/{name}", widget.saveGeometry())
        if has_state and save_state:
            s.setValue(f"layout/{name}_state", save_state())

    timer = QTimer(widget)
    timer.timeout.connect(lambda: save() if widget.isVisible() else None)
    timer.start(2000)
    widget.destroyed.connect(timer.stop)
    if hasattr(widget, "finished"):
        widget.finished.connect(lambda *_: save())


class Prefs:
    """Typed access to the stored options; a missing or bad value falls back to its default."""

    def __init__(self, settings: QSettings | None = None):
        self.settings = settings or QSettings("Studio", "Studio")

    def get(self, name: str) -> Any:
        default = DEFAULTS[name]
        raw = self.settings.value(f"prefs/{name}", default)
        try:
            if isinstance(default, bool):
                return raw if isinstance(raw, bool) else str(raw).lower() in ("true", "1")
            if isinstance(default, float):
                return float(str(raw))
            if isinstance(default, int):
                return int(float(str(raw)))
            value = str(raw)
        except (TypeError, ValueError):
            return default
        if name == "export_quality" and value not in QUALITIES:
            return default
        if name == "log_level" and value not in LOG_LEVELS:
            return default
        return value

    def set(self, name: str, value: Any) -> None:
        self.settings.setValue(f"prefs/{name}", value)

    @property
    def auto_preview(self) -> bool:
        return bool(self.get("auto_preview"))

    @property
    def preview_delay_s(self) -> float:
        return min(max(float(self.get("preview_delay_s")), 0.2), 60.0)

    @property
    def export_quality(self) -> str:
        return str(self.get("export_quality"))

    @property
    def wheel_needs_focus(self) -> bool:
        return bool(self.get("wheel_needs_focus"))

    @property
    def log_level(self) -> str:
        return str(self.get("log_level"))

    @property
    def backup_every(self) -> int:
        return min(max(int(self.get("backup_every")), 0), 1000)

    @property
    def log_dir(self) -> str:
        return str(self.get("log_dir") or "")


class PreferencesDialog(QDialog):
    def __init__(self, prefs: Prefs, parent: QWidget | None = None):
        super().__init__(parent)
        self.prefs = prefs
        self.setWindowTitle("Preferences")
        keep_geometry(self, "preferences")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.auto_preview = QCheckBox("render the -ql preview after each change")
        self.auto_preview.setChecked(prefs.auto_preview)
        form.addRow("Preview", self.auto_preview)
        self.delay = QDoubleSpinBox()
        self.delay.setRange(0.2, 60)
        self.delay.setSingleStep(0.5)
        self.delay.setSuffix(" s")
        self.delay.setValue(prefs.preview_delay_s)
        form.addRow("Preview delay", self.delay)
        self.quality = QComboBox()
        for q, name in QUALITIES.items():
            self.quality.addItem(f"{q} — {name}", q)
        self.quality.setCurrentIndex(list(QUALITIES).index(prefs.export_quality))
        form.addRow("Export quality", self.quality)
        self.wheel = QCheckBox("the mouse wheel changes a field only when it has focus")
        self.wheel.setChecked(prefs.wheel_needs_focus)
        form.addRow("Fields", self.wheel)
        self.backup_every = QSpinBox()
        self.backup_every.setRange(0, 1000)
        self.backup_every.setSuffix(" edits")
        self.backup_every.setSpecialValueText("off")
        self.backup_every.setValue(prefs.backup_every)
        self.backup_every.setToolTip(
            "Every change is saved at once; a backup of the scene is also kept before the "
            "first edit and every N edits (File → Restore backup…)"
        )
        form.addRow("Scene backup every", self.backup_every)
        self.level = QComboBox()
        self.level.addItems(LOG_LEVELS)
        self.level.setCurrentText(prefs.log_level)
        form.addRow("Log level", self.level)
        folder = QHBoxLayout()
        self.log_dir = QLineEdit(prefs.log_dir)
        self.log_dir.setPlaceholderText(str(logs.default_log_dir()))
        folder.addWidget(self.log_dir, 1)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        folder.addWidget(browse)
        default = QPushButton("Default")
        default.clicked.connect(self.log_dir.clear)
        folder.addWidget(default)
        form.addRow("Log folder", folder)
        if os.environ.get("STUDIO_LOG_DIR"):
            env = QLabel(f"STUDIO_LOG_DIR is set: logs go to {os.environ['STUDIO_LOG_DIR']}")
            env.setObjectName("muted")
            env.setWordWrap(True)
            form.addRow("", env)
        lay.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _browse(self) -> None:
        start = self.log_dir.text() or str(logs.default_log_dir())
        path = QFileDialog.getExistingDirectory(self, "Log folder", start)
        if path:
            self.log_dir.setText(path)

    def accept(self) -> None:
        p = self.prefs
        p.set("auto_preview", self.auto_preview.isChecked())
        p.set("preview_delay_s", round(self.delay.value(), 2))
        p.set("export_quality", self.quality.currentData())
        p.set("wheel_needs_focus", self.wheel.isChecked())
        p.set("log_level", self.level.currentText())
        p.set("log_dir", self.log_dir.text().strip())
        p.set("backup_every", self.backup_every.value())
        super().accept()
