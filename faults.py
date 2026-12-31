"""Faults tab: active fault codes from J1939 DM1 messages (PGN 65226)."""
from bisect import bisect_right
from datetime import datetime
from tkinter import ttk

DM1, TP_CM, TP_DT = 0xFECA, 0xEC00, 0xEB00  # PGNs; TP = messages longer than 8 bytes
SILENT_AFTER = 5  # seconds; DM1 normally comes every second
LAMPS = ((6, "MIL"), (4, "Red stop"), (2, "Amber warning"), (0, "Protect"))
UNITS = {0x00: "Engine", 0x03: "Transmission", 0x0B: "Brakes", 0x27: "Machine controller",
         0x3D: "Exhaust aftertreatment"}
FMI = {
    0: "Too high, most severe", 1: "Too low, most severe", 2: "Erratic or incorrect data",
    3: "Voltage too high or shorted high", 4: "Voltage too low or shorted low",
    5: "Current too low or open circuit", 6: "Current too high or shorted to ground",
    7: "Mechanical system not responding", 8: "Abnormal frequency or pulse width",
    9: "Abnormal update rate", 10: "Abnormal rate of change", 11: "Cause not known",
    12: "Faulty device or component", 13: "Out of calibration", 14: "Special instructions",
    15: "Too high, least severe", 16: "Too high, moderately severe",
    17: "Too low, least severe", 18: "Too low, moderately severe",
    19: "Received network data in error", 20: "Data drifted high", 21: "Data drifted low",
    31: "Condition exists"}
# Common engine SPNs only; for others use the engine maker's fault code list.
SPN = {
    84: "Vehicle speed", 91: "Accelerator pedal position", 94: "Fuel delivery pressure",
    96: "Fuel level", 97: "Water in fuel", 100: "Engine oil pressure",
    102: "Intake manifold pressure", 105: "Intake manifold temperature",
    108: "Barometric pressure", 110: "Engine coolant temperature", 111: "Coolant level",
    157: "Fuel rail pressure", 168: "Battery voltage", 174: "Fuel temperature",
    175: "Engine oil temperature", 190: "Engine speed", 639: "J1939 network 1",
    1761: "DEF / AdBlue tank level", 3251: "DPF differential pressure"}


def split_id(can_id):
    """Return (PGN, source address, destination address) of a 29-bit ID."""
    pgn, source = can_id >> 8 & 0x3FFFF, can_id & 0xFF
    if pgn >> 8 & 0xFF < 240:  # the low byte is a destination, not part of the PGN
        return pgn & 0x3FF00, source, pgn & 0xFF
    return pgn, source, 0xFF


def parse_dm1(data):
    """Return (lamp text, {(spn, fmi, old format): occurrence count})."""
    lamps = ", ".join(name for bit, name in LAMPS if data[0] >> bit & 3 == 1)
    codes = {}
    for i in range(2, len(data) - 3, 4):
        a, b, c, d = data[i:i + 4]
        spn, fmi = a | b << 8 | c >> 5 << 16, c & 0x1F
        if (spn, fmi) not in ((0, 0), (0x7FFFF, 31)):  # no fault, or unused bytes
            codes[spn, fmi, bool(d & 0x80)] = d & 0x7F
    return lamps, codes


class Dm1Reader:
    """Collects DM1 reports, also those sent in several packets."""

    def __init__(self):
        self.times = []
        self.reports = []  # (source address, lamp text, codes), one per time
        self._transfers = {}  # (source, destination) -> [size, packet count, {number: 7 bytes}]

    def feed(self, msg):
        if not msg.is_extended_id or msg.is_remote_frame:
            return
        pgn, source, destination = split_id(msg.arbitration_id)
        data = bytes(msg.data)
        if pgn == DM1 and len(data) >= 6:
            self._report(msg.timestamp, source, data)
        elif pgn == TP_CM and len(data) == 8 and data[0] in (16, 32):  # start of a long message
            self._transfers.pop((source, destination), None)
            if int.from_bytes(data[5:8], "little") == DM1:
                size = int.from_bytes(data[1:3], "little")
                if data[3] == (size + 6) // 7 and size >= 6:
                    self._transfers[source, destination] = [size, data[3], {}]
        elif pgn == TP_DT and len(data) == 8 and (source, destination) in self._transfers:
            size, count, packets = self._transfers[source, destination]
            packets[data[0]] = data[1:]
            if all(number in packets for number in range(1, count + 1)):
                del self._transfers[source, destination]
                whole = b"".join(packets[number] for number in range(1, count + 1))
                self._report(msg.timestamp, source, whole[:size])

    def _report(self, when, source, data):
        self.times.append(when)
        self.reports.append((source, *parse_dm1(data)))

    def state(self, count):
        """Return ({source: (last time, lamps, codes)}, faults) after the first count reports.

        faults: {(source, spn, fmi, old format): [first seen, last seen, occurrence count]}
        """
        latest, faults = {}, {}
        for when, (source, lamps, codes) in zip(self.times[:count], self.reports[:count]):
            latest[source] = when, lamps, codes
            for code, occurrences in codes.items():
                row = faults.setdefault((source, *code), [when, when, 0])
                row[1:] = when, occurrences
        return latest, faults


