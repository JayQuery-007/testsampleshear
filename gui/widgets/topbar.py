"""
gui/widgets/topbar.py -- Top status bar (light theme).

Layout:
  LEFT  : Brand title/subtitle  |  Date  Time  Shift  (right next to brand)
  RIGHT : Machine Status (wide) | ENV1 | ENV2 | Alert badge | Mode badge (small)

Changes vs previous:
  - Date/Time/Shift are directly adjacent to brand, no wasted gap
  - Machine Status min_w=200, font 13px bold
  - SHEETS removed from topbar (now in metrics panel)
  - TOP LASER / BOTTOM LASER / ENCODER dots removed
  - Mode badge text shortened ("OPERATOR" / "ENGINEER"), font 10px, smaller padding
"""

import datetime
from PySide6.QtWidgets import (
    QWidget, QSizePolicy, QVBoxLayout, QHBoxLayout, QLabel, QFrame,
)
from PySide6.QtCore import QTimer, Slot
from gui.widgets.alert_topbar_badge import AlertTopbarBadge
from config.constants import CLOCK_UPDATE_MS

_TOPBAR_SENSORS = {
    "ENV_1": "ENV 1",
    "ENV_2": "ENV 2",
}


def _set_dot(dot: QLabel, state: str) -> None:
    dot.setProperty("state", state)
    dot.style().unpolish(dot)
    dot.style().polish(dot)
    dot.update()


