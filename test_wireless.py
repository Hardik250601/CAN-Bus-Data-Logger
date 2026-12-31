"""Self-check of wireless.py with a simulated logger. Run: python test_wireless.py"""
import re
import socket
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

import can

from can_recorder import Recorder
from wireless import ERROR, FRAME, HELLO, RECORD, STATUS, WirelessBus, battery_percent


class FakeLogger:
    """Speaks the protocol of esp32_can_logger.ino."""

    def __init__(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.starts = []
        self.boot = b"AAAA"
        self.refuse = 0
        self.client = None
        self.ready = threading.Event()
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            line = client.makefile().readline().split()
            self.starts.append(line)
            if self.refuse:
                client.sendall(RECORD.pack(ERROR, 0, 0, 0, self.refuse, 0, 0, bytes(8)))
                client.close()
                continue
            client.sendall(RECORD.pack(HELLO, 0, 0, 0, 1, 5_000_000, 0, bytes(4) + self.boot))
            self.client = client
            self.ready.set()

    def frame(self, seq, micros, can_id=0x18FEF100, flags=1, data=b"\x01\x02"):
        self.client.sendall(RECORD.pack(FRAME, flags, len(data), 0, can_id, micros, seq, data.ljust(8, b"\0")))

    def status(self, seq, code=0, card=0, card_lost=0, file_number=0, battery=0):
        self.client.sendall(RECORD.pack(STATUS, card, 0, battery, code, 6_000_000, seq,
                                        card_lost.to_bytes(4, "little") + file_number.to_bytes(4, "little")))

    def cut(self):
        self.ready.clear()
        self.client.shutdown(socket.SHUT_RDWR)
        self.client.close()


def main():
    logger = FakeLogger()
    for code, text in ((1, "Another laptop"), (2, "supports")):
        logger.refuse = code
        try:
            WirelessBus("127.0.0.1", 250000, logger.port)
            raise AssertionError("not refused")
        except OSError as exc:
            assert text in str(exc)
    logger.refuse = 0

    bus = WirelessBus("127.0.0.1", 250000, logger.port)
    assert logger.ready.wait(2) and logger.starts[-1][:2] == ["START", "250000"]
    assert bus.recv(0.05) is None
    offset = datetime.now().timestamp() - (datetime.now() - datetime(1970, 1, 1)).total_seconds()
    assert abs(int(logger.starts[-1][4]) + offset - time.time()) < 3  # local time
    for card, text in ((0, "No card"), (1, "Recording CAN_0012.trc"), (2, "ERROR")):
        logger.status(0, 0, card, 7, 12)
        bus.recv(0.1)
        assert text in bus.card and bus.card_lost == 7 and bus.card_failed == (card == 2)

    # Battery: 0 means not measured (also older firmware), low from 10 % down.
    assert [battery_percent(v) for v in (2.5, 3.0, 3.5, 3.8, 4.15, 4.3)] == [0, 0, 10, 55, 100, 100]
    for battery, text, low in ((0, "Not measured", False), (200, "about 85 % (4.00 V)", False),
                               (174, "about 9 % (3.48 V)", True)):
        logger.status(0, battery=battery)
        bus.recv(0.1)
        assert bus.battery == text and bus.battery_low == low, bus.battery

    # Times come from the device, also when Wi-Fi delivers late.
    logger.frame(1, 5_100_000)
    time.sleep(0.3)
    logger.frame(2, 5_110_000, 0x123, 0)
    logger.client.sendall(RECORD.pack(FRAME, 2, 3, 0, 0x124, 5_120_000, 3, bytes(8)))
    first, second, remote = (bus.recv(1) for _ in range(3))
    assert first.is_extended_id and bytes(first.data) == b"\x01\x02"
    assert abs(first.timestamp - time.time()) < 1
    assert abs(second.timestamp - first.timestamp - 0.01) < 1e-5 and not second.is_extended_id
    assert remote.is_remote_frame and remote.dlc == 3

    # A record split over two packets.
    raw = RECORD.pack(FRAME, 1, 1, 0, 0x18FEF100, 5_130_000, 4, b"\x07" + bytes(7))
    logger.client.sendall(raw[:10])
    assert bus.recv(0.1) is None
    logger.client.sendall(raw[10:])
    assert bytes(bus.recv(1).data) == b"\x07" and bus.lost == 0

    # Gaps count as lost, seen in a frame or in the status.
    logger.frame(8, 5_140_000)
    assert bus.recv(1) and bus.lost == 3 and bus.status() == 0x40
    logger.status(10, 0x4)
    assert bus.recv(0.2) is None and bus.lost == 5 and bus.status() == 0x44

    # Dropout: same session, times go on, missing messages are counted.
    logger.cut()
    assert bus.recv(0.02) is None
    end = time.time() + 4
    while not logger.ready.is_set() and time.time() < end:
        bus.recv(0.1)
    assert logger.starts[-1][:3] == logger.starts[-2][:3] and not bus.problem
    assert logger.starts[-1][3] == "10"  # continue after message 10
    logger.frame(10, 5_200_000)  # a repeated message is ignored
    assert bus.recv(0.1) is None and bus.lost == 5
    logger.frame(12, 5_240_000)
    later = bus.recv(1)
    assert abs(later.timestamp - first.timestamp - 0.14) < 1e-5 and bus.lost == 6

    # Device restart: its clock and counter begin again, that is not a loss.
    logger.boot = b"BBBB"
    logger.cut()
    end = time.time() + 4
    while not logger.ready.is_set() and time.time() < end:
        bus.recv(0.1)
    logger.frame(1, 5_010_000)
    assert abs(bus.recv(1).timestamp - time.time()) < 1 and (bus.lost, bus.restarts) == (6, 1)

    # Through the Recorder into a .trc file.
    time.sleep(1.1)  # the warning about the lost messages above has ended
    recorder = Recorder(bus, "WiFi 192.168.4.1", 250000)
    with tempfile.TemporaryDirectory() as folder:
        trace = Path(folder, "wifi.trc")
        recorder.start(str(trace))
        for number in range(2, 302):
            logger.frame(number, 5_010_000 + number * 1000)
        logger.status(301, 0x4)
        time.sleep(0.6)
        assert recorder.received == 300 and recorder.errors == 0, recorder.last_error
        assert recorder.details()["Wi-Fi link"] == "OK"
        logger.status(301, 0x4, battery=170)
        time.sleep(0.3)
        assert "LOGGER BATTERY LOW" in recorder.status_text()
        assert recorder.details()["Logger battery"] == "about 6 % (3.40 V)", recorder.details()
        logger.server.close()  # no way back: the app must show the lost link and still close
        logger.cut()
        time.sleep(0.4)
        assert "WI-FI LINK LOST" in recorder.status_text()
        begin = time.time()
        recorder.close()
        assert time.time() - begin < 3
        frames = list(can.LogReader(str(trace)))
        assert len(frames) == 300
        gaps = [b.timestamp - a.timestamp for a, b in zip(frames, frames[1:])]
        assert all(abs(gap - 0.001) < 1e-5 for gap in gaps)
        assert re.search(r"Warng FFFFFFFF -  4    00 00 00 04 BUSLIGHT", trace.read_text())
    print("OK")


if __name__ == "__main__":
    main()
