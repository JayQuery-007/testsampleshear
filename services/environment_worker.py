"""
services/environment_worker.py — XY-MD02 temperature & humidity polling thread.

Supports multiple sensor instances via sensor_id. Each instance runs as an
independent QThread and emits env_updated with its sensor_id so the GUI can
route updates to the correct display slot.

Hardware per sensor:
    Sensor       : XY-MD02 RS-485 Modbus RTU
    Function code: FC04, registers 1-2, divide-by-100 scaling
    Adapter      : CH340 USB-to-RS485
"""

import minimalmodbus
from PySide6.QtCore import QThread, Signal

# Poll interval in milliseconds
ENV_POLL_MS = 2000


class EnvironmentWorker(QThread):
    """
    QThread that polls one XY-MD02 sensor and emits env_updated every
    ENV_POLL_MS milliseconds.

    Signals:
        env_updated(str, float, float) : sensor_id, temperature °C, humidity %RH
        env_error(str, str)            : sensor_id, error message
    """

    env_updated = Signal(str, float, float)   # sensor_id, temp, humidity
    env_error   = Signal(str, str)            # sensor_id, message

    def __init__(self, sensor_id: str, port: str, slave_address: int = 1,
                 baudrate: int = 9600, parent=None):
        super().__init__(parent)
        self.sensor_id     = sensor_id
        self.port          = port
        self.slave_address = slave_address
        self.baudrate      = baudrate
        self.keep_running  = True
        self._instrument   = None

    # ── Internal helpers ─────────────────────────────────────────────────────

    def _connect(self) -> bool:
        try:
            inst = minimalmodbus.Instrument(self.port, self.slave_address)
            inst.serial.baudrate      = self.baudrate
            inst.serial.bytesize      = 8
            inst.serial.stopbits      = 1
            inst.serial.parity        = "N"
            inst.serial.timeout       = 1.0
            inst.serial.write_timeout = 1.0
            inst.debug = False
            self._instrument = inst
            return True
        except Exception as exc:
            self.env_error.emit(self.sensor_id, f"Connect failed: {exc}")
            self._instrument = None
            return False

    def _read_once(self):
        """Returns (temp, humidity) or (None, None) on error."""
        try:
            raw = self._instrument.read_registers(
                registeraddress=1,
                number_of_registers=2,
                functioncode=4,
            )
            return raw[0] / 100.0, raw[1] / 100.0
        except Exception as exc:
            self.env_error.emit(self.sensor_id, f"Read error: {exc}")
            return None, None

    # ── QThread entry ────────────────────────────────────────────────────────

    def run(self):
        if not self._connect():
            return

        while self.keep_running:
            temp, humidity = self._read_once()
            if temp is not None:
                self.env_updated.emit(self.sensor_id, temp, humidity)

            elapsed = 0
            while elapsed < ENV_POLL_MS and self.keep_running:
                self.msleep(200)
                elapsed += 200

        if self._instrument and self._instrument.serial.is_open:
            self._instrument.serial.close()

    # ── FUTURE: thermocouple support ─────────────────────────────────────────
    # def _read_thermocouples(self): ...
    # Merge into env_updated signal dict when DAQ interface is determined.