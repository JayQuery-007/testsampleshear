"""
config/runtime_config.py — Live-editable wrapper around config/constants.py.

The engineer GUI edits system parameters through this store instead of
touching config.constants directly. A set() call does three things:
  1. Updates the in-memory cache (read via .get()).
  2. Rewrites the assignment line in config/constants.py so the change
     survives a restart.
  3. Emits `changed(name, value)` so any already-constructed object
     (MetrologyEngine, LiveHardwareWorker, ...) can pick up the new
     value immediately, without needing to be recreated.

Only plain scalar/str constants are editable this way. Computed constants
(e.g. ENCODER_COUNTS_PER_REV) and structured constants (ENGINEER_PAGES)
are excluded — see _DERIVED and _NON_SCALAR below.
"""

import re
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

import config.constants as constants

_CONSTANTS_PATH = Path(__file__).with_name("constants.py")

# Constants computed from other constants — never written to directly.
_DERIVED = {"ENCODER_COUNTS_PER_REV"}

# Constants that recompute a derived constant when they change.
_DERIVED_DEPENDENTS = {
    "ENCODER_PPR": ("ENCODER_COUNTS_PER_REV", lambda v: v * constants.ENCODER_QUADRATURE_FACTOR),
    "ENCODER_QUADRATURE_FACTOR": ("ENCODER_COUNTS_PER_REV", lambda v: constants.ENCODER_PPR * v),
}

# Structured constants not editable as a single scalar field.
_NON_SCALAR = {"ENGINEER_PAGES"}

_ASSIGN_RE = (
    r'^(?P<indent>[ \t]*){name}(?P<sep>[ \t]*=[ \t]*)'
    r'(?P<value>[^\n#]+?)(?P<trail>[ \t]*)(?P<comment>#.*)?$'
)


class ConfigStore(QObject):
    """Singleton live-config store backed by config/constants.py."""

    changed = Signal(str, object)

    _instance = None
    _create_lock = threading.Lock()

    def __new__(cls):
        with cls._create_lock:
            if cls._instance is None:
                inst = super().__new__(cls)
                inst._initialized = False
                cls._instance = inst
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        super().__init__()
        self._initialized = True
        self._write_lock = threading.Lock()
        self._values = {
            name: getattr(constants, name)
            for name in dir(constants)
            if name.isupper() and not name.startswith("_") and name not in _NON_SCALAR
        }

    # ── Read ─────────────────────────────────────────────────────────────
    def get(self, name, default=None):
        return self._values.get(name, default)

    def get_all(self):
        return dict(self._values)

    def is_editable(self, name):
        return name in self._values and name not in _DERIVED

    # ── Write ────────────────────────────────────────────────────────────
    def set(self, name, value, persist=True):
        """Update a constant everywhere: cache, config.constants module, disk, subscribers."""
        if name not in self._values:
            raise KeyError(f"Unknown constant: {name}")
        if name in _DERIVED:
            raise ValueError(f"{name} is computed automatically and cannot be set directly")

        if self._values[name] == value:
            return

        self._values[name] = value
        setattr(constants, name, value)

        if persist:
            self._write_to_file(name, value)

        self.changed.emit(name, value)

        # Recompute + propagate any dependent derived constant.
        if name in _DERIVED_DEPENDENTS:
            derived_name, formula = _DERIVED_DEPENDENTS[name]
            derived_value = formula(value)
            self._values[derived_name] = derived_value
            setattr(constants, derived_name, derived_value)
            if persist:
                self._write_to_file(derived_name, derived_value)
            self.changed.emit(derived_name, derived_value)

    def _write_to_file(self, name, value):
        with self._write_lock:
            text = _CONSTANTS_PATH.read_text(encoding="utf-8")
            pattern = re.compile(_ASSIGN_RE.format(name=re.escape(name)), re.MULTILINE)

            literal = repr(value)

            def _replace(m):
                comment = m.group("comment") or ""
                sep = m.group("sep")
                if comment:
                    return f"{m.group('indent')}{name}{sep}{literal} {comment}"
                return f"{m.group('indent')}{name}{sep}{literal}"

            new_text, n = pattern.subn(_replace, text, count=1)
            if n == 0:
                raise ValueError(f"Could not find assignment for {name!r} in constants.py")

            _CONSTANTS_PATH.write_text(new_text, encoding="utf-8")


config_store = ConfigStore()
