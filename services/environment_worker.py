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
from pymodbus.client import ModbusSerialClient
from pymodbus.exceptions import ModbusIOException

# Poll interval in milliseconds (XY-MD02 and Modbus thermocouples)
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


# ── Modbus Thermocouple worker ────────────────────────────────────────────────

class ModbusThermocoupleWorker(QThread):
    """
    Single QThread that polls ALL MAX31855 thermocouples connected to one STM32
    board over Modbus RTU (USB-RS485 adapter), then fans readings out per
    sensor_id so the GUI slots stay unchanged.

    STM32 register layout (holding registers, FC03):
        Register (i*2 + 0) : Temperature × 100, signed 16-bit
                             e.g. 2550 → 25.50 °C, 65436 → -1.00 °C
        Register (i*2 + 1) : Status code — 0 = OK, non-zero = fault

    Config (all in constants.py):
        TC_MODBUS_PORT     : COM port of the RS-485 adapter
        TC_MODBUS_SLAVE_ID : Modbus slave address of the STM32
        TC_MODBUS_BAUDRATE : Baud rate (must match STM32 firmware)
        TC_MODBUS_COUNT    : Number of thermocouples wired up
        TC_SENSORS         : [(sensor_id, label, stm32_pin, register_index), ...]

    Signals:
        tc_updated(str, float) : sensor_id, temperature °C
        tc_error(str, str)     : sensor_id, error message
    """

    tc_updated = Signal(str, float)   # sensor_id, temperature °C
    tc_error   = Signal(str, str)     # sensor_id, error message

    def __init__(self, port: str, slave_id: int, baudrate: int,
                 sensors: list, parent=None):
        """
        Args:
            port     : COM port string, e.g. "COM10"
            slave_id : Modbus slave address of the STM32
            baudrate : Serial baud rate
            sensors  : list of (sensor_id, label, stm32_pin, register_index)
                       from TC_SENSORS in constants.py
        """
        super().__init__(parent)
        self.port         = port
        self.slave_id     = slave_id
        self.baudrate     = baudrate
        self.sensors      = sensors          # all TC channels
        self.keep_running = True
        self._client: ModbusSerialClient | None = None

    # ── Internal helpers ──────────────────────────────────────────────────────

    def _connect(self) -> bool:
        try:
            self._client = ModbusSerialClient(
                port=self.port,
                baudrate=self.baudrate,
                parity="N",
                stopbits=1,
                bytesize=8,
                timeout=1.0,
            )
            if not self._client.connect():
                self.tc_error.emit("TC_ALL", f"Modbus connect failed on {self.port}")
                return False
            return True
        except Exception as exc:
            self.tc_error.emit("TC_ALL", f"Connect error: {exc}")
            self._client = None
            return False

    def _read_all(self):
        """
        Read all TC registers in one Modbus burst.
        Returns list of (sensor_id, temp_c) for OK channels,
        and emits tc_error for faulted channels.
        """
        if not self.sensors:
            return []

        # Total registers needed = highest index * 2 + 2
        max_index   = max(reg_idx for _, _, _, reg_idx in self.sensors)
        reg_count   = (max_index + 1) * 2
        response    = None

        try:
            try:
                response = self._client.read_holding_registers(
                    address=0, count=reg_count, slave=self.slave_id)
            except TypeError:
                try:
                    response = self._client.read_holding_registers(
                        address=0, count=reg_count, device_id=self.slave_id)
                except TypeError:
                    response = self._client.read_holding_registers(
                        address=0, count=reg_count, unit=self.slave_id)
        except ModbusIOException as exc:
            for sensor_id, _, _, _ in self.sensors:
                self.tc_error.emit(sensor_id, f"Modbus IO error: {exc}")
            return []
        except Exception as exc:
            for sensor_id, _, _, _ in self.sensors:
                self.tc_error.emit(sensor_id, f"Read error: {exc}")
            return []

        if response is None or response.isError():
            for sensor_id, _, _, _ in self.sensors:
                self.tc_error.emit(sensor_id, "No response from STM32")
            return []

        results = []
        for sensor_id, _label, _pin, reg_idx in self.sensors:
            raw_temp = response.registers[reg_idx * 2]
            status   = response.registers[reg_idx * 2 + 1]

            if status != 0:
                self.tc_error.emit(sensor_id, f"MAX31855 fault (code {status})")
                continue

            # Convert signed 16-bit (handles sub-zero temperatures)
            if raw_temp > 32767:
                raw_temp -= 65536
            temp_c = raw_temp / 100.0
            results.append((sensor_id, temp_c))

        return results

    # ── QThread entry ─────────────────────────────────────────────────────────

    def run(self):
        if not self._connect():
            return

        while self.keep_running:
            readings = self._read_all()
            for sensor_id, temp_c in readings:
                self.tc_updated.emit(sensor_id, temp_c)

            elapsed = 0
            while elapsed < ENV_POLL_MS and self.keep_running:
                self.msleep(200)
                elapsed += 200

        if self._client:
            self._client.close()