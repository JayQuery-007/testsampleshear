"""
gui/dialogs/advanced_export_dialog.py — Field-picker for custom CSV exports.

Presents every constant in config_store, every per-profile scalar field,
every session-summary field, and the bulky/optional data blocks as a
tri-state checkable QTreeWidget. On accept, selection() returns a dict
that services/session_logger.py's save_advanced() consumes directly.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTreeWidget, QTreeWidgetItem, QDialogButtonBox, QLineEdit,
)

from config.runtime_config import config_store


# ── Categorised constant keys (populated from constants.py) ─────────────────
_CONSTANT_GROUPS = {
    "Hardware — Sensors & Encoder": [
        "SENSOR_TOP_IP", "SENSOR_BOT_IP",
        "SENSOR_PARAM_TOP", "SENSOR_PARAM_BOT",
        "SCANNER_FRAME_TIMEOUT_S", "MAX_CONSECUTIVE_FAILURES", "LOOP_SLEEP_MS",
        "ENCODER_PPR", "ENCODER_QUADRATURE_FACTOR", "ENCODER_COUNTS_PER_REV",
        "MM_PER_COUNT", "MM_PER_PROFILE", "IDLE_TIMEOUT_S",
    ],
    "Metrology — Geometry & Gates": [
        "PROFILE_GAP_OFFSET_MM", "CALIBRATION_OFFSET_MM",
        "TARGET_THICKNESS_MM", "THICKNESS_TOLERANCE_MM",
        "ROI_HALF_WIDTH_MM", "NUM_SECTIONS", "SECTION_LABEL_FREQ",
        "MIN_ROI_POINTS", "MIN_PTS_PER_SECTION", "MIN_X_SPAN_MM",
        "MAX_TILT_DEG", "MAX_GAP_MM", "MIN_VALID_SECTIONS",
    ],
    "Length Measurement": [
        "LENGTH_TRACK_X1", "LENGTH_TRACK_X2", "LENGTH_TRACK_X_REF",
        "LENGTH_TRACK_TOLERANCE_MM",
    ],
    "Averaging & Statistics": [
        "EDGE_EXCLUSION_PERCENT",
    ],
    "Environment Sensor (XY-MD02)": [
        "ENV_SENSOR_PORT", "ENV_SENSOR_BAUDRATE", "ENV_SENSOR_SLAVE_ADDR",
        "ENV_SENSOR_FUNC_CODE", "ENV_SENSOR_TEMP_REG", "ENV_SENSOR_HUM_REG",
        "ENV_SENSOR_SCALE",
    ],
    "GUI & Display": [
        "WINDOW_TITLE", "WINDOW_MIN_WIDTH", "WINDOW_MIN_HEIGHT",
        "CLOCK_UPDATE_MS", "OVERLAY_NUM_SECTIONS", "OVERLAY_LABEL_FREQ",
        "LOGS_DIR",
    ],
}

# Per-profile scalar columns (arrays handled by the "raw arrays" option)
_PROFILE_FIELDS = [
    "profile_idx", "timestamp_iso", "y_mm", "thickness_mm",
    "quality_pass", "tilt_deg", "true_length_mm",
    "num_sections_valid", "num_xt_points", "num_xb_points",
]

# Session summary fields (computed by SessionLogger._compute_summary)
_SUMMARY_FIELDS = [
    "session_start_iso", "session_end_iso", "duration_s",
    "n_profiles", "n_pass", "n_fail", "pass_rate_pct",
    "final_true_length_mm", "naive_length_span_mm",
    "avg_thickness_mm_all", "avg_thickness_mm_edge_excluded",
    "edge_exclusion_percent",
    "avg_thickness_range_profile_start", "avg_thickness_range_profile_end",
    "avg_thickness_range_length_start_mm", "avg_thickness_range_length_end_mm",
    "thickness_std_mm", "thickness_min_mm", "thickness_max_mm",
    "mean_tilt_deg",
]

_BULKY_OPTIONS = [
    ("include_raw_arrays",   "Raw x/z arrays per profile (one CSV per profile in profiles/)"),
    ("include_sections",     "Per-section geometry (sections.csv)"),
    ("include_environment",  "Temperature / humidity samples (environment.csv)"),
    ("include_config_json",  "Full config snapshot (config_snapshot.json)"),
]


class AdvancedExportDialog(QDialog):
    """Checkbox tree picker for custom CSV exports."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Advanced Export — Select Fields")
        self.resize(620, 700)

        layout = QVBoxLayout(self)

        hint = QLabel(
            "Tick the fields, constants, and options you want in the export. "
            "Group headers check/uncheck their whole group. Use the search box "
            "to filter — matches are still exported even if hidden."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #6e7681; font-size: 11px; padding: 4px;")
        layout.addWidget(hint)

        # Search filter
        search_row = QHBoxLayout()
        search_row.addWidget(QLabel("Filter:"))
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("e.g. thickness, encoder, ROI…")
        self.filter_edit.textChanged.connect(self._apply_filter)
        search_row.addWidget(self.filter_edit)
        layout.addLayout(search_row)

        # Tree
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Field", "Current Value"])
        self.tree.setColumnWidth(0, 380)
        self.tree.setAlternatingRowColors(True)
        layout.addWidget(self.tree, stretch=1)

        # ── Populate ──────────────────────────────────────────────────
        for group_name, keys in _CONSTANT_GROUPS.items():
            self._add_group(
                group_name,
                items=[(k, str(config_store.get(k, "—")), ("constant", k)) for k in keys],
                default_checked=False,
            )

        self._add_group(
            "Per-Profile Fields",
            items=[(f, "(per profile)", ("profile_field", f)) for f in _PROFILE_FIELDS],
            default_checked=True,
        )

        self._add_group(
            "Session Summary Fields",
            items=[(f, "(computed)", ("summary_field", f)) for f in _SUMMARY_FIELDS],
            default_checked=True,
        )

        self._add_group(
            "Bulky Data / Extras",
            items=[(label, "", ("option", key)) for key, label in _BULKY_OPTIONS],
            default_checked=False,
        )

        self.tree.expandAll()

        # Preset buttons
        preset_row = QHBoxLayout()
        btn_all = QPushButton("Check All")
        btn_all.clicked.connect(lambda: self._set_all(Qt.CheckState.Checked))
        btn_none = QPushButton("Uncheck All")
        btn_none.clicked.connect(lambda: self._set_all(Qt.CheckState.Unchecked))
        btn_dashboard = QPushButton("Preset: Operator Dashboard")
        btn_dashboard.clicked.connect(self._preset_dashboard)
        preset_row.addWidget(btn_all)
        preset_row.addWidget(btn_none)
        preset_row.addWidget(btn_dashboard)
        preset_row.addStretch(1)
        layout.addLayout(preset_row)

        # OK / Cancel
        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    # ── Population helper ────────────────────────────────────────────────
    def _add_group(self, name: str, items: list, default_checked: bool):
        state = Qt.CheckState.Checked if default_checked else Qt.CheckState.Unchecked
        group = QTreeWidgetItem([name])
        group.setFlags(group.flags()
                       | Qt.ItemFlag.ItemIsUserCheckable
                       | Qt.ItemFlag.ItemIsAutoTristate)
        group.setCheckState(0, state)
        group.setData(0, Qt.ItemDataRole.UserRole, ("group", None))
        # Bold-ish visual for group headers
        f = group.font(0)
        f.setBold(True)
        group.setFont(0, f)

        for label, value, payload in items:
            child = QTreeWidgetItem([label, value])
            child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            child.setCheckState(0, state)
            child.setData(0, Qt.ItemDataRole.UserRole, payload)
            group.addChild(child)

        self.tree.addTopLevelItem(group)

    # ── Filter ───────────────────────────────────────────────────────────
    def _apply_filter(self, text: str):
        text = text.strip().lower()
        root = self.tree.invisibleRootItem()
        for i in range(root.childCount()):
            top = root.child(i)
            any_visible = False
            for j in range(top.childCount()):
                child = top.child(j)
                match = (not text) or (text in child.text(0).lower())
                child.setHidden(not match)
                any_visible = any_visible or match
            top.setHidden(not any_visible)

    # ── Preset helpers ───────────────────────────────────────────────────
    def _set_all(self, state):
        root = self.tree.invisibleRootItem()
        for i in range(root.childCount()):
            top = root.child(i)
            top.setCheckState(0, state)  # AutoTristate cascades to children

    def _preset_dashboard(self):
        """Tick exactly what an operator sees on the dashboard, nothing more."""
        wanted_profile = {
            "profile_idx", "timestamp_iso", "y_mm",
            "thickness_mm", "quality_pass", "tilt_deg", "true_length_mm",
        }
        wanted_summary = {
            "n_profiles", "n_pass", "n_fail", "pass_rate_pct",
            "final_true_length_mm",
            "avg_thickness_mm_edge_excluded", "edge_exclusion_percent",
            "avg_thickness_range_profile_start", "avg_thickness_range_profile_end",
            "avg_thickness_range_length_start_mm", "avg_thickness_range_length_end_mm",
            "mean_tilt_deg",
        }
        root = self.tree.invisibleRootItem()
        for i in range(root.childCount()):
            top = root.child(i)
            for j in range(top.childCount()):
                child = top.child(j)
                kind, key = child.data(0, Qt.ItemDataRole.UserRole)
                if kind == "profile_field":
                    child.setCheckState(0, Qt.CheckState.Checked if key in wanted_profile else Qt.CheckState.Unchecked)
                elif kind == "summary_field":
                    child.setCheckState(0, Qt.CheckState.Checked if key in wanted_summary else Qt.CheckState.Unchecked)
                elif kind == "option":
                    child.setCheckState(0, Qt.CheckState.Unchecked)
                elif kind == "constant":
                    child.setCheckState(0, Qt.CheckState.Unchecked)

    # ── Read selection ───────────────────────────────────────────────────
    def selection(self) -> dict:
        constants_sel: list[str] = []
        profile_fields: list[str] = []
        summary_fields: list[str] = []
        options = {
            "include_raw_arrays": False,
            "include_sections": False,
            "include_environment": False,
            "include_config_json": False,
        }

        root = self.tree.invisibleRootItem()
        for i in range(root.childCount()):
            top = root.child(i)
            for j in range(top.childCount()):
                child = top.child(j)
                if child.checkState(0) != Qt.CheckState.Checked:
                    continue
                kind, key = child.data(0, Qt.ItemDataRole.UserRole)
                if kind == "constant":
                    constants_sel.append(key)
                elif kind == "profile_field":
                    profile_fields.append(key)
                elif kind == "summary_field":
                    summary_fields.append(key)
                elif kind == "option":
                    options[key] = True

        return {
            "constants": constants_sel,
            "profile_fields": profile_fields,
            "summary_fields": summary_fields,
            **options,
        }   