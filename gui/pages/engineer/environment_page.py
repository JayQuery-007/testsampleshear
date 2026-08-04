"""
gui/pages/engineer/environment_page.py — Environmental sensors monitor page.

Displays two card groups:
  1. XY-MD02 cards  — temperature + humidity, one per entry in SENSOR_REGISTRY
  2. Thermocouple cards — temperature only, one per entry in TC_REGISTRY

Card features:
  - Status dot (green = online, red = offline, grey = not connected)
  - Live readings with last-updated timestamp
  - Sensor config label (port / slave address / baud rate)

Slots (XY-MD02):
    on_env_updated(sensor_id, temp, humidity)
    on_env_error(sensor_id, msg)

Slots (Thermocouple):
    on_tc_updated(sensor_id, temp)
    on_tc_error(sensor_id, msg)
"""

import datetime
from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QFrame,
)

from config.constants import TC_SENSORS, TC_BAUDRATE


# ── XY-MD02 sensor registry ───────────────────────────────────────────────────
# Add / remove entries here as sensors are commissioned.
# Format: sensor_id -> {"label": str, "port": str, "slave": int}
SENSOR_REGISTRY = {
    # "ENV_1": {"label": "Machine Area – Sensor 1", "port": "COM4", "slave": 1},
    "ENV_2": {"label": "Machine Area – Sensor 2", "port": "COM8", "slave": 1},
}

# ── Thermocouple registry (built from constants.py) ───────────────────────────
# sensor_id -> {"label": str, "port": str, "baudrate": int, "enabled": bool}
TC_REGISTRY: dict[str, dict] = {
    sid: {
        "label":    f"Thermocouple {i + 1}",
        "port":     port,
        "baudrate": TC_BAUDRATE,
        "enabled":  enabled,
    }
    for i, (sid, port, enabled) in enumerate(TC_SENSORS)
}


# ── Shared card base ──────────────────────────────────────────────────────────

class _CardBase(QFrame):
    """Common frame shell used by both card types."""

    _DOT_ON       = "#2da44e"   # green
    _DOT_OFF      = "#cf222e"   # red
    _DOT_DISABLED = "#8896a4"   # grey

    def __init__(self, sensor_id: str, parent=None):
        super().__init__(parent)
        self.sensor_id = sensor_id
        self.setObjectName("WorkspaceHeaderCard")
        self.setMinimumWidth(300)

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(16, 14, 16, 14)
        self._root.setSpacing(10)

        # Status dot (populated by subclass header build)
        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)

        # Last-update label (populated by subclass)
        self.lbl_updated = QLabel("Last update: —")
        self.lbl_updated.setStyleSheet("font-size: 10px; color: #8896a4;")

    # ── Helpers ───────────────────────────────────────────────────────────

    @staticmethod
    def _make_value_cell(title: str, init_val: str, unit: str,
                         grid: QGridLayout, col: int) -> QLabel:
        """Add a titled value+unit cell to the grid; return the value label."""
        cell = QWidget()
        cell.setProperty("class", "StatusContainerBlock")
        lay = QVBoxLayout(cell)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(2)

        lbl_title = QLabel(title)
        lbl_title.setProperty("class", "StatusLabelText")

        row_val = QHBoxLayout()
        row_val.setSpacing(4)
        val = QLabel(init_val)
        val.setStyleSheet("font-size: 26px; font-weight: bold; color: #1a2332;")
        lbl_unit = QLabel(unit)
        lbl_unit.setStyleSheet("font-size: 13px; color: #4a5568; padding-top: 8px;")
        row_val.addWidget(val)
        row_val.addWidget(lbl_unit)
        row_val.addStretch()

        lay.addWidget(lbl_title)
        lay.addLayout(row_val)
        grid.addWidget(cell, 0, col)
        return val

    def _set_dot(self, state: str):
        """state: 'on' | 'off' | 'disabled'"""
        colors = {"on": self._DOT_ON, "off": self._DOT_OFF, "disabled": self._DOT_DISABLED}
        color = colors.get(state, self._DOT_OFF)
        self.dot.setStyleSheet(f"background-color: {color}; border-radius: 5px;")