def unit_name(source):
    return f"{UNITS[source]} ({source:02X})" if source in UNITS else f"Address {source:02X}"


class FaultView:
    def __init__(self, app, frame, table):
        self.app = app
        self.frame = frame
        self.reader = Dm1Reader()
        self.loaded_for = None
        self.seen = 0  # live: number of the last message read
        self.counted = -1  # number of reports in self.latest and self.faults
        self.latest, self.faults = {}, {}
        self.summary = ttk.Label(frame, padding=6)
        self.summary.pack(fill="x")
        self.tree = table(frame, 12, {
            "#0": ("Control unit", 200), "state": ("State", 80), "spn": ("SPN", 60),
            "fmi": ("FMI", 40), "component": ("Component", 170), "fault": ("Fault", 230),
            "count": ("Count", 50), "first": ("First seen", 90), "last": ("Last seen", 90)})
        self.tree.tag_configure("active", background="#ffe9a8", foreground="black")

    def load(self):
        """Read new messages. Runs on every refresh, so no live DM1 is missed on other tabs."""
        source = self.app.source
        if source is not self.loaded_for:
            self.loaded_for, self.reader, self.seen, self.counted = source, Dm1Reader(), 0, -1
            for msg in getattr(source, "frames", ()):
                self.reader.feed(msg)
        if hasattr(source, "recent"):
            messages, first = source.recent()
            for msg in messages[max(0, self.seen + 1 - first):]:
                self.reader.feed(msg)
            self.seen = first + len(messages) - 1

    def draw(self):
        self.load()
        source = self.app.source
        if source is None:
            self.summary["text"] = "Open a trace or connect to see the fault codes."
            return
        if hasattr(source, "frames"):
            now = source.frames[source.position - 1].timestamp
        else:
            now = datetime.now().timestamp()
        count = bisect_right(self.reader.times, now) if hasattr(source, "frames") else len(
            self.reader.times)
        if count != self.counted:
            self.counted = count
            self.latest, self.faults = self.reader.state(count)

        active = 0
        rows = []
        for key, (first, last, occurrences) in self.faults.items():
            unit, spn, fmi, old_format = key
            seen, _lamps, codes = self.latest[unit]
            silent = now - seen > SILENT_AFTER
            state = "Not active" if key[1:] not in codes else "No update" if silent else "ACTIVE"
            active += state == "ACTIVE"
            rows.append((state != "ACTIVE", state != "No update", key, (
                state, f"{spn}{' ?' if old_format else ''}", fmi, SPN.get(spn, ""),
                FMI.get(fmi, "Reserved"), occurrences if occurrences != 127 else "",
                self.clock(first), self.clock(last))))
        names = []
        for *_order, key, values in sorted(rows):
            row = "-".join(map(str, key))
            names.append(row)
            if not self.tree.exists(row):
                self.tree.insert("", "end", row)
            self.tree.item(row, text=unit_name(key[0]), values=values,
                           tags=("active",) if values[0] == "ACTIVE" else ())
            self.tree.move(row, "", "end")
        self.tree.delete(*set(self.tree.get_children()) - set(names))

        lines = []
        for unit, (seen, lamps, codes) in sorted(self.latest.items()):
            text = f"{len(codes)} active" if codes else "no active faults"
            text += f", lamps: {lamps or 'off'}"
            if now - seen > SILENT_AFTER:
                text += f", NO UPDATE since {self.clock(seen)}"
            lines.append(f"{unit_name(unit)}: {text}")
        if any(key[3] for key in self.faults):
            lines.append("SPN with ? uses an old J1939 format, so the SPN number may be wrong.")
        self.summary["text"] = "\n".join(lines) or "No DM1 fault message received yet."
        self.app.tabs.tab(self.frame, text=f"Faults ({active})" if active else "Faults")

    def clock(self, when):
        return f"{datetime.fromtimestamp(when, self.app.source.timezone):%H:%M:%S}"
