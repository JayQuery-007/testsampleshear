# Steel Sheet Dimension Measurement System

Real-time thickness and length measurement of steel sheets using dual Micro-Epsilon scanCONTROL 3002-50 laser sensors, a rotary encoder, and a PySide6 GUI.

## Architecture

```
config/          — Central configuration (constants.py)
  parameters/    — Sensor calibration files (.sc1)

hardware/        — Sensor drivers (LLTSensor)
metrology/       — Measurement engines (thickness, length)
services/        — Orchestration layer (LiveHardwareWorker QThread)

gui/             — User interface
  widgets/       — Reusable widgets (TopBar, MetricsPanel, etc.)
  pages/         — Full-screen views (OperatorPage, EngineerPage)
  dialogs/       — Modal dialogs (LoginDialog)

tools/           — Standalone utilities and diagnostics
tests/           — Unit tests
pyllt/           — Vendor SDK (drop-in files from Micro-Epsilon)
docs/            — Documentation and archived files
```

## Key Design Principles

- **Single source of truth** — All configuration in `config/constants.py`. Encoder upgrade? Change one file.
- **Clean dependencies** — `config → hardware/metrology → services → gui`. No circular imports.
- **Composable widgets** — GUI split into small reusable widgets that emit signals; page classes wire them together.
- **Testable engines** — `metrology/` modules are pure functions, testable without hardware.

## Setup

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Add Vendor SDK

Copy the Micro-Epsilon vendor SDK files into `pyllt/`:

```
pyllt/
├── pyllt.py
├── llt_datatypes.py
├── LLT.dll         (Windows)
└── LLT.lib         (Windows, optional)
```

### 3. Add Sensor Parameter Files

Copy your calibrated `.sc1` files into `config/parameters/`:

```
config/parameters/
├── sensor_top.sc1
└── sensor_bottom.sc1
```

### 4. Update Configuration

Edit `config/constants.py`:

```python
SENSOR_TOP_IP = "169.254.58.101"        # your IPs
SENSOR_BOT_IP = "169.254.58.102"
PROFILE_GAP_OFFSET_MM = 249             # physical gap
TARGET_THICKNESS_MM = 2.7               # product spec
THICKNESS_TOLERANCE_MM = 0.050
MM_PER_PROFILE = 1.0416                 # encoder calibration
```

### 5. Run

```bash
python main.py
```

## Common Tasks

### Encoder Upgrade (1000 → 2500 PPR)

Edit `config/constants.py`:

```python
ENCODER_PPR = 2500                      # was 1000
MM_PER_COUNT = 1.00431                  # recalibrated
MM_PER_PROFILE = <new_value>            # measured with reference sheet
```

That's it. All downstream code picks up the new values.

### Adjust Product Specification

```python
TARGET_THICKNESS_MM = 3.0
THICKNESS_TOLERANCE_MM = 0.075
```

### Add a New Sensor (e.g. thermocouple)

1. Create `hardware/thermocouple.py`
2. Instantiate in `services/acquisition.py`
3. Include in metrics signal payload
4. Read in `gui/pages/operator_page.py`

The `Signal(dict)` pattern (already used for env sensor) means adding fields doesn't break existing handlers.

## Migration From Old Codebase

The refactor replaces these old flat files:

| Old file             | New location                                   |
|----------------------|------------------------------------------------|
| `SensorClass.py`     | `hardware/sensor.py`                           |
| `metrology_engine.py`| `metrology/engine.py`                          |
| `length_tracker.py`  | `metrology/length.py`                          |
| `metrology_worker.py`| `services/acquisition.py`                      |
| `main.py` (fat)      | `main.py` (slim) + `gui/main_window.py` + `gui/pages/` + `gui/widgets/` |

All hardcoded constants (`mm_per_profile`, sensor IPs, credentials, ROI values) now live in `config/constants.py`.

## License

[Your License Here]
