# Sensor Parameter Files

Place your calibrated Micro-Epsilon .sc1 files here with these exact names:

- `sensor_top.sc1` — TOP sensor configuration
- `sensor_bottom.sc1` — BOTTOM sensor configuration

## Migration from Old Filenames

If you have files with names like `3_july_top.sc1`, `MasterTop.sc1`, etc., rename them:

```bash
cp 3_july_top.sc1 sensor_top.sc1
cp 3_july_Bottom.sc1 sensor_bottom.sc1
```

## Path Configuration

Paths are configured in `config/constants.py`:

```python
SENSOR_PARAM_TOP = "config/parameters/sensor_top.sc1"
SENSOR_PARAM_BOT = "config/parameters/sensor_bottom.sc1"
```

## Archive

Move old/experimental parameter files to `docs/param_archive/` instead of keeping them here.