# ── XY-MD02 card ─────────────────────────────────────────────────────────────

class _SensorCard(_CardBase):
    """Single XY-MD02 temperature + humidity display card."""

    def __init__(self, sensor_id: str, meta: dict, parent=None):
        super().__init__(sensor_id, parent)
        self._set_dot("off")

        # ── Header ────────────────────────────────────────────────────────
        header = QHBoxLayout()
        header.setSpacing(8)
        lbl_name = QLabel(meta["label"])
        lbl_name.setStyleSheet("font-size: 13px; font-weight: bold; color: #1a2332;")
        lbl_port = QLabel(f"{meta['port']}  ·  slave {meta['slave']}")
        lbl_port.setStyleSheet("font-size: 11px; color: #8896a4;")
        header.addWidget(self.dot)
        header.addWidget(lbl_name)
        header.addStretch()
        header.addWidget(lbl_port)
        self._root.addLayout(header)

        # ── Readings grid ─────────────────────────────────────────────────
        grid = QGridLayout()
        grid.setSpacing(8)
        self.val_temp     = self._make_value_cell("TEMPERATURE", "—", "°C",  grid, 0)
        self.val_humidity = self._make_value_cell("HUMIDITY",    "—", "%RH", grid, 1)
        self._root.addLayout(grid)

        self._root.addWidget(self.lbl_updated)

    def update_reading(self, temp: float, humidity: float):
        self._set_dot("on")
        self.val_temp.setText(f"{temp:.1f}")
        self.val_humidity.setText(f"{humidity:.1f}")
        self.lbl_updated.setText(
            f"Last update: {datetime.datetime.now().strftime('%H:%M:%S')}"
        )

    def mark_offline(self, msg: str = ""):
        self._set_dot("off")
        self.val_temp.setText("ERR")
        self.val_humidity.setText("ERR")
        suffix = f"  —  {msg}" if msg else ""
        self.lbl_updated.setText(f"Offline{suffix}")


# ── Thermocouple card ─────────────────────────────────────────────────────────

class _ThermocoupleCard(_CardBase):
    """
    Single thermocouple channel display card.

    If enabled=False the card is shown in a 'not connected' placeholder state
    and no worker is started for it.
    """

    def __init__(self, sensor_id: str, meta: dict, parent=None):
        super().__init__(sensor_id, parent)
        self._enabled = meta["enabled"]

        dot_state = "off" if self._enabled else "disabled"
        self._set_dot(dot_state)

        # ── Header ────────────────────────────────────────────────────────
        header = QHBoxLayout()
        header.setSpacing(8)

        lbl_name = QLabel(meta["label"])
        lbl_name.setStyleSheet("font-size: 13px; font-weight: bold; color: #1a2332;")

        if self._enabled:
            port_text = f"{meta['port']}  ·  {meta['baudrate']} baud"
        else:
            port_text = "not connected"
        lbl_port = QLabel(port_text)
        lbl_port.setStyleSheet("font-size: 11px; color: #8896a4;")

        header.addWidget(self.dot)
        header.addWidget(lbl_name)
        header.addStretch()
        header.addWidget(lbl_port)
        self._root.addLayout(header)

        # ── Reading cell ──────────────────────────────────────────────────
        grid = QGridLayout()
        grid.setSpacing(8)
        init_val = "—" if self._enabled else "N/A"
        self.val_temp = self._make_value_cell("TEMPERATURE", init_val, "°C", grid, 0)
        self._root.addLayout(grid)

        if not self._enabled:
            placeholder = QLabel("CONNECT WHEN HARDWARE ARRIVES")
            placeholder.setStyleSheet(
                "font-size: 10px; color: #8896a4; font-style: italic;"
            )
            self._root.addWidget(placeholder)
        else:
            self._root.addWidget(self.lbl_updated)

    def update_reading(self, temp: float):
        if not self._enabled:
            return
        self._set_dot("on")
        self.val_temp.setText(f"{temp:.1f}")
        self.lbl_updated.setText(
            f"Last update: {datetime.datetime.now().strftime('%H:%M:%S')}"
        )

    def mark_offline(self, msg: str = ""):
        if not self._enabled:
            return
        self._set_dot("off")
        self.val_temp.setText("ERR")
        suffix = f"  —  {msg}" if msg else ""
        self.lbl_updated.setText(f"Offline{suffix}")


