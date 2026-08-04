"""
services/environment_worker.py — XY-MD02 temperature & humidity polling thread,
plus ThermocoupleWorker for STM32-based serial thermocouple readers.

Supports multiple sensor instances via sensor_id. Each instance runs as an
independent QThread and emits its signal with sensor_id so the GUI can route
updates to the correct display slot.

Hardware — XY-MD02 per sensor:
    Sensor       : XY-MD02 RS-485 Modbus RTU
    Function code: FC04, registers 1-2, divide-by-100 scaling
    Adapter      : CH340 USB-to-RS485

Hardware — Thermocouple per sensor:
    Sensor       : STM32 microcontroller reading K-type thermocouple
    Interface    : USB-CDC serial (virtual COM port)
    Protocol     : Plain ASCII line  →  readline() → decode → float
    Baud rate    : 115200, 8N1
    Data format  : one float per line, e.g. "25.63\r\n"
"""

import serial
from PySide6.QtCore import QThread, Signal
import minimalmodbus

# Poll interval in milliseconds (XY-MD02)
ENV_POLL_MS = 2000

# Read timeout for thermocouple serial port (seconds)
TC_SERIAL_TIMEOUT_S = 2.0


# ── XY-MD02 worker ────────────────────────────────────────────────────────────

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

    # ── FUTURE: thermocouple support via env_updated ──────────────────────────
    # When a proper DAQ interface (SPI MAX31855 / USB DAQ / Modbus RTU) is
    # confirmed, merge thermocouple data into a fourth arg on env_updated and
    # add a _read_thermocouple() method here.


# ── Thermocouple worker ───────────────────────────────────────────────────────

class ThermocoupleWorker(QThread):
    """
    QThread that reads one STM32-based thermocouple sensor over USB-CDC serial
    and emits tc_updated on every valid line received.

    The STM32 firmware continuously sends one ASCII float per line:
        "25.63\\r\\n"
    This worker blocks on readline() (up to TC_SERIAL_TIMEOUT_S) so no
    busy-polling is needed; the thread wakes only when data arrives.

    Signals:
        tc_updated(str, float) : sensor_id, temperature °C
        tc_error(str, str)     : sensor_id, error message

    Registry  (configured in constants.py):
        TC_SENSORS = [
            ("TC_1", "COM6",  True),   # ← active, hardware present
            ("TC_2", "COM9",  False),  # ← stubbed — CONNECT WHEN HARDWARE ARRIVES
            ("TC_3", "COM10", False),  # ← stubbed — CONNECT WHEN HARDWARE ARRIVES
            ("TC_4", "COM11", False),  # ← stubbed — CONNECT WHEN HARDWARE ARRIVES
        ]
    """

    tc_updated = Signal(str, float)   # sensor_id, temperature °C
    tc_error   = Signal(str, str)     # sensor_id, error message

    def __init__(self, sensor_id: str, port: str,
                 baudrate: int = 115200, parent=None):
        super().__init__(parent)
        self.sensor_id    = sensor_id
        self.port         = port
        self.baudrate     = baudrate
        self.keep_running = True
        self._serial: serial.Serial | None = None

    # ── Internal helpers ─────────────────────────────────────────────────────

    def _connect(self) -> bool:
        try:
            self._serial = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                bytesize=8,
                parity="N",
                stopbits=1,
                timeout=TC_SERIAL_TIMEOUT_S,
            )
            # Flush any stale buffered data that accumulated before open
            self._serial.reset_input_buffer()
            return True
        except Exception as exc:
            self.tc_error.emit(self.sensor_id, f"Connect failed: {exc}")
            self._serial = None
            return False

    def _read_line(self) -> float | None:
     try:
        raw = self._serial.readline()
        if not raw:
            return None
        text = raw.decode(errors="ignore").strip()
        if not text:
            return None

        # Handle fault lines from STM32
        if "fault" in text.lower() or "open" in text.lower():
            self.tc_error.emit(self.sensor_id, text)
            return None

        # Format: "Temperature: 29.25 °C"
        if ":" in text:
            text = text.split(":")[1]   # → " 29.25 °C"

        # Strip any non-numeric suffix (°C, C, etc.)
        text = text.strip().split()[0]  # → "29.25"

        return float(text)

     except ValueError:
        return None
     except Exception as exc:
        self.tc_error.emit(self.sensor_id, f"Read error: {exc}")
        return None

    # ── QThread entry ────────────────────────────────────────────────────────

    def run(self):
        if not self._connect():
            return

        consecutive_failures = 0
        MAX_CONSECUTIVE_FAILURES = 30

        while self.keep_running:
            temp = self._read_line()

            if temp is not None:
                consecutive_failures = 0
                self.tc_updated.emit(self.sensor_id, temp)
            else:
                consecutive_failures += 1
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    self.tc_error.emit(
                        self.sensor_id,
                        f"No data for {consecutive_failures} consecutive reads",
                    )
                    consecutive_failures = 0   # Reset — keep trying; don't exit

            # Allow keep_running check without blocking when serial is silent
            # (readline already blocks up to TC_SERIAL_TIMEOUT_S; no extra sleep needed)

        # Clean shutdown
        if self._serial and self._serial.is_open:
            self._serial.close()