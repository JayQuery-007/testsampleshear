"""
gui/pages/engineer_page.py  —  Engineer viewport shell.

Navigation (sidebar):
    0  Dashboard        — sheet history table, stat tiles, alert status
    1  Acquisition
    2  Calibration
    3  Processing
    4  Defect Analysis
    5  Reports
    6  Configuration
    7  Environment
    8  Alerts

Wire-up calls from main_window after construction:
    engineer_page.attach_alert_manager(alert_manager)
    engineer_page.attach_sheet_store(sheet_store)     ← NEW

Signal names preserved exactly from original:
    exit_engineer_mode, start_clicked, stop_clicked
"""

from PySide6.QtCore import Signal, Slot, Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QButtonGroup, QStackedWidget, QFrame,
)

from config.constants import ENGINEER_PAGES
from gui.pages.engineer.dashboard_page import DashboardPage
from gui.pages.engineer.acquisition_page import AcquisitionPage
from gui.pages.engineer.calibration_page import CalibrationPage
from gui.pages.engineer.processing_page import ProcessingPage
from gui.pages.engineer.defect_page import DefectPage
from gui.pages.engineer.reports_page import ReportsPage
from gui.pages.engineer.configuration_page import ConfigurationPage
from gui.pages.engineer.environment_page import EnvironmentPage
from gui.pages.engineer.alerts_page import AlertsPage
from gui.pages.engineer.demo_page import DemoPage
from services.alert_manager import AlertManager


# Indices for the appended pages
_ENV_IDX    = len(ENGINEER_PAGES)       # 7
_ALERTS_IDX = len(ENGINEER_PAGES) + 1  # 8
_DEMO_IDX   = len(ENGINEER_PAGES) + 2  # 9

_EXTRA_PAGES = {
    _ENV_IDX: (
        "Environment",
        "Live temperature and humidity from all peripheral sensors.",
    ),
    _ALERTS_IDX: (
        "Alerts",
        "Active alarms across environment, thickness, length, tilt, and hardware.",
    ),
    _DEMO_IDX: (
        "Demo",
        "Upload a CAD (STEP) reference profile and compare it against a live "
        "laser scan, stitched into 3D.",
    ),
}