class TopBar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("TopbarFrame")

        root = QHBoxLayout(self)
        root.setContentsMargins(16, 0, 14, 0)
        root.setSpacing(0)

        # ── LEFT cluster: brand + date/time/shift ─────────────────────────
        brand_col = QVBoxLayout()
        brand_col.setSpacing(2)
        brand_col.setContentsMargins(0, 0, 0, 0)
        brand_title = QLabel("STEEL SHEET DIMENSION MEASUREMENT SYSTEM")
        brand_title.setObjectName("BrandTitle")
        brand_subtitle = QLabel("Laser Profile  |  Rotary Encoder  |  Metrology System")
        brand_subtitle.setObjectName("BrandSubtitle")
        brand_col.addWidget(brand_title)
        brand_col.addWidget(brand_subtitle)
        root.addLayout(brand_col)

        root.addWidget(self._vsep())

        self.top_date,  date_box  = self._node("DATE",  "--/--/----", 88)
        self.top_time,  time_box  = self._node("TIME",  "--:--:--",   76)
        self.top_shift, shift_box = self._node("SHIFT", "SHIFT A",    64)
        for box in (date_box, time_box, shift_box):
            root.addWidget(box, stretch=0)

        root.addWidget(self._vsep())

        # ── Machine status — stretch=1 so it eats all free horizontal space
        self.top_machine_status, ms_box = self._node("MACHINE STATUS", "STOPPED", 160)
        self.top_machine_status.setStyleSheet(
            "font-size: 13px; font-weight: bold; color: #0D1B2A;"
        )
        ms_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        root.addWidget(ms_box, stretch=1)
        root.addWidget(self._vsep())

        # ENV nodes
        self._env_nodes: dict[str, dict] = {}
        for sid, label in _TOPBAR_SENSORS.items():
            node, box = self._env_node(label)
            self._env_nodes[sid] = node
            root.addWidget(box)
            root.addWidget(self._vsep())

        # Alert badge
        self.alert_badge = AlertTopbarBadge()
        root.addWidget(self.alert_badge)
        root.addSpacing(10)

        # Mode badge — compact
        self.mode_badge = QLabel("OPERATOR")
        self.mode_badge.setObjectName("ModeStatusBadge")
        self.mode_badge.setProperty("mode", "operator")
        root.addWidget(self.mode_badge)

        # Clock
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tick)
        self._clock.start(CLOCK_UPDATE_MS)
        self._tick()

    # ── Factories ─────────────────────────────────────────────────────────

    @staticmethod
    def _vsep() -> QFrame:
        f = QFrame()
        f.setFrameShape(QFrame.Shape.VLine)
        f.setStyleSheet(
            "background-color: #C8D4E0; max-width: 1px; border: none; margin: 10px 6px;"
        )
        return f

    @staticmethod
    def _node(label_text: str, val_text: str, min_w: int = 80) -> tuple:
        """Returns (value_QLabel, container_QWidget)."""
        box = QWidget()
        box.setProperty("class", "StatusContainerBlock")
        box.setMinimumWidth(min_w)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(10, 5, 10, 5)
        lay.setSpacing(2)
        lbl = QLabel(label_text)
        lbl.setProperty("class", "StatusLabelText")
        val = QLabel(val_text)
        val.setProperty("class", "StatusValueText")
        lay.addWidget(lbl)
        lay.addWidget(val)
        return val, box

    @staticmethod
    def _env_node(short_label: str) -> tuple:
        """Returns (node_dict, container_QWidget)."""
        box = QWidget()
        box.setProperty("class", "StatusContainerBlock")
        box.setMinimumWidth(110)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(10, 5, 10, 5)
        lay.setSpacing(2)

        lbl_row = QHBoxLayout()
        lbl_row.setSpacing(4)
        lbl_row.setContentsMargins(0, 0, 0, 0)
        dot = QLabel()
        dot.setFixedSize(7, 7)
        dot.setProperty("class", "StatusDot")
        _set_dot(dot, "offline")
        lbl = QLabel(short_label)
        lbl.setProperty("class", "StatusLabelText")
        lbl_row.addWidget(dot)
        lbl_row.addWidget(lbl)
        lbl_row.addStretch()
        lay.addLayout(lbl_row)

        val_row = QHBoxLayout()
        val_row.setSpacing(3)
        val_row.setContentsMargins(0, 0, 0, 0)
        val_temp = QLabel("-- degC")
        val_temp.setProperty("class", "StatusValueText")
        sep = QLabel("|")
        sep.setProperty("class", "TopbarSeparator")
        val_hum = QLabel("-- %RH")
        val_hum.setProperty("class", "StatusValueText")
        val_row.addWidget(val_temp)
        val_row.addWidget(sep)
        val_row.addWidget(val_hum)
        lay.addLayout(val_row)

        return {"dot": dot, "val_temp": val_temp, "val_humidity": val_hum}, box

    # ── Public slots ──────────────────────────────────────────────────────

    @Slot(str, float, float)
    def set_env(self, sensor_id: str, temp: float, humidity: float) -> None:
        node = self._env_nodes.get(sensor_id)
        if not node:
            return
        _set_dot(node["dot"], "online")
        node["val_temp"].setText(f"{temp:.1f} degC")
        node["val_humidity"].setText(f"{humidity:.1f} %RH")

    @Slot(str, str)
    def set_env_error(self, sensor_id: str, msg: str) -> None:
        node = self._env_nodes.get(sensor_id)
        if not node:
            return
        _set_dot(node["dot"], "offline")
        node["val_temp"].setText("ERR")
        node["val_humidity"].setText("ERR")

    def set_hardware_status(self, msg: str) -> None:
        self.top_machine_status.setText(msg)

    def set_mode(self, mode: str) -> None:
        if mode == "engineer":
            self.mode_badge.setText("ENGINEER")
            self.mode_badge.setProperty("mode", "engineer")
        else:
            self.mode_badge.setText("OPERATOR")
            self.mode_badge.setProperty("mode", "operator")
        self.mode_badge.style().unpolish(self.mode_badge)
        self.mode_badge.style().polish(self.mode_badge)

    @Slot(int)
    def set_sheet_count(self, count: int) -> None:
        # Sheets moved to MetricsPanel; kept for signal compat
        pass

    @Slot()
    def _tick(self) -> None:
        now = datetime.datetime.now()
        self.top_date.setText(now.strftime("%d %b %Y"))
        self.top_time.setText(now.strftime("%H:%M:%S"))
        hour = now.hour
        if   6 <= hour < 14:  self.top_shift.setText("SHIFT A")
        elif 14 <= hour < 22: self.top_shift.setText("SHIFT B")
        else:                  self.top_shift.setText("SHIFT C")

    @Slot()
    def update_clock(self) -> None:
        self._tick()