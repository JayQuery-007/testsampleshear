"""
gui/pages/engineer/acquisition_page.py — Sensor connectivity & live capture control.

Timing/robustness constants live on the Processing tab and sensor
IPs/paths on Configuration — this page focuses on live connection status
and start/stop control, plus a live read-only summary of the values
currently in effect.
"""

from PySide6.QtCore import Signal, Slot
from PySide6.QtWidgets import QLabel, QPushButton, QHBoxLayout, QWidget

from gui.pages.engineer._base import ConfigPageBase
from config.runtime_config import config_store


class AcquisitionPage(ConfigPageBase):
    start_clicked = Signal()
    stop_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)

        # ── Status + controls ────────────────────────────────────────────
        status_box = QWidget()
        status_layout = QHBoxLayout(status_box)
        status_layout.setContentsMargins(0, 0, 0, 0)

        self.status_label = QLabel("STOPPED")
        self.status_label.setStyleSheet("font-size: 16px; font-weight: bold; padding: 6px 4px;")
        status_layout.addWidget(self.status_label, stretch=1)

        self.btn_start = QPushButton("Start Acquisition")
        self.btn_start.clicked.connect(self.start_clicked.emit)
        status_layout.addWidget(self.btn_start)

        self.btn_stop = QPushButton("Stop Acquisition")
        self.btn_stop.clicked.connect(self.stop_clicked.emit)
        status_layout.addWidget(self.btn_stop)

        self.add_widget(status_box)

        self.profile_count_label = QLabel("Profiles received this session: 0")
        self.profile_count_label.setStyleSheet("color: #6e7681; font-size: 12px; padding: 0 4px;")
        self.add_widget(self.profile_count_label)
        self._profile_count = 0

        # ── Live summary of current acquisition config ──────────────────
        f = self.add_section(
            "Current Acquisition Configuration",
            "Read-only summary — edit sensor addresses on Configuration, "
            "timing/robustness on Processing.",
        )
        self._rows = {}
        for label, key in [
            ("Top sensor IP", "SENSOR_TOP_IP"),
            ("Bottom sensor IP", "SENSOR_BOT_IP"),
            ("Frame timeout", "SCANNER_FRAME_TIMEOUT_S"),
            ("Max consecutive failures", "MAX_CONSECUTIVE_FAILURES"),
            ("Loop sleep (ms)", "LOOP_SLEEP_MS"),
            ("Idle timeout (s)", "IDLE_TIMEOUT_S"),
        ]:
            value_label = QLabel(str(config_store.get(key)))
            f.addRow(label, value_label)
            self._rows[key] = value_label

        config_store.changed.connect(self._on_config_changed)
        self.add_stretch()

    def _on_config_changed(self, name, value):
        if name in self._rows:
            self._rows[name].setText(str(value))

    # ── Live status wiring (connected by main_window) ───────────────────
    @Slot(str)
    def on_connection_status(self, msg: str):
        self.status_label.setText(msg)

    @Slot()
    def on_started(self):
        self._profile_count = 0
        self._refresh_profile_count()

    @Slot()
    def on_stopped(self):
        self.status_label.setText("STOPPED")

    @Slot(list, list, list, list)
    def on_raw_profiles(self, xt, zt, xb, zb):
        self._profile_count += 1
        self._refresh_profile_count()

    def _refresh_profile_count(self):
        self.profile_count_label.setText(f"Profiles received this session: {self._profile_count}")