# ── Section header label ──────────────────────────────────────────────────────

def _section_label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet(
        "font-size: 11px; font-weight: bold; color: #4a5568; "
        "text-transform: uppercase; letter-spacing: 1px;"
    )
    return lbl


# ── Page ──────────────────────────────────────────────────────────────────────

class EnvironmentPage(QWidget):
    """
    Engineer hub page: two groups of sensor cards.

    Group 1 — XY-MD02 Modbus RTU sensors (temp + humidity)
    Group 2 — STM32 thermocouple sensors  (temp only)
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(20)

        # ── Info line ─────────────────────────────────────────────────────
        info = QLabel(
            "Live readings from all environmental sensors. "
            "Add XY-MD02 sensors to SENSOR_REGISTRY and thermocouple channels "
            "to TC_SENSORS in constants.py."
        )
        info.setStyleSheet("font-size: 11px; color: #4a5568; font-style: italic;")
        root.addWidget(info)

        # ── Group 1: XY-MD02 ──────────────────────────────────────────────
        root.addWidget(_section_label("Ambient Sensors — XY-MD02 (Temperature & Humidity)"))

        env_grid_widget = QWidget()
        self._env_grid = QGridLayout(env_grid_widget)
        self._env_grid.setSpacing(16)
        self._env_grid.setContentsMargins(0, 0, 0, 0)

        self._env_cards: dict[str, _SensorCard] = {}
        for i, (sid, meta) in enumerate(SENSOR_REGISTRY.items()):
            card = _SensorCard(sid, meta)
            row, col = divmod(i, 2)
            self._env_grid.addWidget(card, row, col)
            self._env_cards[sid] = card

        root.addWidget(env_grid_widget)

        # ── Group 2: Thermocouples ─────────────────────────────────────────
        root.addWidget(_section_label("Thermocouple Sensors — STM32 USB-CDC (Temperature)"))

        tc_grid_widget = QWidget()
        self._tc_grid = QGridLayout(tc_grid_widget)
        self._tc_grid.setSpacing(16)
        self._tc_grid.setContentsMargins(0, 0, 0, 0)

        self._tc_cards: dict[str, _ThermocoupleCard] = {}
        for i, (sid, meta) in enumerate(TC_REGISTRY.items()):
            card = _ThermocoupleCard(sid, meta)
            row, col = divmod(i, 2)
            self._tc_grid.addWidget(card, row, col)
            self._tc_cards[sid] = card

        root.addWidget(tc_grid_widget)
        root.addStretch()

    # ── XY-MD02 slots ────────────────────────────────────────────────────

    @Slot(str, float, float)
    def on_env_updated(self, sensor_id: str, temp: float, humidity: float):
        if sensor_id in self._env_cards:
            self._env_cards[sensor_id].update_reading(temp, humidity)

    @Slot(str, str)
    def on_env_error(self, sensor_id: str, msg: str):
        if sensor_id in self._env_cards:
            self._env_cards[sensor_id].mark_offline(msg)

    # ── Thermocouple slots ───────────────────────────────────────────────

    @Slot(str, float)
    def on_tc_updated(self, sensor_id: str, temp: float):
        if sensor_id in self._tc_cards:
            self._tc_cards[sensor_id].update_reading(temp)

    @Slot(str, str)
    def on_tc_error(self, sensor_id: str, msg: str):
        if sensor_id in self._tc_cards:
            self._tc_cards[sensor_id].mark_offline(msg)