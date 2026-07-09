"""
gui/widgets/topbar.py -- Top status bar (light theme, no inline setStyleSheet).

Added in this version:
    - SHEETS node (between MACHINE STATUS and ENV nodes)
    - set_sheet_count(n) public method (called by main_window via SheetStore)
"""

import datetime
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel
from PySide6.QtCore import QTimer, Slot
from gui.widgets.alert_topbar_badge import AlertTopbarBadge
from config.constants import CLOCK_UPDATE_MS

_TOPBAR_SENSORS = {
    "ENV_1": "ENV 1",
    "ENV_2": "ENV 2",
}


def _set_dot(dot: QLabel, state: str) -> None:
    """Update a StatusDot's state property and re-polish."""
    dot.setProperty("state", state)
    dot.style().unpolish(dot)
    dot.style().polish(dot)
    dot.update()


class TopBar(QWidget):
    """
    Top status bar: brand, date/time/shift, env nodes, hardware dots, mode badge.

    Public methods:
        set_env(sensor_id, temp, humidity)
        set_env_error(sensor_id, msg)
        set_hardware_status(msg)
        set_mode(mode)
        set_sheet_count(n)
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("TopbarFrame")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(14)

        # Brand block
        brand_block = QVBoxLayout()
        brand_block.setSpacing(2)
        brand_title    = QLabel("STEEL SHEET DIMENSION MEASUREMENT SYSTEM")
        brand_title.setObjectName("BrandTitle")
        brand_subtitle = QLabel("Top Laser Sensor  -  Bottom Laser Sensor  -  Rotary Encoder")
        brand_subtitle.setObjectName("BrandSubtitle")
        brand_block.addWidget(brand_title)
        brand_block.addWidget(brand_subtitle)
        layout.addLayout(brand_block)

        layout.addStretch()

        # Status nodes
        self.top_date           = self._make_node("DATE",           "--/--/----", layout)
        self.top_time           = self._make_node("TIME",           "--:--:--",   layout)
        self.top_shift          = self._make_node("SHIFT",          "SHIFT A",    layout)
        self.top_machine_status = self._make_node("MACHINE STATUS", "STOPPED",    layout)

        # ── Sheet counter node ────────────────────────────────────────────
        # Sits right after MACHINE STATUS — visible in both operator and
        # engineer modes.  Value is the session-persistent sheet count.
        self.top_sheets = self._make_node("SHEETS", "0", layout)
        # Give it a subtle orange tint to stand out
        self.top_sheets.setStyleSheet(
            "font-size: 16px; font-weight: bold; color: #F97316;"
        )

        # Environmental sensor nodes
        self._env_nodes: dict[str, dict] = {}
        for sid, short_label in _TOPBAR_SENSORS.items():
            self._env_nodes[sid] = self._make_env_node(short_label, layout)

        # Hardware dots
        self.dot_top     = self._make_hw_dot("TOP LASER",    layout)
        self.dot_bottom  = self._make_hw_dot("BOTTOM LASER", layout)
        self.dot_encoder = self._make_hw_dot("ENCODER",      layout)

        # Alert count badge
        self.alert_badge = AlertTopbarBadge()
        layout.addWidget(self.alert_badge)

        # Mode badge
        self.mode_badge = QLabel("OPERATOR MODE")
        self.mode_badge.setObjectName("ModeStatusBadge")
        self.mode_badge.setProperty("mode", "operator")
        layout.addWidget(self.mode_badge)

        # Clock
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tick)
        self._clock.start(CLOCK_UPDATE_MS)
        self._tick()

    # ------------------------------------------------------------------ helpers

    def _make_node(self, label_text: str, val_text: str, target) -> QLabel:
        """Labeled status box used for date, time, shift, machine status, sheets."""
        box = QWidget()
        box.setProperty("class", "StatusContainerBlock")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(1)

        lbl = QLabel(label_text)
        lbl.setProperty("class", "StatusLabelText")
        val = QLabel(val_text)
        val.setProperty("class", "StatusValueText")

        lay.addWidget(lbl)
        lay.addWidget(val)
        target.addWidget(box)
        return val

    def _make_env_node(self, short_label: str, target) -> dict:
        """Compact env node: [dot  LABEL] / [temp  -  humidity]."""
        box = QWidget()
        box.setProperty("class", "StatusContainerBlock")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(2)

        # Label row
        lbl_row = QHBoxLayout()
        lbl_row.setSpacing(5)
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

        # Value row
        val_row = QHBoxLayout()
        val_row.setSpacing(6)
        val_row.setContentsMargins(0, 0, 0, 0)

        val_temp = QLabel("-- degC")
        val_temp.setProperty("class", "StatusValueText")
        sep = QLabel("-")
        sep.setProperty("class", "TopbarSeparator")
        val_hum = QLabel("-- %RH")
        val_hum.setProperty("class", "StatusValueText")

        val_row.addWidget(val_temp)
        val_row.addWidget(sep)
        val_row.addWidget(val_hum)
        lay.addLayout(val_row)

        target.addWidget(box)
        return {"dot": dot, "val_temp": val_temp, "val_humidity": val_hum}

    def _make_hw_dot(self, text: str, target) -> QLabel:
        """Hardware status dot + label (inline, no box)."""
        container = QWidget()
        lay = QHBoxLayout(container)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)

        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot.setProperty("class", "StatusDot")
        _set_dot(dot, "offline")

        lbl = QLabel(text)
        lbl.setProperty("class", "StatusLabelText")
        lay.addWidget(dot)
        lay.addWidget(lbl)
        target.addWidget(container)
        return dot

    # ------------------------------------------------------------------ public

    @Slot(str, float, float)
    def set_env(self, sensor_id: str, temp: float, humidity: float) -> None:
        node = self._env_nodes.get(sensor_id)
        if node is None:
            return
        _set_dot(node["dot"], "online")
        node["val_temp"].setText(f"{temp:.1f} degC")
        node["val_humidity"].setText(f"{humidity:.1f} %RH")

    @Slot(str, str)
    def set_env_error(self, sensor_id: str, msg: str) -> None:
        node = self._env_nodes.get(sensor_id)
        if node is None:
            return
        _set_dot(node["dot"], "offline")
        node["val_temp"].setText("ERR")
        node["val_humidity"].setText("ERR")

    def set_hardware_status(self, msg: str) -> None:
        self.top_machine_status.setText(msg)
        state = "online" if "ONLINE" in msg else "offline"
        _set_dot(self.dot_top,     state)
        _set_dot(self.dot_bottom,  state)
        _set_dot(self.dot_encoder, state)

    def set_mode(self, mode: str) -> None:
        if mode == "engineer":
            self.mode_badge.setText("ENGINEER HUB MODE")
            self.mode_badge.setProperty("mode", "engineer")
        else:
            self.mode_badge.setText("OPERATOR MODE")
            self.mode_badge.setProperty("mode", "operator")
        self.mode_badge.style().unpolish(self.mode_badge)
        self.mode_badge.style().polish(self.mode_badge)

    @Slot(int)
    def set_sheet_count(self, count: int) -> None:
        """Update the SHEETS node in the topbar.  Called by SheetStore signal."""
        self.top_sheets.setText(str(count))

    # ------------------------------------------------------------------ clock

    @Slot()
    def _tick(self) -> None:
        now = datetime.datetime.now()
        self.top_date.setText(now.strftime("%d %b %Y"))
        self.top_time.setText(now.strftime("%H:%M:%S"))
        hour = now.hour
        if   6 <= hour < 14:  self.top_shift.setText("SHIFT A")
        elif 14 <= hour < 22: self.top_shift.setText("SHIFT B")
        else:                  self.top_shift.setText("SHIFT C")

    # Keep old slot name for backward compat
    @Slot()
    def update_clock(self) -> None:
        self._tick()