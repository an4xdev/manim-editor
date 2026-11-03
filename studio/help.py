"""Help → Controls: every mouse gesture and shortcut, including the ones nothing on screen
shows (second click into a part, modifier keys while dragging, wheel rules)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from studio.preferences import keep_geometry

# (where, gesture, what it does)
CONTROLS: list[tuple[str, str, str]] = [
    ("Canvas", "Click", "Select an element (with the key under the playhead, if any)"),
    (
        "Canvas",
        "Click the selected element again",
        "Select the part under the cursor (e.g. window.frame); a drag then moves only "
        "that part. The status bar says so",
    ),
    ("Canvas", "Esc", "From a part back to the whole element"),
    ("Canvas", "Click the background", "Clear the selection"),
    ("Canvas", "Shift + click", "Add an element to the selection (for Make element)"),
    (
        "Canvas",
        "Drag",
        "Move: with the playhead on a key it changes that key, elsewhere it adds one "
        "anchored to the word under the playhead; in 9:16 it goes into the vertical override",
    ),
    ("Canvas", "Shift while dragging", "Move along one axis only"),
    ("Canvas", "Ctrl while dragging", "Snap the position to 0.1 units"),
    ("Canvas", "Drag a corner handle", "Scale"),
    ("Canvas", "Drag the top handle", "Rotate (Shift snaps to 15°)"),
    ("Canvas", "Arrow keys", "Nudge by 0.05 units (Shift: 0.5)"),
    ("Timeline", "Click the ruler or an empty spot", "Move the playhead (drag to scrub)"),
    ("Timeline", "Click an element's name", "Select the element"),
    (
        "Timeline",
        "Click a key (diamond)",
        "Select the key and put the playhead on it, so a drag on the canvas edits that key",
    ),
    (
        "Timeline",
        "Drag a key, action, camera key or sound",
        "Move it in time; it snaps to word starts and beat edges",
    ),
    ("Timeline", "Double-click an element row", "Add a key at that time"),
    ("Timeline", "Delete / Backspace", "Delete the selected key, action, camera key or sound"),
    ("Timeline", "Drag along the words row", "Select words (then Pin to selected words)"),
    ("Timeline", "Drag a pin's edge", "Re-pin the beat to other words"),
    ("Timeline", "Wheel", "Scroll in time"),
    ("Timeline", "Ctrl + wheel", "Zoom around the cursor"),
    ("Timeline", "Click the voice waveform", "Move the playhead there"),
    ("Elements list", "Double-click", "Add the element to the scene"),
    ("Elements list", "Right-click", "Add or edit the element"),
    ("Element editor", "Drag a part", "Move it; the wheel zooms"),
    (
        "Properties",
        "Wheel over a field",
        "Changes it only when it has focus (click it first); otherwise scrolls the panel "
        "(Preferences)",
    ),
    ("Properties", "Padlock", "Make every field read-only"),
    ("Properties", "↶ next to a field", "Put back its value from before your last change"),
    ("Keys", "Space", "Play / pause"),
    ("Keys", "Home / End", "Playhead to the start / end"),
    ("Keys", "Ctrl+1 / Ctrl+2", "Lay out for 16:9 / 9:16"),
    ("Keys", "Ctrl+0", "Fit the timeline"),
    ("Keys", "Ctrl+Z / Ctrl+Shift+Z", "Undo / redo (also while a field has focus)"),
    ("Keys", "Ctrl+,", "Preferences"),
    ("Keys", "Ctrl+O", "Open an episode"),
    ("Keys", "F1", "This list"),
]


class ControlsDialog(QDialog):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Controls")
        self.resize(820, 640)
        keep_geometry(self, "controls")
        lay = QVBoxLayout(self)
        self.table = QTableWidget(len(CONTROLS), 3)
        self.table.setHorizontalHeaderLabels(["Where", "Gesture", "What it does"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(True)
        for row, cells in enumerate(CONTROLS):
            for col, text in enumerate(cells):
                self.table.setItem(row, col, QTableWidgetItem(text))
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.resizeRowsToContents()
        lay.addWidget(self.table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