class EngineerPage(QWidget):
    # Signal names match the original exactly so main_window wiring is unchanged
    exit_engineer_mode = Signal()
    start_clicked      = Signal()
    stop_clicked       = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)

        master_split = QHBoxLayout(self)
        master_split.setContentsMargins(0, 0, 0, 0)
        master_split.setSpacing(0)

        # ── Sidebar ───────────────────────────────────────────────────────
        sidebar = QWidget()
        sidebar.setObjectName("SidebarFrame")
        sidebar.setFixedWidth(240)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(12, 16, 12, 16)
        sidebar_layout.setSpacing(4)

        brand_block = QFrame()
        brand_block.setObjectName("SidebarBrandBlock")
        brand_layout = QVBoxLayout(brand_block)
        brand_layout.setContentsMargins(12, 12, 12, 12)
        brand_layout.setSpacing(2)

        lbl_title = QLabel("Engineer Workstation")
        lbl_title.setStyleSheet(
            "color: #ffffff; font-size: 14px; font-weight: bold; letter-spacing: 0.5px;"
        )
        lbl_subtitle = QLabel("Inspection control and quality analysis")
        lbl_subtitle.setStyleSheet("color: #8b949e; font-size: 11px;")
        lbl_subtitle.setWordWrap(True)

        brand_layout.addWidget(lbl_title)
        brand_layout.addWidget(lbl_subtitle)
        sidebar_layout.addWidget(brand_block)
        sidebar_layout.addSpacing(14)

        # Build nav list: core pages then Environment + Alerts
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)

        nav_labels = [name for _, (name, _) in sorted(ENGINEER_PAGES.items())]
        nav_labels.append("Environment")
        nav_labels.append("Alerts")
        nav_labels.append("Demo")

        for idx, name in enumerate(nav_labels):
            btn = QPushButton(name)
            btn.setProperty("class", "SidebarNavButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setMinimumHeight(38)
            if idx == 0:
                btn.setChecked(True)
            sidebar_layout.addWidget(btn)
            sidebar_layout.addSpacing(2)
            self.nav_group.addButton(btn, idx)

        self.nav_group.idClicked.connect(self._switch_page)
        sidebar_layout.addStretch()

        btn_logout = QPushButton("Return to Operator View")
        btn_logout.setProperty("class", "OperatorReturnButton")
        btn_logout.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_logout.clicked.connect(self.exit_engineer_mode.emit)
        sidebar_layout.addWidget(btn_logout)

        master_split.addWidget(sidebar)

        # ── Workspace ─────────────────────────────────────────────────────
        right_workspace = QWidget()
        workspace_layout = QVBoxLayout(right_workspace)
        workspace_layout.setContentsMargins(16, 16, 16, 16)
        workspace_layout.setSpacing(14)

        header_box = QFrame()
        header_box.setObjectName("WorkspaceHeaderCard")
        header_layout = QHBoxLayout(header_box)
        header_layout.setContentsMargins(16, 12, 16, 12)

        self.workspace_title = QLabel("Dashboard")
        self.workspace_title.setStyleSheet("font-size: 18px; font-weight: bold;")
        self.workspace_subtitle = QLabel(
            "Thickness profile, process capability, and alarm overview."
        )
        self.workspace_subtitle.setStyleSheet("font-size: 12px; color: #6e7681;")

        header_col = QVBoxLayout()
        header_col.setContentsMargins(0, 0, 0, 0)
        header_col.setSpacing(2)
        header_col.addWidget(self.workspace_title)
        header_col.addWidget(self.workspace_subtitle)
        header_layout.addLayout(header_col)
        header_layout.addStretch()
        workspace_layout.addWidget(header_box)

        # ── Page stack ────────────────────────────────────────────────────
        self.engineer_stack = QStackedWidget()

        self.dashboard_page     = DashboardPage()
        self.acquisition_page   = AcquisitionPage()
        self.calibration_page   = CalibrationPage()
        self.processing_page    = ProcessingPage()
        self.defect_page        = DefectPage()
        self.reports_page       = ReportsPage(defect_page=self.defect_page)
        self.configuration_page = ConfigurationPage()
        self.environment_page   = EnvironmentPage()
        self.alerts_page        = AlertsPage()
        self.demo_page          = DemoPage()

        self.acquisition_page.start_clicked.connect(self.start_clicked.emit)
        self.acquisition_page.stop_clicked.connect(self.stop_clicked.emit)
        self.demo_page.start_clicked.connect(self.start_clicked.emit)
        self.demo_page.stop_clicked.connect(self.stop_clicked.emit)

        _page_map = {
            0: self.dashboard_page,
            1: self.acquisition_page,
            2: self.calibration_page,
            3: self.processing_page,
            4: self.defect_page,
            5: self.reports_page,
            6: self.configuration_page,
        }
        for idx in sorted(ENGINEER_PAGES.keys()):
            page = _page_map.get(idx)
            if page is None:
                name, subtitle = ENGINEER_PAGES[idx]
                page = QLabel(f"[{name}]\n\n{subtitle}")
                page.setStyleSheet("color: #6e7681; font-size: 14px; padding: 40px;")
            self.engineer_stack.addWidget(page)   # indices 0-6

        self.engineer_stack.addWidget(self.environment_page)  # index 7
        self.engineer_stack.addWidget(self.alerts_page)       # index 8
        self.engineer_stack.addWidget(self.demo_page)         # index 9

        workspace_layout.addWidget(self.engineer_stack)
        master_split.addWidget(right_workspace)

    # ── Alert manager wiring ──────────────────────────────────────────────

    def attach_alert_manager(self, manager: AlertManager):
        self.dashboard_page.attach_alert_manager(manager)
        self.alerts_page.attach_alert_manager(manager)

    # ── Sheet store wiring (NEW) ──────────────────────────────────────────

    def attach_sheet_store(self, store):
        """Forward the SheetStore to DashboardPage for the history table."""
        self.dashboard_page.attach_sheet_store(store)

    # ── Live data fan-out ─────────────────────────────────────────────────

    @Slot(float, float, bool, list, list, list, list, list, list, float)
    def on_metrics_updated(self, thickness, length, quality_pass,
                           xt, zt, xb, zb, zt_display, sections, sheet_tilt_deg):
        # DashboardPage feeds from SheetStore.scan_complete, not per-profile
        self.defect_page.on_metrics_updated(
            thickness, length, quality_pass,
            xt, zt, xb, zb, zt_display, sections, sheet_tilt_deg)
        self.reports_page.on_metrics_updated(
            thickness, length, quality_pass,
            xt, zt, xb, zb, zt_display, sections, sheet_tilt_deg)
        self.demo_page.on_metrics_updated(
            thickness, length, quality_pass,
            xt, zt, xb, zb, zt_display, sections, sheet_tilt_deg)

    @Slot(list, list, list, list)
    def on_raw_profiles(self, xt, zt, xb, zb):
        self.acquisition_page.on_raw_profiles(xt, zt, xb, zb)

    @Slot(str)
    def on_connection_status(self, msg: str):
        self.acquisition_page.on_connection_status(msg)

    @Slot()
    def on_acquisition_started(self):
        self.acquisition_page.on_started()
        self.defect_page.reset()
        self.reports_page.reset()
        # Dashboard sheet history is NOT reset on Start — accumulates all session

    @Slot()
    def on_acquisition_stopped(self):
        self.acquisition_page.on_stopped()
        self.reports_page.on_session_stopped()

    # ── Environment fan-out ───────────────────────────────────────────────

    @Slot(str, float, float)
    def on_env_updated(self, sensor_id: str, temp: float, humidity: float):
        self.environment_page.on_env_updated(sensor_id, temp, humidity)

    @Slot(str, str)
    def on_env_error(self, sensor_id: str, msg: str):
        self.environment_page.on_env_error(sensor_id, msg)

    @Slot(str, float)
    def on_tc_updated(self, sensor_id: str, temp: float):
        self.environment_page.on_tc_updated(sensor_id, temp)

    @Slot(str, str)
    def on_tc_error(self, sensor_id: str, msg: str):
        self.environment_page.on_tc_error(sensor_id, msg)

    # ── Page switching ────────────────────────────────────────────────────

    @Slot(int)
    def _switch_page(self, page_index: int):
        self.engineer_stack.setCurrentIndex(page_index)
        meta = _EXTRA_PAGES.get(page_index) or ENGINEER_PAGES.get(page_index, ("Dashboard", ""))
        self.workspace_title.setText(meta[0])
        self.workspace_subtitle.setText(meta[1])