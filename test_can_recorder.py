"""Self-check without PCAN hardware. Run: python test_can_recorder.py"""
import re
import tempfile
import time
import tkinter as tk
from pathlib import Path

import can
from can.interfaces.virtual import VirtualBus

import can_recorder
from can_recorder import App, Playback, TransmitDialog, decode, load_sym, parse_transmit, set_signal
from changes import clock_jumps, find_changes
from faults import Dm1Reader, parse_dm1, split_id
from signal_graph import fit_scale, reduce_points
from validation import LimitDialog

SYM = """FormatVersion=6.0 // Do not edit this line!
Title="Test"

{ENUMS}
Enum=Gear(0="Neutral", 1="Forward")

{SIGNALS}
Sig=Speed unsigned 16 /u:rpm /f:0.125
Sig=Gear unsigned 8 /e:Gear

{SENDRECEIVE}

[Engine]
ID=18FEF100h
Type=Extended
Len=8
Sig=Speed 0
Sig=Gear 16
"""

SYM_MIXED = """FormatVersion=6.0 // test
Title="Mixed"

{SENDRECEIVE}

[Mixed]
ID=100h
Len=8
Var=Little unsigned 4,4
Var=Signed signed 8,8 /f:0.5 /o:-10
Var=Motorola unsigned 16,16 -m
Var=Real float 32,32
"""

SYM_SECOND = """FormatVersion=6.0 // test
Title="Second"

{SENDRECEIVE}

[Extra]
ID=123h
Len=1
Var=Level unsigned 0,8

[OtherEngine]
ID=18FEF100h
Type=Extended
Len=8
Var=Speed unsigned 0,16
"""

SYM5 = """FormatVersion=5.0
Title=Engine_CAN
{ENUMS} //-----
enum Gear(0="Neutral",1="On // off")
{SENDRECEIVE} //-----
[Engine Signal]
// @AppState=1
ID=CF00400h // Engine speed
Type=Extended
CycleTime=20
DLC=8
VAR=Speed unsigned 24,16 /f:0.125000 /o:0 /u:"[rpm]" /d:0 /min:0 /max:8031 \t// @DESCR: /o:0
VAR=Gear unsigned 0,2 /e:Gear
"""


class WarningBus(VirtualBus):
    code = 0

    def status(self):
        return self.code


def dm1_frame(can_id, data, when):
    return can.Message(arbitration_id=can_id, is_extended_id=True, data=bytes.fromhex(data), timestamp=when)


def check_faults():
    assert split_id(0x18FECA00) == (0xFECA, 0x00, 0xFF)
    assert split_id(0x1CECFF3D) == (0xEC00, 0x3D, 0xFF)
    # SPN 1208, FMI 3, count 10 is the usual J1939-73 example: B8 04 03 0A.
    assert parse_dm1(bytes.fromhex("04 FF B8 04 03 0A FF FF")) == (
        "Amber warning", {(1208, 3, False): 10})
    assert parse_dm1(bytes.fromhex("00 FF 00 00 00 00 FF FF")) == ("", {})  # as in the real trace
    # Highest SPN bits sit in the top 3 bits of the FMI byte: 520192 = 7F000h.
    assert parse_dm1(bytes.fromhex("50 FF 00 F0 FF 81 FF FF")) == (
        "MIL, Red stop", {(520192, 31, True): 1})

    start = "20 0A 00 02 FF CA FE 00"  # 10 bytes in 2 packets: two faults
    first, second = "01 04 FF 64 00 01 02 6E", "02 00 00 05 FF FF FF FF"
    both = {(100, 1, False): 2, (110, 0, False): 5}
    for packets, expected in (((first, second), [(0, "Amber warning", both)]),
                              ((second, first), [(0, "Amber warning", both)]),
                              ((first,), []), ((second,), [])):
        reader = Dm1Reader()
        reader.feed(dm1_frame(0x18ECFF00, start, 1))
        reader.feed(dm1_frame(0x18EBFF03, second, 1))  # another unit must not disturb it
        for data in packets:
            reader.feed(dm1_frame(0x18EBFF00, data, 1))
        assert reader.reports == expected, packets


def pump(root, seconds):
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.01)


