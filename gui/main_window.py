"""
gui/main_window.py  —  Main application window (DimensionWorkstation).

Alert system integration:
  - AlertManager is instantiated once here and shared to both views.
  - NO right-side drawer.  NO topbar badge.
  - Alerts appear inline: operator metrics panel + engineer dashboard + alerts page.
"""

from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QStackedWidget, QDialog,
)

from config.constants import (
    WINDOW_TITLE, WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT,
)
from gui.widgets.topbar import TopBar
from gui.pages.operator_page import OperatorPage
from gui.pages.engineer_page import EngineerPage
from gui.dialogs.login_dialog import LoginDialog
from services.acquisition import LiveHardwareWorker
from services.environment_worker import EnvironmentWorker
from services.alert_manager import AlertManager

# Each entry: (sensor_id, port, slave_address)
ENV_SENSORS = [
    ("ENV_1", "COM7", 1),
    ("ENV_2", "COM8", 1),
]


class DimensionWorkstation(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.setMinimumSize(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT)

        self.current_mode = "operator"
        self.inspection_running = False
        self.hardware_thread = None
        self.env_threads: list[EnvironmentWorker] = []

        # Central alert bus — no thread, just a QObject
        self.alert_manager = AlertManager(self)

        self._init_ui()
        self._start_environment_monitors()

    def _init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)

        master_layout = QVBoxLayout(central)
        master_layout.setContentsMargins(0, 0, 0, 0)
        master_layout.setSpacing(0)

        self.topbar = TopBar()
        master_layout.addWidget(self.topbar)

        self.view_stack = QStackedWidget()

        # Operator page
        self.operator_page = OperatorPage()
        self.operator_page.start_clicked.connect(self.start_inspection)
        self.operator_page.stop_clicked.connect(self.stop_inspection)
        self.operator_page.engineer_login_clicked.connect(self.launch_login_modal)
        self.view_stack.addWidget(self.operator_page)

        # Engineer page
        self.engineer_page = EngineerPage()
        self.engineer_page.exit_engineer_mode.connect(self.exit_engineer_mode)
        self.engineer_page.start_clicked.connect(self.start_inspection)
        self.engineer_page.stop_clicked.connect(self.stop_inspection)
        self.view_stack.addWidget(self.engineer_page)

        master_layout.addWidget(self.view_stack)

        # Forward the shared AlertManager into the embedded alert lists
        self.operator_page.attach_alert_manager(self.alert_manager)
        self.engineer_page.attach_alert_manager(self.alert_manager)

    # ── Environment monitors (always-on) ─────────────────────────────────

    def _start_environment_monitors(self):
        for sensor_id, port, slave in ENV_SENSORS:
            worker = EnvironmentWorker(
                sensor_id=sensor_id, port=port, slave_address=slave
            )
            # Topbar compact nodes
            worker.env_updated.connect(self.topbar.set_env)
            worker.env_error.connect(self.topbar.set_env_error)
            # Engineer environment page
            worker.env_updated.connect(self.engineer_page.on_env_updated)
            worker.env_error.connect(self.engineer_page.on_env_error)
            # Alert manager — environment threshold checks
            worker.env_updated.connect(self.alert_manager.check_env)
            worker.env_error.connect(self.alert_manager.check_env_error)

            worker.start()
            self.env_threads.append(worker)

    # ── Inspection control ────────────────────────────────────────────────

    @Slot()
    def start_inspection(self):
        if self.inspection_running:
            return
        self.inspection_running = True
        self.topbar.top_machine_status.setText("CONNECTING...")
        self.operator_page._on_clear()
        self.engineer_page.on_acquisition_started()

        self.hardware_thread = LiveHardwareWorker()
        self.hardware_thread.connection_status.connect(self._on_connection_status)
        self.hardware_thread.connection_status.connect(self.engineer_page.on_connection_status)
        self.hardware_thread.metrics_updated.connect(self.operator_page.on_metrics_updated)
        self.hardware_thread.metrics_updated.connect(self.engineer_page.on_metrics_updated)
        self.hardware_thread.raw_profiles_updated.connect(self.engineer_page.on_raw_profiles)
        # Alert manager — metrology threshold checks
        self.hardware_thread.metrics_updated.connect(self.alert_manager.check_metrics)
        self.hardware_thread.connection_status.connect(self.alert_manager.check_hw_status)

        self.hardware_thread.start()

    @Slot()
    def stop_inspection(self):
        self.inspection_running = False
        if self.hardware_thread is not None and self.hardware_thread.isRunning():
            self.hardware_thread.keep_running = False
            self.hardware_thread.wait()
        self.topbar.top_machine_status.setText("STOPPED")
        self.engineer_page.on_acquisition_stopped()

    @Slot(str)
    def _on_connection_status(self, msg: str):
        self.topbar.set_hardware_status(msg)

    # ── Mode switching ────────────────────────────────────────────────────

    @Slot()
    def launch_login_modal(self):
        modal = LoginDialog(self)
        if modal.exec() == QDialog.DialogCode.Accepted:
            self.current_mode = "engineer"
            self.topbar.set_mode("engineer")
            self.view_stack.setCurrentIndex(1)

    @Slot()
    def exit_engineer_mode(self):
        self.current_mode = "operator"
        self.topbar.set_mode("operator")
        self.view_stack.setCurrentIndex(0)

    # ── Window close ──────────────────────────────────────────────────────

    def closeEvent(self, event):
        if self.hardware_thread is not None and self.hardware_thread.isRunning():
            self.hardware_thread.keep_running = False
            self.hardware_thread.wait(2000)
        for worker in self.env_threads:
            if worker.isRunning():
                worker.keep_running = False
                worker.wait(2000)
        event.accept()