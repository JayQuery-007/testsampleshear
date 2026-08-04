"""
gui/pages/engineer/_base.py — Shared scaffolding for engineer config pages.

Provides ConfigPageBase, a scrollable page with helpers that build a
QFormLayout row bound to a config.runtime_config.ConfigStore key. Editing
a field writes through the store immediately (in-memory + constants.py +
signal to any live subscriber, e.g. a running MetrologyEngine).

Aug 2026: added bind_choice() for enumerated string-valued keys (used by
the Processing page's preprocessing algorithm selectors).
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QFormLayout, QGroupBox, QLabel,
    QScrollArea, QFrame, QDoubleSpinBox, QSpinBox, QLineEdit, QComboBox,
)

from config.runtime_config import config_store


class ConfigPageBase(QWidget):
    """Scrollable engineer page with config-bound form helpers."""

    def __init__(self, parent=None):
        super().__init__(parent)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        self._content = QWidget()
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(4, 4, 4, 4)
        self._content_layout.setSpacing(14)

        scroll.setWidget(self._content)
        outer.addWidget(scroll)

    # ── Layout helpers ───────────────────────────────────────────────────
    def add_section(self, title: str, description: str = "") -> QFormLayout:
        box = QGroupBox(title)
        form = QFormLayout()
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        box.setLayout(form)

        if description:
            desc = QLabel(description)
            desc.setWordWrap(True)
            desc.setStyleSheet("color: #6e7681; font-size: 11px;")
            form.addRow(desc)

        self._content_layout.addWidget(box)
        return form

    def add_stretch(self):
        self._content_layout.addStretch(1)

    def add_widget(self, widget: QWidget):
        self._content_layout.addWidget(widget)

    # ── Config-bound field builders ─────────────────────────────────────
    def bind_double(self, form, label, key, minimum=-1_000_000.0, maximum=1_000_000.0,
                     decimals=3, step=0.1, suffix=""):
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setDecimals(decimals)
        spin.setSingleStep(step)
        if suffix:
            spin.setSuffix(suffix)
        spin.setKeyboardTracking(False)
        spin.setValue(float(config_store.get(key)))

        spin.valueChanged.connect(lambda v, k=key: config_store.set(k, float(v)))

        def _on_external(name, value, s=spin, k=key):
            if name == k and abs(s.value() - float(value)) > 1e-9:
                s.blockSignals(True)
                s.setValue(float(value))
                s.blockSignals(False)

        config_store.changed.connect(_on_external)
        form.addRow(label, spin)
        return spin

    def bind_int(self, form, label, key, minimum=-1_000_000, maximum=1_000_000,
                 step=1, suffix=""):
        spin = QSpinBox()
        spin.setRange(minimum, maximum)
        spin.setSingleStep(step)
        if suffix:
            spin.setSuffix(suffix)
        spin.setKeyboardTracking(False)
        spin.setValue(int(config_store.get(key)))

        spin.valueChanged.connect(lambda v, k=key: config_store.set(k, int(v)))

        def _on_external(name, value, s=spin, k=key):
            if name == k and s.value() != int(value):
                s.blockSignals(True)
                s.setValue(int(value))
                s.blockSignals(False)

        config_store.changed.connect(_on_external)
        form.addRow(label, spin)
        return spin

    def bind_text(self, form, label, key):
        edit = QLineEdit(str(config_store.get(key)))

        def _commit():
            config_store.set(key, edit.text())

        edit.editingFinished.connect(_commit)

        def _on_external(name, value, e=edit, k=key):
            if name == k and e.text() != str(value):
                e.blockSignals(True)
                e.setText(str(value))
                e.blockSignals(False)

        config_store.changed.connect(_on_external)
        form.addRow(label, edit)
        return edit

    def bind_choice(self, form, label, key, choices):
        """
        Bind a QComboBox to a string-valued config key.

        Parameters
        ----------
        form    : QFormLayout to append the row to.
        label   : Row label shown to the user.
        key     : ConfigStore key (must hold a string).
        choices : list of (value, display_text) tuples. `value` is what gets
                  written to ConfigStore; `display_text` is what the user sees.

        Example:
            self.bind_choice(f, "Algorithm", "PREPROCESS_L1_ALGO", [
                ("none", "None (skip)"),
                ("cog",  "COG — weighted centroid"),
                ("fir",  "FIR — Gaussian smoothing"),
            ])
        """
        combo = QComboBox()
        for value, text in choices:
            combo.addItem(text, userData=value)

        # Set initial selection based on current config value.
        current = str(config_store.get(key))
        for i in range(combo.count()):
            if str(combo.itemData(i)) == current:
                combo.setCurrentIndex(i)
                break

        def _commit(idx, c=combo, k=key):
            val = c.itemData(idx)
            if val is not None:
                config_store.set(k, str(val))

        combo.currentIndexChanged.connect(_commit)

        def _on_external(name, value, c=combo, k=key):
            if name == k:
                target = str(value)
                for i in range(c.count()):
                    if str(c.itemData(i)) == target and c.currentIndex() != i:
                        c.blockSignals(True)
                        c.setCurrentIndex(i)
                        c.blockSignals(False)
                        break

        config_store.changed.connect(_on_external)
        form.addRow(label, combo)
        return combo

    def add_static_row(self, form, label, value_text):
        form.addRow(label, QLabel(value_text))