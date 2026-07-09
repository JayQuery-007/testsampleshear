"""
gui/widgets/alert_panel.py  —  Alert/alarm overlay panel for the metrology GUI.

Layout
------
The AlertPanel is a collapsible side-drawer anchored to the RIGHT edge of the
main window.  It is always on top of page content but below the topbar.

States
------
  Collapsed : only the alert-count badge is visible on the right edge.
  Expanded  : a 300px wide panel slides in showing the full alert list.

The panel auto-expands when a CRITICAL alert is raised and auto-collapses
when all alerts are cleared.

Usage
-----
    panel = AlertPanel(alert_manager, parent=central_widget)
    # panel resizes itself on parent resize events — call panel.reposition()
    # after the window geometry is final.
"""

from __future__ import annotations

import time
from typing import Dict

from PySide6.QtCore import (
    Qt, QPropertyAnimation, QEasingCurve, QRect, Slot, QTimer
)
from PySide6.QtGui import QColor, QPainter, QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QFrame, QSizePolicy,
)

from services.alert_manager import Alert, AlertManager, Severity

# ── Colour tokens (pure ASCII, no Unicode decoration) ────────────────────────
_COLOUR = {
    Severity.CRITICAL: "#cf222e",   # red
    Severity.WARNING:  "#d97706",   # amber
    Severity.INFO:     "#1d6ae5",   # blue
}
_BG_COLOUR = {
    Severity.CRITICAL: "#fff0f0",
    Severity.WARNING:  "#fffbea",
    Severity.INFO:     "#f0f5ff",
}
_PANEL_BG      = "#1e2535"
_HEADER_BG     = "#141a27"
_CARD_BORDER   = "#2d3a50"
_TEXT_PRIMARY  = "#e8edf4"
_TEXT_MUTED    = "#8896a4"
_BADGE_CRIT    = "#cf222e"
_BADGE_WARN    = "#d97706"
_BADGE_NONE    = "#2da44e"

PANEL_WIDTH    = 320
BADGE_WIDTH    = 34
ANIM_MS        = 220


class _AlertCard(QFrame):
    """Single alert row displayed inside the panel."""

    def __init__(self, alert: Alert, on_dismiss, parent=None):
        super().__init__(parent)
        self.alert = alert
        self.setObjectName("AlertCard")

        colour = _COLOUR[alert.severity]
        bg     = _BG_COLOUR[alert.severity]

        self.setStyleSheet(f"""
            QFrame#AlertCard {{
                background: {bg};
                border-left: 4px solid {colour};
                border-radius: 4px;
                margin: 2px 0px;
            }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 8, 8)
        layout.setSpacing(4)

        # Header row: severity tag + title + dismiss button
        header = QHBoxLayout()
        header.setSpacing(6)
        header.setContentsMargins(0, 0, 0, 0)

        tag = QLabel(alert.severity.value)
        tag.setFixedWidth(64)
        tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tag.setStyleSheet(f"""
            QLabel {{
                background: {colour};
                color: white;
                font-size: 9px;
                font-weight: 700;
                border-radius: 3px;
                padding: 2px 4px;
            }}
        """)

        title_lbl = QLabel(alert.title)
        title_lbl.setStyleSheet("font-size: 11px; font-weight: 700; color: #111827;")
        title_lbl.setWordWrap(True)

        dismiss_btn = QPushButton("x")
        dismiss_btn.setFixedSize(18, 18)
        dismiss_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        dismiss_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                color: #6b7280;
                font-size: 11px;
                font-weight: 700;
                border: none;
                border-radius: 9px;
            }
            QPushButton:hover { background: #e5e7eb; color: #374151; }
        """)
        dismiss_btn.clicked.connect(lambda: on_dismiss(alert.key))

        header.addWidget(tag)
        header.addWidget(title_lbl, 1)
        header.addWidget(dismiss_btn)
        layout.addLayout(header)

        # Message
        msg_lbl = QLabel(alert.message)
        msg_lbl.setStyleSheet("font-size: 10px; color: #374151;")
        msg_lbl.setWordWrap(True)
        layout.addWidget(msg_lbl)

        # Timestamp + source footer
        ts = time.strftime("%H:%M:%S", time.localtime(alert.timestamp))
        footer_lbl = QLabel(f"{ts}  |  Source: {alert.source}")
        footer_lbl.setStyleSheet("font-size: 9px; color: #9ca3af;")
        layout.addWidget(footer_lbl)


