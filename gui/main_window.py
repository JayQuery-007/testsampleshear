"""
gui/main_window.py  —  Main application window (DimensionWorkstation).

Sheet counter integration:
  - SheetStore is instantiated once here as the single source of truth for
    per-sheet records and the running counter.
  - LiveHardwareWorker.scan_complete → SheetStore.on_scan_complete
  - LiveHardwareWorker.metrics_updated → SheetStore.on_metrics_updated  (tilt cache)
  - SheetStore.sheet_added  → DashboardPage, MetricsPanel (operator), TopBar
  - SheetStore.sheet_count_changed → topbar.set_sheet_count
  - SheetStore.sheet_cleared → DashboardPage, MetricsPanel

Alert system:
  - AlertManager is instantiated once here and shared to both views.
  - Alerts appear inline: operator metrics panel + engineer dashboard + alerts page.
"""

from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QStackedWidget, QDialog,
)

from config.constants import (
    WINDOW_TITLE, WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT,
    TC_SENSORS, TC_MODBUS_PORT, TC_MODBUS_SLAVE_ID, TC_MODBUS_BAUDRATE,
)
from gui.widgets.topbar import TopBar
from gui.pages.operator_page import OperatorPage
from gui.pages.engineer_page import EngineerPage
from gui.dialogs.login_dialog import LoginDialog
from services.acquisition import LiveHardwareWorker
from services.environment_worker import EnvironmentWorker, ModbusThermocoupleWorker
from services.alert_manager import AlertManager
from services.sheet_store import SheetStore

# Each entry: (sensor_id, port, slave_address)
# Remove any sensor that is not physically connected to avoid port conflicts.
ENV_SENSORS = [
    ("ENV_1", "COM11", 1),
    ("ENV_2", "COM8",  1),
]


