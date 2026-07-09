"""
gui/widgets/alert_list_view.py  —  Reusable, embeddable live alert list.

This widget renders the active alerts from an AlertManager as a scrollable
stack of cards.  It is embedded in two places:

  1. Operator MetricsPanel  (compact=True)  — narrow inline list under buttons.
  2. Engineer AlertsPage    (compact=False) — full-width page with big cards.

It replaces the old slide-out AlertPanel drawer entirely.

Usage
-----
    view = AlertListView(compact=True)
    view.attach_manager(alert_manager)   # can be called after construction

attach_manager() connects the raised/cleared signals AND back-fills any
alerts that are already active, so it is safe to attach at any time.
"""

from __future__ import annotations

import time
from typing import Dict, Optional

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QFrame,
)

from services.alert_manager import Alert, AlertManager, Severity

# ── Colour tokens (pure ASCII only) ──────────────────────────────────────────
_COLOUR = {
    Severity.CRITICAL: "#cf222e",
    Severity.WARNING:  "#d97706",
    Severity.INFO:     "#1d6ae5",
}
_BG_COLOUR = {
    Severity.CRITICAL: "#fff0f0",
    Severity.WARNING:  "#fffbea",
    Severity.INFO:     "#f0f5ff",
}


class _AlertCard(QFrame):
    """A single alert row.  `compact` shrinks fonts/padding for narrow panels."""

    def __init__(self, alert: Alert, on_dismiss, compact: bool, parent=None):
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
            }}
        """)

        pad = 6 if compact else 10
        layout = QVBoxLayout(self)
        layout.setContentsMargins(pad + 4, pad, pad, pad)
        layout.setSpacing(3 if compact else 4)

        # Header: severity tag + title + dismiss
        header = QHBoxLayout()
        header.setSpacing(6)
        header.setContentsMargins(0, 0, 0, 0)

        tag = QLabel(alert.severity.value)
        tag.setFixedWidth(52 if compact else 64)
        tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tag.setStyleSheet(f"""
            QLabel {{
                background: {colour};
                color: white;
                font-size: {8 if compact else 9}px;
                font-weight: 700;
                border-radius: 3px;
                padding: 2px 3px;
            }}
        """)

        title_lbl = QLabel(alert.title)
        title_lbl.setStyleSheet(
            f"font-size: {10 if compact else 12}px; font-weight: 700; color: #111827;"
        )
        title_lbl.setWordWrap(True)

        dismiss_btn = QPushButton("x")
        dismiss_btn.setFixedSize(16, 16)
        dismiss_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        dismiss_btn.setStyleSheet("""
            QPushButton {
                background: transparent; color: #6b7280;
                font-size: 11px; font-weight: 700;
                border: none; border-radius: 8px;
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
        msg_lbl.setStyleSheet(f"font-size: {9 if compact else 11}px; color: #374151;")
        msg_lbl.setWordWrap(True)
        layout.addWidget(msg_lbl)

        # Footer: timestamp + source
        ts = time.strftime("%H:%M:%S", time.localtime(alert.timestamp))
        footer_lbl = QLabel(f"{ts}  |  {alert.source}")
        footer_lbl.setStyleSheet(f"font-size: {8 if compact else 9}px; color: #9ca3af;")
        layout.addWidget(footer_lbl)


class AlertListView(QWidget):
    """
    Embeddable live alert list backed by an AlertManager.

    Parameters
    ----------
    compact : bool
        True for the narrow operator panel, False for the engineer page.
    show_ack : bool
        Show an "ACK ALL" button header row (engineer page uses this).
    """

    def __init__(self, compact: bool = False, show_ack: bool = False, parent=None):
        super().__init__(parent)
        self._compact = compact
        self._manager: Optional[AlertManager] = None
        self._cards: Dict[str, _AlertCard] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # Optional ACK-all header
        if show_ack:
            hdr = QHBoxLayout()
            hdr.setContentsMargins(0, 0, 0, 0)
            self._count_lbl = QLabel("No active alerts")
            self._count_lbl.setStyleSheet("font-size: 12px; color: #4a5568;")
            hdr.addWidget(self._count_lbl)
            hdr.addStretch()

            ack_btn = QPushButton("Acknowledge All")
            ack_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            ack_btn.setStyleSheet("""
                QPushButton {
                    background: #2d3a50; color: #e8edf4;
                    font-size: 11px; font-weight: 700;
                    border: none; border-radius: 4px; padding: 6px 14px;
                }
                QPushButton:hover { background: #3d4f6a; }
            """)
            ack_btn.clicked.connect(self._ack_all)
            hdr.addWidget(ack_btn)
            root.addLayout(hdr)
        else:
            self._count_lbl = None

        # Scroll area of cards
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("""
            QScrollArea { background: transparent; border: none; }
            QScrollBar:vertical { background: transparent; width: 6px; margin: 0; }
            QScrollBar::handle:vertical {
                background: #cbd5e1; border-radius: 3px; min-height: 20px;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
        """)

        container = QWidget()
        container.setStyleSheet("background: transparent;")
        self._card_layout = QVBoxLayout(container)
        self._card_layout.setContentsMargins(0, 0, 0, 0)
        self._card_layout.setSpacing(4)
        self._card_layout.addStretch()

        self._empty_label = QLabel("No active alerts.")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setStyleSheet(
            f"color: #8896a4; font-size: {10 if compact else 12}px; padding: 12px;"
        )
        self._card_layout.insertWidget(0, self._empty_label)

        self._scroll.setWidget(container)
        root.addWidget(self._scroll, stretch=1)

    # ── Attach / detach manager ───────────────────────────────────────────────

    def attach_manager(self, manager: AlertManager):
        """Connect to a manager and back-fill existing active alerts."""
        self._manager = manager
        manager.alert_raised.connect(self._on_raised)
        manager.alert_cleared.connect(self._on_cleared)
        manager.alert_count_changed.connect(self._on_counts)

        # Back-fill anything already active
        for alert in manager.active_alerts:
            self._on_raised(alert)

    # ── Signal handlers ───────────────────────────────────────────────────────

    @Slot(object)
    def _on_raised(self, alert: Alert):
        if alert.key in self._cards:
            return
        card = _AlertCard(alert, self._dismiss_one, self._compact)
        self._cards[alert.key] = card
        idx = self._card_layout.count() - 1   # before trailing stretch
        self._card_layout.insertWidget(idx, card)
        self._empty_label.setVisible(False)

    @Slot(str)
    def _on_cleared(self, key: str):
        card = self._cards.pop(key, None)
        if card:
            self._card_layout.removeWidget(card)
            card.deleteLater()
        if not self._cards:
            self._empty_label.setVisible(True)

    @Slot(int, int, int)
    def _on_counts(self, crit: int, warn: int, info: int):
        if self._count_lbl is None:
            return
        total = crit + warn + info
        if total == 0:
            self._count_lbl.setText("No active alerts")
            self._count_lbl.setStyleSheet("font-size: 12px; color: #2da44e; font-weight: 700;")
        else:
            parts = []
            if crit: parts.append(f"{crit} critical")
            if warn: parts.append(f"{warn} warning")
            if info: parts.append(f"{info} info")
            colour = "#cf222e" if crit else "#d97706"
            self._count_lbl.setText("  ·  ".join(parts))
            self._count_lbl.setStyleSheet(f"font-size: 12px; color: {colour}; font-weight: 700;")

    # ── Actions ───────────────────────────────────────────────────────────────

    def _dismiss_one(self, key: str):
        if self._manager:
            self._manager.clear_alert(key)

    def _ack_all(self):
        if self._manager:
            self._manager.acknowledge_all()