class AlertBadge(QWidget):
    """
    Narrow vertical tab anchored to the right edge.  Shows count.
    Clicking it toggles the panel.
    """

    def __init__(self, on_click, parent=None):
        super().__init__(parent)
        self.setFixedWidth(BADGE_WIDTH)
        self._count   = 0
        self._has_crit = False
        self._on_click = on_click
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        # Pulsing timer for CRITICAL
        self._pulse_state = False
        self._pulse_timer = QTimer(self)
        self._pulse_timer.timeout.connect(self._toggle_pulse)

    def set_counts(self, crit: int, warn: int, info: int):
        self._count = crit + warn + info
        self._has_crit = crit > 0
        if self._has_crit:
            self._pulse_timer.start(600)
        else:
            self._pulse_timer.stop()
            self._pulse_state = False
        self.update()

    def _toggle_pulse(self):
        self._pulse_state = not self._pulse_state
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Background pill
        if self._has_crit:
            bg = QColor(_BADGE_CRIT) if not self._pulse_state else QColor("#ff4d5e")
        elif self._count > 0:
            bg = QColor(_BADGE_WARN)
        else:
            bg = QColor(_BADGE_NONE)

        rect = self.rect().adjusted(4, 8, -4, -8)
        p.setBrush(bg)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(rect, 8, 8)

        # Count text
        p.setPen(QColor("white"))
        font = QFont()
        font.setPointSize(10)
        font.setBold(True)
        p.setFont(font)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter,
                   str(self._count) if self._count > 0 else "OK")

        # Rotated label
        p.save()
        p.translate(rect.center())
        p.rotate(-90)
        p.setPen(QColor("white"))
        font2 = QFont()
        font2.setPointSize(7)
        p.setFont(font2)
        p.drawText(QRect(-30, -20, 60, 14),
                   Qt.AlignmentFlag.AlignCenter, "ALERTS")
        p.restore()

    def mousePressEvent(self, event):
        self._on_click()


