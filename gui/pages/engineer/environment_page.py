"""
gui/pages/engineer/environment_page.py — Environmental sensors monitor page.

Displays a card per sensor with:
  - Status dot (green = online, red = offline)
  - Live temperature and humidity readings
  - Last-updated timestamp
  - Sensor config label (port, slave address)

Slot:
    on_env_updated(sensor_id, temp, humidity) : route live data to correct card
    on_env_error(sensor_id, msg)              : mark sensor offline
"""

import datetime
from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QFrame,
)


# ── Sensor registry ───────────────────────────────────────────────────────────
# Add / remove entries here as sensors are commissioned.
# Format: sensor_id -> {"label": str, "port": str, "slave": int}
SENSOR_REGISTRY = {
    "ENV_1": {"label": "Machine Area – Sensor 1", "port": "COM7", "slave": 1},
    "ENV_2": {"label": "Machine Area – Sensor 2", "port": "COM8", "slave": 1},
}


class _SensorCard(QFrame):
    """Single sensor display card."""

    def __init__(self, sensor_id: str, meta: dict, parent=None):
        super().__init__(parent)
        self.sensor_id = sensor_id
        self.setObjectName("WorkspaceHeaderCard")
        self.setMinimumWidth(300)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        # ── Header row (dot + label + port info) ─────────────────────────
        header = QHBoxLayout()
        header.setSpacing(8)

        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        self._set_dot(False)

        lbl_name = QLabel(meta["label"])
        lbl_name.setStyleSheet("font-size: 13px; font-weight: bold; color: #1a2332;")

        lbl_port = QLabel(f"{meta['port']}  ·  slave {meta['slave']}")
        lbl_port.setStyleSheet("font-size: 11px; color: #8896a4;")

        header.addWidget(self.dot)
        header.addWidget(lbl_name)
        header.addStretch()
        header.addWidget(lbl_port)
        root.addLayout(header)

        # ── Readings grid ─────────────────────────────────────────────────
        grid = QGridLayout()
        grid.setSpacing(8)

        self.val_temp     = self._make_value_cell("TEMPERATURE", "—", "°C",  grid, 0)
        self.val_humidity = self._make_value_cell("HUMIDITY",    "—", "%RH", grid, 1)

        root.addLayout(grid)

        # ── Last updated ──────────────────────────────────────────────────
        self.lbl_updated = QLabel("Last update: —")
        self.lbl_updated.setStyleSheet("font-size: 10px; color: #8896a4;")
        root.addWidget(self.lbl_updated)

    # ── Helpers ───────────────────────────────────────────────────────────

    def _make_value_cell(self, title, init_val, unit, grid, col):
        """Add a titled value+unit cell to the grid, return the value label."""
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

    def _set_dot(self, online: bool):
        color = "#2da44e" if online else "#cf222e"
        self.dot.setStyleSheet(
            f"background-color: {color}; border-radius: 5px;"
        )

    # ── Public update API ─────────────────────────────────────────────────

    def update_reading(self, temp: float, humidity: float):
        self._set_dot(True)
        self.val_temp.setText(f"{temp:.1f}")
        self.val_humidity.setText(f"{humidity:.1f}")
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        self.lbl_updated.setText(f"Last update: {ts}")

    def mark_offline(self, msg: str = ""):
        self._set_dot(False)
        self.val_temp.setText("ERR")
        self.val_humidity.setText("ERR")
        suffix = f"  —  {msg}" if msg else ""
        self.lbl_updated.setText(f"Offline{suffix}")


# ── Page ──────────────────────────────────────────────────────────────────────

class EnvironmentPage(QWidget):
    """
    Engineer hub page: grid of sensor cards, one per entry in SENSOR_REGISTRY.
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(16)

        # Info line
        info = QLabel(
            "Live readings from all environmental sensors. "
            "Add sensors to SENSOR_REGISTRY in environment_page.py."
        )
        info.setStyleSheet("font-size: 11px; color: #4a5568; font-style: italic;")
        root.addWidget(info)

        # Card grid (2 columns)
        grid_widget = QWidget()
        self._grid = QGridLayout(grid_widget)
        self._grid.setSpacing(16)
        self._grid.setContentsMargins(0, 0, 0, 0)

        self._cards: dict[str, _SensorCard] = {}
        for i, (sid, meta) in enumerate(SENSOR_REGISTRY.items()):
            card = _SensorCard(sid, meta)
            row, col = divmod(i, 2)
            self._grid.addWidget(card, row, col)
            self._cards[sid] = card

        root.addWidget(grid_widget)
        root.addStretch()

    # ── Slots ─────────────────────────────────────────────────────────────

    @Slot(str, float, float)
    def on_env_updated(self, sensor_id: str, temp: float, humidity: float):
        if sensor_id in self._cards:
            self._cards[sensor_id].update_reading(temp, humidity)

    @Slot(str, str)
    def on_env_error(self, sensor_id: str, msg: str):
        if sensor_id in self._cards:
            self._cards[sensor_id].mark_offline(msg)