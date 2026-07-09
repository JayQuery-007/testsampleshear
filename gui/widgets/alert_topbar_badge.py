"""
gui/widgets/alert_topbar_badge.py  —  Compact alert indicator for the TopBar.

Sits in the topbar between hardware dots and mode badge.
Shows a coloured count pill: green/OK when no alerts, amber for warnings,
red (pulsing) for critical.

Clicking it opens the AlertPanel (via a signal).
"""

from PySide6.QtCore import Qt, Signal, Slot, QTimer
from PySide6.QtWidgets import QLabel


class AlertTopbarBadge(QLabel):
    """
    A clickable QLabel pill that shows active alert counts.

    Signals
    -------
    clicked()  : user clicked the badge (connect to AlertPanel toggle)
    """

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._crit = 0
        self._warn = 0
        self._info = 0
        self._pulse = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(28)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._blink)
        self._refresh()

    # ── Public ────────────────────────────────────────────────────────────────

    @Slot(int, int, int)
    def set_counts(self, crit: int, warn: int, info: int):
        self._crit = crit
        self._warn = warn
        self._info = info
        if crit > 0:
            self._timer.start(500)
        else:
            self._timer.stop()
            self._pulse = False
        self._refresh()

    def mousePressEvent(self, event):
        self.clicked.emit()

    # ── Internal ──────────────────────────────────────────────────────────────

    def _blink(self):
        self._pulse = not self._pulse
        self._refresh()

    def _refresh(self):
        total = self._crit + self._warn + self._info
        if total == 0:
            self.setText("  ALERTS: OK  ")
            self.setStyleSheet("""
                QLabel {
                    background: #2da44e;
                    color: white;
                    font-size: 10px;
                    font-weight: 700;
                    border-radius: 4px;
                    padding: 0px 8px;
                }
            """)
        elif self._crit > 0:
            bg = "#cf222e" if not self._pulse else "#ff4d5e"
            label = f"  {self._crit} CRITICAL  " if self._crit == total else \
                    f"  {self._crit}C  {self._warn}W  "
            self.setText(label)
            self.setStyleSheet(f"""
                QLabel {{
                    background: {bg};
                    color: white;
                    font-size: 10px;
                    font-weight: 700;
                    border-radius: 4px;
                    padding: 0px 8px;
                }}
            """)
        else:
            label = f"  {self._warn} WARN  " if self._warn == total else \
                    f"  {self._warn}W {self._info}I  "
            self.setText(label)
            self.setStyleSheet("""
                QLabel {
                    background: #d97706;
                    color: white;
                    font-size: 10px;
                    font-weight: 700;
                    border-radius: 4px;
                    padding: 0px 8px;
                }
            """)