"""Connection to the wireless CAN logger (esp32_can_logger). Receives only."""
import calendar
import random
import select
import socket
import struct
import time

import can

PORT = 3333
VERSION = 1
# type, flags, dlc, battery voltage in 20 mV (status only), id, device time in us, sequence number, data
RECORD = struct.Struct("<BBBBIQI8s")
FRAME, STATUS, HELLO, ERROR = 1, 2, 3, 4
ERRORS = {1: "Another laptop is using the wireless logger.",
          2: "The wireless logger supports 125000, 250000, 500000 and 1000000 bit/s."}
QOVERRUN = 0x40  # PCAN status bit for lost messages
# Typical for a 3.7 V lithium battery with a small load: volts, percent.
BATTERY_LEVELS = ((3.0, 0), (3.3, 3), (3.5, 10), (3.65, 25), (3.75, 45), (3.85, 65), (4.0, 85), (4.15, 100))


def battery_percent(volts):
    """Estimate the charge from the voltage. While charging it reads too high."""
    if volts <= BATTERY_LEVELS[0][0]:
        return 0
    for (low, start), (high, end) in zip(BATTERY_LEVELS, BATTERY_LEVELS[1:]):
        if volts <= high:
            return round(start + (volts - low) / (high - low) * (end - start))
    return 100


class WirelessBus:
    """Looks like a python-can bus to the Recorder. Reconnects by itself."""

    def __init__(self, host, bitrate, port=PORT):
        self._address = (host, port)
        self._bitrate = bitrate
        self._session = random.randrange(1, 2**31)  # lets the device continue after a dropout
        self._socket = None
        self._closed = False
        self._buffer = b""
        self._offset = 0  # read position in the buffer
        self._boot = None
        self._base = 0.0  # PC time at which the device started
        self._last_seq = None
        self._code = 0
        self._lost_at = -10.0
        self._next_try = self._next_ack = self._heard = 0.0
        self.lost = 0
        self.restarts = 0
        self.card = "Not known yet"
        self.card_failed = False
        self.card_lost = 0
        self.battery = "Not measured"
        self.battery_low = False
        self._connect()

    @property
    def problem(self):
        return "" if self._socket else "Wi-Fi link lost, reconnecting"

    def _connect(self):
        try:
            sock = socket.create_connection(self._address, timeout=1.5)
        except OSError as exc:
            raise OSError(f"No wireless logger at {self._address[0]}. Is the laptop connected to "
                          f"its Wi-Fi?\n({exc})") from exc
        try:
            now = time.time()
            local = calendar.timegm(time.localtime(now))  # the device has no clock of its own
            sock.sendall(f"START {self._bitrate} {self._session} {self._last_seq or 0} "
                         f"{local} {int(now % 1 * 1000)}\n".encode())
            data = b""
            while len(data) < RECORD.size:
                part = sock.recv(RECORD.size - len(data))
                if not part:
                    raise OSError("The wireless logger closed the connection.")
                data += part
            kind, _, _, _, number, micros, _, payload = RECORD.unpack(data)
            if kind == ERROR:
                raise OSError(ERRORS.get(number, f"The wireless logger reports error {number}."))
            if kind != HELLO or number != VERSION:
                raise OSError("This is not a CAN logger, or its firmware has another version.")
        except OSError:
            sock.close()
            raise
        boot = payload[4:]
        if boot != self._boot:  # first connection, or the device restarted
            self.restarts += self._boot is not None
            self._boot = boot
            self._base = time.time() - micros / 1e6
            self._last_seq = None
        self._buffer = b""
        self._offset = 0
        self._heard = time.monotonic()
        self._next_ack = 0.0
        self._socket = sock

    def _drop(self):
        self._socket.close()
        self._socket = None
        self._code = 0
        self._next_try = 0.0

    def recv(self, timeout):
        """Return the next CAN message, or None after timeout seconds."""
        deadline = time.monotonic() + timeout
        while not self._closed:
            while len(self._buffer) - self._offset >= RECORD.size:
                record = self._buffer[self._offset:self._offset + RECORD.size]
                self._offset += RECORD.size
                if msg := self._read(record):
                    return msg
            now = time.monotonic()
            if now >= deadline:
                return None
            if self._socket is None:
                self._reconnect(now, deadline)
                continue
            try:
                if now >= self._next_ack:  # the device keeps messages until this confirms them
                    self._socket.sendall(f"ACK {self._last_seq or 0}\n".encode())
                    self._next_ack = now + 0.1
                if select.select([self._socket], [], [], min(0.1, deadline - now))[0]:
                    data = self._socket.recv(65536)
                    if not data:
                        raise OSError("closed")
                    self._buffer = self._buffer[self._offset:] + data
                    self._offset = 0
                    self._heard = time.monotonic()
                elif now - self._heard > 3:  # the device reports its status twice a second
                    raise OSError("silent")
            except OSError:
                self._drop()
        return None

    def _reconnect(self, now, deadline):
        if now < self._next_try:
            time.sleep(min(0.05, deadline - now))
            return
        try:
            self._connect()
        except OSError:
            self._next_try = time.monotonic() + 1

    def _read(self, record):
        kind, flags, dlc, battery, number, micros, seq, data = RECORD.unpack(record)
        if kind not in (FRAME, STATUS):
            return None
        if self._last_seq is not None:
            step = (seq - self._last_seq) % 2**32
            if step >= 2**31 or kind == FRAME and step == 0:
                return None  # sent twice around a dropout
            missing = step - (kind == FRAME)
            if missing:
                self.lost += missing
                self._lost_at = time.monotonic()
        self._last_seq = seq
        if kind == STATUS:
            self._code = number
            self.card_lost, file_number = struct.unpack("<II", data)
            self.card_failed = flags == 2
            volts = battery * 0.02
            percent = battery_percent(volts)
            self.battery = f"about {percent} % ({volts:.2f} V)" if battery else "Not measured"
            self.battery_low = bool(battery) and percent <= 10
            self.card = {0: "No card", 1: f"Recording CAN_{file_number:04d}.trc" if file_number
                         else "Ready"}.get(flags, "ERROR: full, removed or broken")
            return None
        remote = bool(flags & 2)
        return can.Message(arbitration_id=number, is_extended_id=bool(flags & 1),
                           is_remote_frame=remote, dlc=dlc, data=None if remote else data[:dlc],
                           timestamp=self._base + micros / 1e6)

    def status(self):
        """Return PCAN status bits, so bus warnings are recorded like with a PCAN dongle."""
        return self._code | (QOVERRUN if time.monotonic() - self._lost_at < 1 else 0)

    def shutdown(self):
        self._closed = True
        if self._socket:
            self._socket.close()
            self._socket = None
