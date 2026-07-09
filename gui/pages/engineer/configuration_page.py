"""
gui/pages/engineer/configuration_page.py — Sensor/encoder/GUI configuration.

Edits take effect immediately via ConfigStore (config/constants.py is
rewritten on every change) and are picked up live by any already-running
acquisition worker. IP/parameter-file/window changes apply on the next
Start/relaunch since they're read once at connection/window-creation time.
"""

from PySide6.QtWidgets import QLabel

from gui.pages.engineer._base import ConfigPageBase
from config.runtime_config import config_store


class ConfigurationPage(ConfigPageBase):
    def __init__(self, parent=None):
        super().__init__(parent)

        note = QLabel(
            "Changes save to config/constants.py immediately. Sensor IP/parameter-file "
            "and window settings apply the next time acquisition is (re)started."
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: #6e7681; font-size: 11px; padding: 2px 4px;")
        self.add_widget(note)

        # ── Sensor network ───────────────────────────────────────────────
        f = self.add_section(
            "Sensor Network",
            "Ethernet addresses of the top/bottom scanCONTROL sensors.",
        )
        self.bind_text(f, "Top sensor IP", "SENSOR_TOP_IP")
        self.bind_text(f, "Bottom sensor IP", "SENSOR_BOT_IP")
        self.bind_text(f, "Top parameter file", "SENSOR_PARAM_TOP")
        self.bind_text(f, "Bottom parameter file", "SENSOR_PARAM_BOT")

        # ── Encoder ──────────────────────────────────────────────────────
        f = self.add_section(
            "Encoder Configuration",
            "Update after an encoder upgrade or recalibration.",
        )
        self.bind_int(f, "Pulses per revolution (PPR)", "ENCODER_PPR", minimum=1, maximum=100_000)
        self.bind_int(f, "Quadrature factor", "ENCODER_QUADRATURE_FACTOR", minimum=1, maximum=8)
        self._counts_label = QLabel()
        self._refresh_counts_label()
        f.addRow("Counts per revolution (derived)", self._counts_label)
        config_store.changed.connect(self._on_config_changed)

        self.bind_double(
            f, "mm per encoder count", "MM_PER_COUNT",
            minimum=0.0, maximum=1000.0, decimals=6, step=0.001,
        )
        self.bind_double(
            f, "mm per profile", "MM_PER_PROFILE",
            minimum=0.0, maximum=1000.0, decimals=6, step=0.001,
        )

        # ── Storage / style ──────────────────────────────────────────────
        f = self.add_section("Application", "Window and style settings (apply on restart).")
        self.bind_text(f, "Window title", "WINDOW_TITLE")
        self.bind_int(f, "Window min width (px)", "WINDOW_MIN_WIDTH", minimum=640, maximum=7680)
        self.bind_int(f, "Window min height (px)", "WINDOW_MIN_HEIGHT", minimum=480, maximum=4320)
        self.bind_int(f, "Clock update interval (ms)", "CLOCK_UPDATE_MS", minimum=100, maximum=60_000)
        self.bind_text(f, "Style sheet (.qss) path", "STYLE_QSS_PATH")

        # ── Authentication ───────────────────────────────────────────────
        f = self.add_section("Engineer Authentication", "Credentials for the engineer-mode login dialog.")
        self.bind_text(f, "Username", "ENGINEER_USERNAME")
        self.bind_text(f, "Password", "ENGINEER_PASSWORD")

        # ── Environment sensor ───────────────────────────────────────────
        f = self.add_section("Environment Sensor (XY-MD02)", "RS-485 temperature/humidity probe.")
        self.bind_text(f, "Serial port", "ENV_SENSOR_PORT")
        self.bind_int(f, "Baud rate", "ENV_SENSOR_BAUDRATE", minimum=300, maximum=921_600)
        self.bind_int(f, "Slave address", "ENV_SENSOR_SLAVE_ADDR", minimum=1, maximum=247)
        self.bind_int(f, "Function code", "ENV_SENSOR_FUNC_CODE", minimum=1, maximum=127)
        self.bind_int(f, "Temperature register", "ENV_SENSOR_TEMP_REG", minimum=0, maximum=65_535)
        self.bind_int(f, "Humidity register", "ENV_SENSOR_HUM_REG", minimum=0, maximum=65_535)
        self.bind_double(f, "Scale factor", "ENV_SENSOR_SCALE", minimum=0.001, maximum=100_000.0, decimals=2)

        self.add_stretch()

    def _refresh_counts_label(self):
        self._counts_label.setText(f"{config_store.get('ENCODER_COUNTS_PER_REV')}")

    def _on_config_changed(self, name, value):
        if name == "ENCODER_COUNTS_PER_REV":
            self._refresh_counts_label()