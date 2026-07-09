"""
gui/pages/engineer/alerts_page.py  —  Engineer hub Alerts page.

Full-width alert monitor for engineer mode.  Wraps AlertListView (compact=False)
with an "Acknowledge All" header and live count summary.  Replaces the old
right-side slide-out drawer in engineer mode.

Wire-up (in engineer_page.py):
    self.alerts_page = AlertsPage()
    ...
    # from main_window, after AlertManager is created:
    engineer_page.attach_alert_manager(alert_manager)
"""

from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel

from gui.widgets.alert_list_view import AlertListView
from services.alert_manager import AlertManager


class AlertsPage(QWidget):
    """Engineer hub page: live active-alert monitor with acknowledge control."""

    def __init__(self, parent=None):
        super().__init__(parent)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(14)

        info = QLabel(
            "Live active alerts across environment, thickness, length, tilt, "
            "and hardware. Thresholds are configurable in constants.py (ALERT_*)."
        )
        info.setStyleSheet("font-size: 11px; color: #4a5568; font-style: italic;")
        info.setWordWrap(True)
        root.addWidget(info)

        # Full-width list with ACK-all header + count summary
        self.alert_list = AlertListView(compact=False, show_ack=True)
        root.addWidget(self.alert_list, stretch=1)

    def attach_alert_manager(self, manager: AlertManager):
        """Forward the shared AlertManager into the embedded list."""
        self.alert_list.attach_manager(manager)