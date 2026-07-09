# File Migration Map

Every file in this repository, with its purpose and origin.

## New/Refactored Files

| New Path                                | Origin                            | Notes                                       |
|-----------------------------------------|-----------------------------------|---------------------------------------------|
| `main.py`                               | old `main.py` (slim)              | Now just loads QSS + launches DimensionWorkstation |
| `config/constants.py`                   | (NEW)                             | Single source of truth for all constants    |
| `config/__init__.py`                    | (NEW)                             | Re-exports constants                        |
| `config/parameters/README.md`           | (NEW)                             | Explains where to put .sc1 files            |
| `hardware/sensor.py`                    | `SensorClass.py`                  | Class body unchanged; imports cleaned up    |
| `hardware/__init__.py`                  | (NEW)                             | Exports LLTSensor                           |
| `metrology/engine.py`                   | `metrology_engine.py`             | Hardcoded constants replaced with config imports |
| `metrology/length.py`                   | `length_tracker.py`               | Defaults now come from config               |
| `metrology/__init__.py`                 | (NEW)                             | Exports MetrologyEngine, SheetTiltLengthTracker |
| `services/acquisition.py`               | `metrology_worker.py`             | Imports refactored; all constants from config |
| `services/__init__.py`                  | (NEW)                             | Exports LiveHardwareWorker                  |
| `gui/main_window.py`                    | old `main.py` DimensionWorkstation class | UI logic delegated to widgets/pages     |
| `gui/widgets/topbar.py`                 | old `main.py` topbar section      | Extracted as TopBar widget                  |
| `gui/widgets/metrics_panel.py`          | old `main.py` left panel section  | Extracted as MetricsPanel widget            |
| `gui/widgets/crosssection_overlay.py`   | old `main.py` cross-section chart | Extracted as CrossSectionOverlay widget     |
| `gui/widgets/length_scatter.py`         | old `main.py` length_plot section | Extracted as LengthThicknessPlot widget     |
| `gui/pages/operator_page.py`            | old `main.py` operator viewport   | Composes widgets; owns state                |
| `gui/pages/engineer_page.py`            | old `main.py` engineer viewport   | Sidebar + workspace stack                   |
| `gui/dialogs/login_dialog.py`           | old `main.py` LoginDialog class   | Uses config credentials                     |
| `gui/style.qss`                         | old `style.qss`                   | ⚠️  Replace with your existing file          |

## Files You Add Manually

| Path                              | Source                                     |
|-----------------------------------|--------------------------------------------|
| `pyllt/pyllt.py`                  | Vendor SDK                                 |
| `pyllt/llt_datatypes.py`          | Vendor SDK                                 |
| `pyllt/LLT.dll`                   | Vendor SDK (Windows)                       |
| `pyllt/LLT.lib`                   | Vendor SDK (Windows, optional)             |
| `config/parameters/sensor_top.sc1`    | Your top sensor calibration            |
| `config/parameters/sensor_bottom.sc1` | Your bottom sensor calibration         |

## Files You Can Delete From Old Repo

Once migration is verified:

- `SensorClass.py`                    → moved to `hardware/sensor.py`
- `frontend/metrology_engine.py`      → moved to `metrology/engine.py`
- `frontend/length_tracker.py`        → moved to `metrology/length.py`
- `frontend/metrology_worker.py`      → moved to `services/acquisition.py`
- `frontend/main.py`                  → refactored to `main.py` + `gui/`
- `frontend/*.sc1`                    → moved to `config/parameters/` (rename as needed)
- Root-level `top.sc1`, `bottom.sc1`  → moved to `config/parameters/`
- `frontend/check_files.py`, `sensor_diagnostic.py`, `sheet_length_test.py`, `test_raw_profiles.py` → move to `tools/`
- `calibration/live_pitch_tramming.py`, `live_roll_tramming.py` → move to `tools/` or `services/calibration.py`

## Where Old Constants Now Live

| Old Location                          | Old Value        | New Location & Name                  |
|---------------------------------------|------------------|--------------------------------------|
| `metrology_engine.py`: `self.profile_gap_offset_mm` | 249  | `config.constants.PROFILE_GAP_OFFSET_MM` |
| `metrology_engine.py`: `self.target_thickness_mm`   | 2.7  | `config.constants.TARGET_THICKNESS_MM`   |
| `metrology_engine.py`: `self.tolerance_mm`          | 0.050| `config.constants.THICKNESS_TOLERANCE_MM`|
| `metrology_engine.py`: `self.roi_half_width_mm`     | 25.0 | `config.constants.ROI_HALF_WIDTH_MM`     |
| `metrology_engine.py`: `self.num_sections`          | 15   | `config.constants.NUM_SECTIONS`          |
| `metrology_worker.py`: `TOP_IP`                     | 169.254.58.101 | `config.constants.SENSOR_TOP_IP` |
| `metrology_worker.py`: `BOT_IP`                     | 169.254.58.102 | `config.constants.SENSOR_BOT_IP` |
| `metrology_worker.py`: `FRAME_TIMEOUT_S`            | 2.0  | `config.constants.SCANNER_FRAME_TIMEOUT_S` |
| `metrology_worker.py`: `MAX_FAILURES`               | 20   | `config.constants.MAX_CONSECUTIVE_FAILURES`|
| `metrology_worker.py`: `LOOP_SLEEP_MS`              | 10   | `config.constants.LOOP_SLEEP_MS`         |
| `metrology_worker.py`: `IDLE_TIMEOUT_S`             | 3.0  | `config.constants.IDLE_TIMEOUT_S`        |
| `metrology_worker.py`: `_mm_per_profile`            | 1.008452 | `config.constants.MM_PER_PROFILE` (⚠️ was 1.0416 in main.py — reconcile!) |
| `metrology_worker.py`: `param_top_path` (hardcoded) | 3_july_top.sc1 | `config.constants.SENSOR_PARAM_TOP` |
| `metrology_worker.py`: `param_bot_path` (hardcoded) | 3_july_Bottom.sc1 | `config.constants.SENSOR_PARAM_BOT` |
| `main.py`: `_mm_per_profile`                        | 1.0416 | `config.constants.MM_PER_PROFILE` (⚠️ **DUPLICATE** — see below) |
| `main.py`: `LoginDialog` credentials                | engineer/admin123 | `config.constants.ENGINEER_USERNAME` + `ENGINEER_PASSWORD` |
| `main.py`: `NUM_SECTIONS`                           | 15   | `config.constants.OVERLAY_NUM_SECTIONS`  |
| `main.py`: `LABEL_FREQ`                             | 3    | `config.constants.OVERLAY_LABEL_FREQ`    |

## ⚠️ Critical: Reconcile mm_per_profile

Your old codebase had **two different values** for `mm_per_profile`:
- `main.py`: `self._mm_per_profile = 1.0416`
- `metrology_worker.py`: `self._mm_per_profile = 1.008452067`

This is a bug — they should be the same. The refactored code uses `MM_PER_PROFILE = 1.0416` from `main.py` (which was authoritative for length scatter positioning). Verify against your calibration reference and update `config/constants.py` if needed.

## Import Cheatsheet

Old:
```python
from metrology_worker import LiveHardwareWorker
from SensorClass import LLTSensor
from metrology_engine import MetrologyEngine
from length_tracker import SheetTiltLengthTracker
```

New:
```python
from services.acquisition import LiveHardwareWorker
from hardware.sensor import LLTSensor
from metrology.engine import MetrologyEngine
from metrology.length import SheetTiltLengthTracker
from config.constants import MM_PER_PROFILE, SENSOR_TOP_IP  # etc.
```