class DimensionWorkstation(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.setMinimumSize(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT)

        self.current_mode = "operator"
        self.inspection_running = False
        self.hardware_thread = None
        self.env_threads: list[EnvironmentWorker | ThermocoupleWorker] = []

        # Central alert bus — no thread, just a QObject
        self.alert_manager = AlertManager(self)

        # Central sheet record store — session-persistent counter
        self.sheet_store = SheetStore(self)

        self._init_ui()
        self._wire_sheet_store()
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
        master_layout.addWidget(self.view_stack, stretch=1)

        # ── Operator page ────────────────────────────────────────────────
        self.operator_page = OperatorPage()
        self.operator_page.start_clicked.connect(self.start_inspection)
        self.operator_page.stop_clicked.connect(self.stop_inspection)
        self.operator_page.clear_clicked.connect(self._on_clear_data)
        self.operator_page.engineer_login_clicked.connect(self.launch_login_modal)
        # Aug 2026: operator's committed range selection becomes the sheet's
        # officially logged average (replaces automatic edge-exclusion).
        self.operator_page.avg_region_committed.connect(
            self.sheet_store.revise_last_sheet_average
        )
        self.view_stack.addWidget(self.operator_page)

        # ── Engineer page ────────────────────────────────────────────────
        self.engineer_page = EngineerPage()
        self.engineer_page.start_clicked.connect(self.start_inspection)
        self.engineer_page.stop_clicked.connect(self.stop_inspection)
        self.engineer_page.exit_engineer_mode.connect(self.exit_engineer_mode_slot)
        self.view_stack.addWidget(self.engineer_page)

        # ── Shared alert manager → both views ────────────────────────────
        self.operator_page.attach_alert_manager(self.alert_manager)
        self.engineer_page.attach_alert_manager(self.alert_manager)

    def _wire_sheet_store(self):
        """
        Fan SheetStore signals to all GUI consumers.

        Wire-order:
          SheetStore → TopBar                       (SHEETS node in topbar)
          SheetStore → OperatorPage.MetricsPanel    (current sheet badge)
          SheetStore → EngineerPage.DashboardPage   (history table + stat tiles)

        The SheetStore itself is wired to the hardware worker inside
        start_inspection() once a worker exists.
        """
        # TopBar — SHEETS node
        self.sheet_store.sheet_count_changed.connect(self.topbar.set_sheet_count)

        # Operator page — metrics panel current-sheet badge
        self.operator_page.metrics.attach_sheet_store(self.sheet_store)

        # Engineer dashboard — history table + stat tiles (routed via engineer_page)
        self.engineer_page.attach_sheet_store(self.sheet_store)
        self.sheet_store.sheet_count_changed.connect(
            self.engineer_page.dashboard_page.on_sheet_count_changed
        )

    # ── Environment sensors ───────────────────────────────────────────────

    def _start_environment_monitors(self):
        # ── XY-MD02 Modbus RTU workers ────────────────────────────────────
        for sensor_id, port, slave_addr in ENV_SENSORS:
            try:
                worker = EnvironmentWorker(
                    port=port,
                    slave_address=slave_addr,
                    sensor_id=sensor_id,
                )
            except Exception as exc:
                print(f"[ENV] Failed to create worker for {sensor_id}: {exc}")
                continue

            worker.env_updated.connect(self.topbar.set_env)
            worker.env_error.connect(self.topbar.set_env_error)
            worker.env_updated.connect(self.engineer_page.on_env_updated)
            worker.env_error.connect(self.engineer_page.on_env_error)
            worker.env_updated.connect(self.alert_manager.check_env)
            worker.env_error.connect(self.alert_manager.check_env_error)

            worker.start()
            self.env_threads.append(worker)

        # ── Thermocouple worker (single Modbus RTU thread for all TCs) ───
        try:
            tc_worker = ModbusThermocoupleWorker(
                port=TC_MODBUS_PORT,
                slave_id=TC_MODBUS_SLAVE_ID,
                baudrate=TC_MODBUS_BAUDRATE,
                sensors=TC_SENSORS,
            )
            tc_worker.tc_updated.connect(self.engineer_page.on_tc_updated)
            tc_worker.tc_error.connect(self.engineer_page.on_tc_error)
            tc_worker.start()
            self.env_threads.append(tc_worker)
            print(f"[TC] Modbus worker started on {TC_MODBUS_PORT} "
                  f"(slave {TC_MODBUS_SLAVE_ID}, {len(TC_SENSORS)} channels)")
        except Exception as exc:
            print(f"[TC] Failed to create Modbus worker: {exc}")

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

        # ── Per-profile metrics ───────────────────────────────────────────
        self.hardware_thread.connection_status.connect(self._on_connection_status)
        self.hardware_thread.connection_status.connect(self.engineer_page.on_connection_status)
        self.hardware_thread.metrics_updated.connect(self.operator_page.on_metrics_updated)
        self.hardware_thread.metrics_updated.connect(self.engineer_page.on_metrics_updated)
        self.hardware_thread.raw_profiles_updated.connect(self.engineer_page.on_raw_profiles)

        # Alert manager — metrology threshold checks
        self.hardware_thread.metrics_updated.connect(self.alert_manager.check_metrics)
        self.hardware_thread.connection_status.connect(self.alert_manager.check_hw_status)

        # ── Engineer Acquisition page — live boundary tiles + history table ──
        self.hardware_thread.counters_updated.connect(
            self.engineer_page.acquisition_page.on_counters_updated
        )
        self.hardware_thread.metrics_updated.connect(
            self.engineer_page.acquisition_page.on_metrics_updated
        )
        self.hardware_thread.scan_complete_extended.connect(
            self.engineer_page.acquisition_page.on_scan_complete_extended
        )

        # ── Sheet store — completed-sheet record (feeds Dashboard) ────────
        self.hardware_thread.metrics_updated.connect(self.sheet_store.on_metrics_updated)
        self.hardware_thread.scan_complete.connect(self.sheet_store.on_scan_complete)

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

    # ── Clear data ────────────────────────────────────────────────────────

    @Slot()
    def _on_clear_data(self):
        """
        Clear all in-session display data.
        Sheet counter is NOT reset (survives Stop/Clear; resets on restart).
        """
        self.sheet_store.on_clear()

    # ── Mode switching ────────────────────────────────────────────────────

    @Slot()
    def launch_login_modal(self):
        modal = LoginDialog(self)
        if modal.exec() == QDialog.DialogCode.Accepted:
            self.current_mode = "engineer"
            self.topbar.set_mode("engineer")
            self.view_stack.setCurrentIndex(1)

    @Slot()
    def exit_engineer_mode_slot(self):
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