def main():
    check_faults()
    with tempfile.TemporaryDirectory() as folder:
        sym, trace = Path(folder, "test.sym"), Path(folder, "out.trc")
        sym.write_text(SYM, encoding="cp1252")
        old = Path(folder, "old.sym")
        old.write_text(SYM5, encoding="cp1252")
        engine = load_sym(old)[(0xCF00400, True)]
        assert engine.name == "Engine Signal"
        values = {n: (v, u) for n, v, u in decode(engine, [1, 0, 0, 0x40, 0x1F, 0, 0, 0])}
        assert float(values["Speed"][0]) == 1000 and values["Speed"][1] == "[rpm]"
        assert values["Gear"][0] == "On // off"

        # Changing one signal must leave every other bit alone.
        old.write_text(SYM_MIXED, encoding="cp1252")
        mixed = load_sym(old)[(0x100, False)]
        for start in (bytes(8), b"\xff" * 4 + bytes(4), bytes(range(0x11, 0x19))):
            for name, text, expected in (("Little", "10", 10), ("Signed", "-20,5", -20.5),
                                         ("Motorola", "4660", 4660), ("Real", "1.5", 1.5)):
                before = mixed.decode(start)
                changed = set_signal(mixed, start, name, text)
                assert mixed.decode(changed) == {**before, name: expected}, (name, start)
                assert changed[0] & 0x0F == start[0] & 0x0F  # bits without a signal
        assert set_signal(mixed, bytes(8), "Motorola", "4660")[2:4] == b"\x12\x34"
        assert set_signal(engine, bytes(8), "Gear", "On // off")[0] == 1
        for name, text in (("Little", "16"), ("Little", "-1"), ("Little", "abc"), ("Little", "nan")):
            try:
                set_signal(mixed, bytes(8), name, text)
            except ValueError:
                continue
            raise AssertionError(f"accepted {name}={text}")

        can_recorder.SETTINGS = Path(folder, "settings.json")
        root = tk.Tk()
        root.withdraw()
        app = App(root)
        app.set_sym(str(sym))
        sender = can.Bus(interface="virtual", channel="test")
        app.attach(can.Bus(interface="virtual", channel="test"), "PCAN_USBBUS1", 250000)
        app.recorder.start(str(trace))

        payload = bytes([0x40, 0x1F, 1, 0, 0, 0, 0, 0])  # 8000 * 0.125 = 1000 rpm
        for _ in range(50):
            sender.send(can.Message(arbitration_id=0x18FEF100, is_extended_id=True, data=payload))
        # A frame that is not in the .sym file, and a remote frame.
        sender.send(can.Message(arbitration_id=0x123, is_extended_id=False, data=[0xAB]))
        sender.send(can.Message(arbitration_id=0x124, is_extended_id=False, is_remote_frame=True, dlc=0))
        pump(root, 1)

        tree = app.tree
        assert tree.set("18FEF100x", "symbol") == "Engine"
        assert str(tree.set("18FEF100x", "count")) == "50"
        assert float(tree.set("18FEF100x/Speed", "value")) == 1000
        assert tree.set("18FEF100x/Speed", "unit") == "rpm"
        assert tree.set("18FEF100x/Gear", "value") == "Forward"
        assert tree.set("123", "symbol") == ""
        assert app.recorder.errors == 0, app.recorder.last_error
        assert app.recorder.skipped == 0

        app.disconnect()
        frames = list(can.LogReader(str(trace)))
        assert len(frames) == 52
        assert frames[0].arbitration_id == 0x18FEF100 and frames[0].is_extended_id
        assert bytes(frames[0].data) == payload
        lines = trace.read_bytes().decode().split("\r\n")
        assert lines[0] == ";$FILEVERSION=1.3"
        # Expected layout copied from a PCAN-Explorer 6 trace; the time offset varies.
        assert re.fullmatch(r"     1\) {1,9}\d+\.\d{3} 1  Rx    18FEF100 -  8    40 1F 01 00 00 00 00 00", lines[14])
        assert len(lines[14]) == 71
        assert lines[64].endswith(" 1  Rx        0123 -  1    AB")
        assert lines[65].endswith(" 1  Rx        0124 -  0    RTR")
        print("\n".join(lines[:16] + lines[-3:]))

        # Open the trace, move the slider, filter.
        app.open_trace(str(trace))
        pump(root, 0.3)
        assert str(tree.set("18FEF100x", "count")) == "50" and tree.exists("123")
        app.move_to(10)
        pump(root, 0.3)
        assert str(tree.set("18FEF100x", "count")) == "10" and not tree.exists("123")
        app.move_to(52)
        app.filter.set("gear")
        pump(root, 0.3)
        assert tree.get_children() == ("18FEF100x",)
        assert tree.get_children("18FEF100x") == ("18FEF100x/Gear",)
        app.filter.set("123, ENGINE")
        pump(root, 0.3)
        assert tree.get_children() == ("123", "18FEF100x")
        assert len(tree.get_children("18FEF100x")) == 2
        app.filter.set("")

        # Trace tab: every message in order, filter, and click-free line lookup.
        app.tabs.select(1)
        app.move_to(52)
        pump(root, 0.3)
        lines = app.trace_tree
        assert len(app.line_numbers) == 52
        last = lines.get_children()[-1]
        assert str(lines.item(last, "text")) == "52" and lines.set(last, "data") == "RTR"
        app.scroll_trace("moveto", "0")
        first = lines.get_children()[0]
        assert str(lines.item(first, "text")) == "1" and lines.set(first, "symbol") == "Engine"
        root.deiconify()
        pump(root, 0.3)
        box = lines.bbox(lines.get_children()[2])
        lines.event_generate("<Button-1>", x=box[0] + 5, y=box[1] + 5)
        pump(root, 0.3)
        assert app.source.position == 3
        assert str(tree.set("18FEF100x", "count")) == "3"
        root.withdraw()
        app.filter.set("123")
        pump(root, 0.3)
        assert [str(lines.item(row, "text")) for row in lines.get_children()] == ["51"]
        app.filter.set("")

        # Two .sym files: both decode, the first one wins for an ID that is in both.
        second = Path(folder, "second.sym")
        second.write_text(SYM_SECOND, encoding="cp1252")
        assert app.set_sym(str(second)) == [(0x18FEF100, True)]
        pump(root, 0.3)
        assert app.symbols[0x123, False].name == "Extra"
        assert app.symbols[0x18FEF100, True].name == "Engine"
        app.open_file(str(second))  # active, so this switches it off
        assert list(app.sym_files) == [str(sym)] and (0x123, False) not in app.symbols

        # Graph of a recorded trace, also while another tab is open.
        speed = (0x18FEF100, True, "Speed")
        app.tabs.select(0)
        pump(root, 0.3)
        app.tree.selection_set("18FEF100x/Speed")
        app.graph_signal(None)
        root.deiconify()
        pump(root, 0.5)
        assert app.graph.signals == [speed] and len(app.graph.series[speed][0]) == 50
        assert set(app.graph.series[speed][1]) == {1000}
        canvas = app.graph.canvas
        assert any("Speed:  1000 rpm" in canvas.itemcget(i, "text") for i in canvas.find_withtag("cursor")
                   if canvas.type(i) == "text")
        canvas.event_generate("<Button-1>", x=74, y=60)  # left edge: first message
        pump(root, 0.3)
        assert app.source.position == 1
        # One plot: signals with different units get their own axis and colour, both views draw.
        gear = (0x18FEF100, True, "Gear")
        app.graph.add(gear)
        colour = app.graph.colours[gear]
        assert len(app.graph.axes(app.graph.signals)) == 2 and colour != app.graph.colours[speed]
        assert app.graph.left > 74
        app.graph.one_plot.set(False)
        app.graph.changed()
        assert len(list(app.graph.plots())) == 2 and app.graph.left == 74
        app.graph.one_plot.set(True)
        app.graph.remove(speed)
        assert app.graph.colours == {gear: colour}  # removing one signal keeps the other colours
        app.graph.add(speed)
        app.graph.remove(gear)
        x, y = canvas.coords("remove0")
        canvas.event_generate("<Motion>", x=x - 5, y=y)
        canvas.event_generate("<Button-1>", x=x - 5, y=y)
        pump(root, 0.3)
        assert app.graph.signals == [] and app.source.position == 1
        app.graph.add(speed)
        app.drop_sym(str(sym))
        pump(root, 0.3)
        app.set_sym(str(sym))
        pump(root, 0.3)
        assert len(app.graph.series[speed][0]) == 50
        root.withdraw()
        app.tabs.select(1)
        for low, high in ((0, 2306), (66, 85), (-0.3, 0.31), (999, 1001), (0, 4294967295)):
            for count in (3, 5, 8):
                start, step = fit_scale(low, high, count)
                assert start <= low and start + count * step >= high - step * 1e-6
        # A single peak must survive the reduction to pixels.
        flat = [0] * 100_000
        flat[54_321] = 9
        points = reduce_points(range(100_000), flat, lambda x: x / 200, lambda y: y)
        assert len(points) < 5000 and max(points[1::2]) == 9

        # Play: one frame every 100 ms, so 1 s at 2x speed moves 20 frames.
        source = app.source
        for index, frame in enumerate(source.frames):
            frame.timestamp = 1000 + index * 0.1
        source.move_to(1)
        source.advance(1.05)
        assert source.position == 11
        source.move_to(1)
        app.speed.set("2x")
        app.toggle_play()
        pump(root, 1)
        app.toggle_play()
        assert 14 <= source.position <= 22, source.position
        paused = source.position
        pump(root, 0.5)
        assert source.position == paused
        source.advance(60)
        assert source.position == 52 and not source.playing
        app.toggle_play()  # at the end: starts again
        assert source.position == 1 and source.playing
        app.toggle_play()

        # A line cut off by a crash keeps the frames before it.
        cut = Path(folder, "cut.trc")
        cut.write_bytes(trace.read_bytes() + b"    53)         9.000 1  Rx    18FEF100 -  x")
        assert len(Playback(cut).frames) == 52

        # Faults: active, cleared, silent; and the state at an earlier trace position.
        writer = can_recorder.TraceWriter(Path(folder, "dm1.trc"), "x", 250000)
        for second, data in enumerate(["00 FF 00 00 00 00 FF FF", "04 FF 64 00 01 02 FF FF",
                                       "04 FF 64 00 01 02 FF FF", "00 FF 00 00 00 00 FF FF"]):
            writer.write(dm1_frame(0x18FECA00, data, writer.start + second))
        writer.write(dm1_frame(0x18FECA27, "10 FF 6E 00 00 01 FF FF", writer.start + 4))
        writer.write(dm1_frame(0x100, "00", writer.start + 20))
        writer.file.close()
        app.open_trace(str(writer.path))
        faults = app.faults.tree
        for position, states, title in ((1, {}, "Faults"), (3, {"100": "ACTIVE"}, "Faults (1)"),
                                        (4, {"100": "Not active"}, "Faults"),
                                        (5, {"100": "Not active", "110": "ACTIVE"}, "Faults (1)"),
                                        (6, {"100": "Not active", "110": "No update"}, "Faults")):
            app.move_to(position)
            pump(root, 0.3)
            assert {str(faults.set(r, "spn")): faults.set(r, "state")
                    for r in faults.get_children()} == states, position
            assert app.tabs.tab(3, "text") == title
        assert "Machine controller (27)" in app.faults.summary["text"]

        # Split by size, bus warnings, and no overwriting of an existing file.
        bus = WarningBus(channel="test")
        app.attach(bus, "PCAN_USBBUS1", 250000)
        long, taken = Path(folder, "long.trc"), Path(folder, "long_002.trc")
        taken.write_text("keep")
        bus.code = 0x4
        app.recorder.start(str(long), max_mb=0.003)
        pump(root, 0.3)
        assert "BUSLIGHT" in app.status["text"]
        for _ in range(100):
            sender.send(can.Message(arbitration_id=0x18FEF100, is_extended_id=True, data=payload))
        pump(root, 0.5)
        assert app.recorder.errors == 0, app.recorder.last_error
        assert len(app.graph.series[speed][0]) == 100  # live, with another tab open
        for _ in range(5):
            sender.send(can.Message(arbitration_id=0x18FEF100, is_extended_id=True, data=payload))
        pump(root, 0.5)
        assert len(app.graph.series[speed][0]) == 105
        sender.send(dm1_frame(0x18FECA00, "04 FF B8 04 03 0A FF FF", 0))
        pump(root, 0.5)
        assert app.tabs.tab(3, "text") == "Faults (1)"
        app.disconnect()
        warning = long.read_bytes().decode().split("\r\n")[14]
        assert re.fullmatch(r"     1\) {1,9}\d+\.\d{3} 1  Warng FFFFFFFF -  4    00 00 00 04 BUSLIGHT ", warning)
        assert taken.read_text() == "keep"
        parts = [long, *sorted(set(Path(folder).glob("long_*.trc")) - {taken})]
        assert len(parts) > 2 and parts[1].name == "long_003.trc"
        assert sum(len(list(can.LogReader(p))) for p in parts) == 106
        assert all(p.stat().st_size < 3200 for p in parts)

        # Transmit: refused in listen only, sent and recorded as Tx otherwise.
        for bad in (("XYZ", True, "00", "10"), ("800", False, "00", "10"), ("-1", True, "00", "10"),
                    ("1", True, "00 " * 9, "10"), ("1", True, "0", "10"), ("1", True, "00", "0")):
            try:
                parse_transmit(*bad)
            except ValueError:
                continue
            raise AssertionError(f"accepted {bad}")
        app.transmit.append(parse_transmit("18FEF100", True, "3C 00", "20"))
        item = app.transmit[0]
        app.attach(can.Bus(interface="virtual", channel="test"), "PCAN_USBBUS1", 250000)
        assert str(app.send_button["state"]) == "disabled"
        try:
            app.recorder.send(item)
            raise AssertionError("sent in listen only")
        except ValueError:
            pass
        app.disconnect()
        while sender.recv(0):
            pass
        app.attach(can.Bus(interface="virtual", channel="test"), "PCAN_USBBUS1", 250000, True)
        sent = Path(folder, "sent.trc")
        app.recorder.start(str(sent))
        app.send_once(item)
        app.toggle_cycle(item)
        pump(root, 1)
        app.toggle_cycle(item)
        pump(root, 0.3)
        count = item["count"]
        assert 40 <= count <= 54, count  # 1 + one every 20 ms
        pump(root, 0.2)
        assert item["count"] == count
        assert app.tx_tree.set("0", "symbol") == "Engine"
        app.toggle_cycle(item)
        app.disconnect()
        assert not item["active"]
        frames = list(can.LogReader(str(sent)))
        assert len(frames) == item["count"] and not any(f.is_rx for f in frames)
        assert sum(1 for _ in iter(lambda: sender.recv(0), None)) == item["count"]

        assert len(app.source.recent()[0]) == item["count"]

        # Edit by signal: 1000 rpm / 0.125 = 8000 = 1F40h.
        dialog = TransmitDialog(app, None)
        dialog.symbol_name.set("Engine (18FEF100)")
        dialog.choose_symbol()
        dialog.signals.selection_set("Speed")
        root.update()
        dialog.value.set("1000")
        dialog.set_value()
        dialog.signals.selection_set("Gear")
        root.update()
        dialog.value.set("Forward")  # OK applies it without "Set value"
        dialog.save()
        assert app.transmit[-1]["data"] == "40 1F 01 00 00 00 00 00"
        assert app.transmit.pop()["id"] == 0x18FEF100
        app.draw_transmit()

        # Project files: add, open, remove without deleting.
        for path in (sym, trace):
            app.add_file(path)
        app.open_file(str(trace))
        assert app.source.name == "out.trc"
        app.file_tree.selection_set("sym")  # a folder of the project tree, not a file
        app.open_selected()
        app.remove_selected()
        assert app.files == [str(sym), str(trace)]
        app.file_tree.selection_set(str(trace))
        app.remove_selected()
        assert app.files == [str(sym)] and trace.exists()

        # Choosing a trace and a .sym file together loads both; ticking a signal plots it.
        can_recorder.filedialog.askopenfilenames = lambda **_: (str(trace), str(sym))
        app.sym_files.clear()
        app.merge_symbols()
        app.source = None
        app.choose_files()
        assert app.source.name == "out.trc" and str(sym) in app.sym_files
        app.file_tree.selection_set(str(trace))
        app.remove_selected()
        app.graph.remove_all()
        listed = app.graph.list
        assert listed.get_children() == ("18FEF100x",)  # only messages that are in the trace
        app.graph.toggle("18FEF100x/Speed")
        assert app.graph.signals == [speed] and len(app.graph.series[speed][0]) == 50
        assert str(listed.item("18FEF100x/Speed", "image")[0]) == str(app.icons["checked"])
        app.graph.search.set("gear")
        assert listed.get_children("18FEF100x") == ("18FEF100x/Gear",)
        app.graph.search.set("")
        app.graph.toggle("18FEF100x/Speed")
        app.graph.toggle("18FEF100x")  # a message line plots nothing
        assert app.graph.signals == []
        app.graph.add(speed)

        # Changes tab: 1 at 10 s, 2 at 20 s, 1 at 25 s.
        assert find_changes([10, 15, 20, 21, 25, 30], [1, 1, 2, 2, 1, 1]) == [
            (10, None, 1, None), (20, 1, 2, 10), (25, 2, 1, 5)]
        assert find_changes([], []) == []
        assert clock_jumps([1, 2, 5, 3, 4]) == [(5, 2)] and clock_jumps([1, 1, 2]) == []
        stepped = can_recorder.TraceWriter(Path(folder, "steps.trc"), "PCAN_USBBUS1", 250000)
        for second, gear in ((0, 0), (10, 1), (15, 1), (20, 0), (30, 0)):
            stepped.write(can.Message(arbitration_id=0x18FEF100, is_extended_id=True,
                                      data=[0x40, 0x1F, gear, 0, 0, 0, 0, 0],
                                      timestamp=stepped.start + second))
        stepped.write(can.Message(arbitration_id=0x123, is_extended_id=False, data=[1],
                                  timestamp=stepped.start + 31))
        stepped.file.close()
        app.open_trace(str(stepped.path))
        app.graph.add((0x18FEF100, True, "Gear"))
        app.tabs.select(5)
        app.changes.signal = app.graph.signals[-1]
        app.changes.draw()
        rows = [app.changes.tree.item(row, "values") for row in app.changes.tree.get_children()]
        assert [(r[1], r[3], r[4]) for r in rows] == [
            ("0.000", app.changes.text(0), ""), ("10.000", "Forward", "10.000 s"),
            ("20.000", app.changes.text(0), "10.000 s")], rows
        assert app.changes.summary["text"].startswith("2 changes.")
        assert "for 10.000 s until" in app.changes.summary["text"]

        # Variables section: only the ticked ones are shown; without a tick, everything.
        graph = app.graph
        graph.remove_all()
        app.tabs.select(0)
        root.deiconify()
        pump(root, 0.5)
        assert set(app.tree.get_children()) == {"123", "18FEF100x"}
        x, y, _width, height = graph.list.bbox("18FEF100x/Gear")
        graph.list.event_generate("<Button-1>", x=x + 60, y=y + height // 2)
        graph.list.event_generate("<ButtonRelease-1>", x=x + 60, y=y + height // 2)
        pump(root, 0.3)
        assert graph.signals == [(0x18FEF100, True, "Gear")]
        assert app.tree.get_children() == ("18FEF100x",)
        assert app.tree.get_children("18FEF100x") == ("18FEF100x/Gear",)
        assert "filter shows 1 of 2 IDs" in app.status["text"]
        app.tabs.select(1)
        pump(root, 0.3)
        assert len(app.line_numbers) == 5  # the Trace tab hides the other message too
        app.tabs.select(0)
        graph.only_ticked.set(False)
        app.clear_rows()
        pump(root, 0.3)
        assert set(app.tree.get_children()) == {"123", "18FEF100x"}
        graph.only_ticked.set(True)
        app.toggle_variables()
        assert str(app.variables) not in app.panes.panes()
        app.toggle_variables()
        assert app.panes.panes()[0] == str(app.variables)
        # More variables than colours: all are ticked, the first ones are plotted.
        graph.signals[:] = [(0x18FEF100, True, f"S{n}") for n in range(10)]
        app.tabs.select(2)
        graph.changed()
        assert len(graph.plotted) == 8 and "first 8 of 10" in graph.hint["text"]
        graph.remove_all()
        assert graph.hint["text"] == ""
        graph.add(speed)
        root.withdraw()

        # Validation tab: own limits are used, saved and removed again.
        app.set_sym(str(sym)) if str(sym) not in app.sym_files else None
        app.open_trace(str(trace))
        app.tabs.select(4)
        root.update()
        app.validation.draw()
        shown = app.validation.tree
        assert shown.set("18FEF100x/Speed", "found") == "1000 to 1000 rpm"
        limit = LimitDialog(app, "18FEF100x/Speed")
        limit.boxes[1].insert(0, "999,5")
        limit.save()
        app.validation.draw()
        assert shown.set("18FEF100x/Speed", "state") == "FAIL"
        app.limits["18FEF100x"] = [20.0]

        # Settings come back in a new window; a missing .sym file does not stop it.
        app.channel.set("PCAN_USBBUS7")
        app.bitrate.set("500000")
        app.save_settings()
        app.close()
        root = tk.Tk()
        root.withdraw()
        app = App(root)
        assert (app.channel.get(), app.bitrate.get(), len(app.symbols)) == ("PCAN_USBBUS7", "500000", 1)
        assert app.files == [str(sym)] and app.listen_only.get()
        assert app.graph.signals == [speed]
        assert app.limits == {"18FEF100x/Speed": [None, 999.5], "18FEF100x": [20.0]}
        assert app.transmit[0]["data"] == "3C 00" and not app.transmit[0]["active"]
        app.close()
        sym.unlink()
        root = tk.Tk()
        root.withdraw()
        app = App(root)
        assert app.status["text"].startswith("Cannot load test.sym")
        assert app.file_tree.item(str(sym), "text") == "test.sym (not found)"
        sender.shutdown()
        app.close()
    print("OK")


if __name__ == "__main__":
    main()