class AlertPanel(QWidget):
    """
    Collapsible alert drawer anchored to the right side of its parent widget.

    Call reposition() any time the parent resizes.
    """

    def __init__(self, alert_manager: AlertManager, parent: QWidget):
        super().__init__(parent)
        self._manager = alert_manager
        self._expanded = False
        self._cards: Dict[str, _AlertCard] = {}

        self._build_ui()
        self._connect_manager()

        # Start collapsed
        self.reposition()
        self._set_expanded(False, animate=False)

    # ── Build UI ──────────────────────────────────────────────────────────────

    def _build_ui(self):
        # Badge (always visible)
        self._badge = AlertBadge(self._toggle, parent=self.parent())
        self._badge.raise_()

        # Panel body
        self.setStyleSheet(f"""
            AlertPanel {{
                background: {_PANEL_BG};
                border-left: 1px solid {_CARD_BORDER};
            }}
        """)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Header
        header = QWidget()
        header.setFixedHeight(44)
        header.setStyleSheet(f"background: {_HEADER_BG};")
        h_lay = QHBoxLayout(header)
        h_lay.setContentsMargins(12, 0, 8, 0)

        title = QLabel("ACTIVE ALERTS")
        title.setStyleSheet(
            f"color: {_TEXT_PRIMARY}; font-size: 11px; font-weight: 700; letter-spacing: 1px;"
        )
        h_lay.addWidget(title)
        h_lay.addStretch()

        ack_btn = QPushButton("ACK ALL")
        ack_btn.setFixedHeight(26)
        ack_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ack_btn.setStyleSheet("""
            QPushButton {
                background: #2d3a50;
                color: #8896a4;
                font-size: 9px;
                font-weight: 700;
                border: 1px solid #3d4f6a;
                border-radius: 4px;
                padding: 0px 10px;
            }
            QPushButton:hover { background: #3d4f6a; color: #e8edf4; }
        """)
        ack_btn.clicked.connect(self._manager.acknowledge_all)
        h_lay.addWidget(ack_btn)

        close_btn = QPushButton("X")
        close_btn.setFixedSize(26, 26)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                color: #8896a4;
                font-size: 11px;
                font-weight: 700;
                border: none;
            }
            QPushButton:hover { color: #e8edf4; }
        """)
        close_btn.clicked.connect(lambda: self._set_expanded(False))
        h_lay.addWidget(close_btn)
        outer.addWidget(header)

        # Scroll area for alert cards
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet(f"""
            QScrollArea {{ background: {_PANEL_BG}; border: none; }}
            QScrollBar:vertical {{
                background: {_PANEL_BG};
                width: 6px;
                margin: 0;
            }}
            QScrollBar::handle:vertical {{
                background: #3d4f6a;
                border-radius: 3px;
                min-height: 20px;
            }}
        """)

        self._card_container = QWidget()
        self._card_container.setStyleSheet(f"background: {_PANEL_BG};")
        self._card_layout = QVBoxLayout(self._card_container)
        self._card_layout.setContentsMargins(8, 8, 8, 8)
        self._card_layout.setSpacing(4)
        self._card_layout.addStretch()

        self._scroll.setWidget(self._card_container)
        outer.addWidget(self._scroll)

        # Empty state label
        self._empty_label = QLabel("No active alerts.")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setStyleSheet(f"color: {_TEXT_MUTED}; font-size: 11px;")
        self._card_layout.insertWidget(0, self._empty_label)

    # ── Connect alert manager signals ─────────────────────────────────────────

    def _connect_manager(self):
        self._manager.alert_raised.connect(self._on_alert_raised)
        self._manager.alert_cleared.connect(self._on_alert_cleared)
        self._manager.alert_count_changed.connect(self._on_count_changed)

    @Slot(object)
    def _on_alert_raised(self, alert: Alert):
        if alert.key in self._cards:
            return
        card = _AlertCard(alert, self._dismiss_one)
        self._cards[alert.key] = card
        # Insert before the trailing stretch (last item)
        idx = self._card_layout.count() - 1
        self._card_layout.insertWidget(idx, card)
        self._empty_label.setVisible(False)

        # Auto-expand on CRITICAL
        if alert.severity == Severity.CRITICAL and not self._expanded:
            self._set_expanded(True)

    @Slot(str)
    def _on_alert_cleared(self, key: str):
        card = self._cards.pop(key, None)
        if card:
            self._card_layout.removeWidget(card)
            card.deleteLater()
        if not self._cards:
            self._empty_label.setVisible(True)

    @Slot(int, int, int)
    def _on_count_changed(self, crit: int, warn: int, info: int):
        self._badge.set_counts(crit, warn, info)
        # Auto-collapse when everything clears
        if crit + warn + info == 0 and self._expanded:
            self._set_expanded(False)

    # ── Dismiss individual alert ──────────────────────────────────────────────

    def _dismiss_one(self, key: str):
        self._manager.clear_alert(key)

    # ── Panel expand / collapse ───────────────────────────────────────────────

    def _toggle(self):
        self._set_expanded(not self._expanded)

    def _set_expanded(self, expanded: bool, animate: bool = True):
        self._expanded = expanded
        parent_rect = self.parent().rect()
        ph = parent_rect.height()
        pw = parent_rect.width()

        badge_x = pw - BADGE_WIDTH
        badge_y = 80  # below topbar
        self._badge.setGeometry(badge_x, badge_y, BADGE_WIDTH, ph - badge_y)

        if expanded:
            target_x = pw - PANEL_WIDTH - BADGE_WIDTH
            target_w = PANEL_WIDTH
        else:
            target_x = pw
            target_w = 0

        if animate:
            self._anim = QPropertyAnimation(self, b"geometry")
            self._anim.setDuration(ANIM_MS)
            self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._anim.setStartValue(self.geometry())
            self._anim.setEndValue(QRect(target_x, badge_y, target_w, ph - badge_y))
            self._anim.start()
        else:
            self.setGeometry(target_x, badge_y, target_w, ph - badge_y)

        self.setVisible(expanded)

    def reposition(self):
        """Call after parent resize to keep panel anchored correctly."""
        self._set_expanded(self._expanded, animate=False)
        parent_rect = self.parent().rect()
        ph = parent_rect.height()
        pw = parent_rect.width()
        badge_y = 80
        self._badge.setGeometry(pw - BADGE_WIDTH, badge_y, BADGE_WIDTH, ph - badge_y)
        self._badge.raise_()
        self.raise_()