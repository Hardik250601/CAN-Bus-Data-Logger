"""Validation tab: checks a whole trace against the .sym files and your own limits."""
import csv
import html
import math
import tkinter as tk
from collections import Counter, defaultdict, namedtuple
from datetime import datetime
from pathlib import Path
from statistics import median
from tkinter import filedialog, messagebox, ttk

import style

CYCLE_TOLERANCE = 0.2  # the typical cycle time may differ by 20 %
LONG_GAP = 3  # a pause of more than 3 cycles is reported
STATES = {
    "FAIL": "outside the limits, wrong cycle time or wrong length",
    "CHECK": "unusual, please look at it",
    "PASS": "inside the limits",
    "NOT CHECKED": "no limits, or limits that allow every value; double-click the line to set limits",
    "NO DATA": "sent, but always marked as not available",
    "NOT RECEIVED": "in the .sym file, but not in this trace"}
COLOURS = {"FAIL": "#fbd5d2", "CHECK": "#ffe9a8", "PASS": "#dcf3e1", "NOT CHECKED": "#ffffff",
           "NO DATA": "#eceff4", "NOT RECEIVED": "#eceff4"}
# row: "18FEF100x" for a message, "18FEF100x/Speed" for a signal, as in the Values table
Result = namedtuple("Result", "row name state found expected note")


def special_code(signal, raw):
    """Return "n/a" or "error" for the J1939 codes that are not a measured value."""
    if signal.is_signed or signal.is_float:
        return ""
    if signal.length in (2, 3, 4):
        return "n/a" if raw == 2 ** signal.length - 1 else ""
    if signal.length in (8, 16, 32):
        top = raw >> signal.length - 8
        return "n/a" if top == 0xFF else "error" if top > 0xFA else ""
    return ""


def allows_everything(signal, low, high, extended):
    """True if no value that fits into the signal can be outside low to high."""
    if low is None and high is None:
        return True
    if signal.is_float:
        return False
    bits = signal.length - signal.is_signed
    first, last = -(2 ** bits) if signal.is_signed else 0, 2 ** bits - 1
    if extended and signal.length in (8, 16, 32) and not signal.is_signed:
        last = (0xFB << signal.length - 8) - 1  # higher codes are not values in J1939
    ends = sorted(raw * signal.scale + signal.offset for raw in (first, last))
    rounding = max(1, abs(signal.scale))  # limits in .sym files are often rounded
    return (low is None or low <= ends[0] + rounding) and (high is None or high >= ends[1] - rounding)


def span_text(low, high, unit):
    if low is None and high is None:
        return ""
    ends = ["-" if end is None else f"{end:.10g}" for end in (low, high)]
    return f"{ends[0]} to {ends[1]} {unit or ''}".strip()


def check_signal(row, signal, extended, samples, clock, own):
    """samples: [(value, raw value, count, first time)]"""
    low, high = (limit if own_limit is None else own_limit for own_limit, limit
                 in zip(own or (None, None), (signal.minimum, signal.maximum)))
    expected = span_text(low, high, signal.unit) + (" (own)" if own else "")
    total = sum(count for _, _, count, _ in samples)
    kinds = Counter()
    values = []
    for value, raw, count, when in samples:
        kind = special_code(signal, raw) if extended else ""
        if not kind and not math.isfinite(value):
            kind = "error"
        kinds[kind] += count
        if not kind:
            values.append((value, count, when))
    notes = [f"{text} in {100 * kinds[kind] / total:.3g} % of the messages" for kind, text in
             (("n/a", "not available"), ("error", "error or reserved code")) if kinds[kind]]
    if not values:
        state = "CHECK" if kinds["error"] else "NO DATA"
        return Result(row, signal.name, state, "", expected, "; ".join(notes) or "never sent")
    lowest, highest = min(values)[0], max(values)[0]
    if lowest == highest:
        notes.append("never changes")
    outside = [(when, count) for value, count, when in values
               if low is not None and value < low or high is not None and value > high]
    if not own and allows_everything(signal, low, high, extended):
        state = "NOT CHECKED"
    elif outside:
        state = "FAIL"
        notes.insert(0, f"outside the limits in {sum(count for _, count in outside)} messages, "
                        f"first at {clock(min(outside)[0])}")
    else:
        state = "PASS"
    if kinds["error"] and state != "FAIL":
        state = "CHECK"
    return Result(row, signal.name, state, span_text(lowest, highest, signal.unit), expected,
                  "; ".join(notes))


def check_message(row, message, frames, start, end, clock, own, problems):
    cycle = own[0] if own else message.cycle_time
    expected = f"{cycle:g} ms{' (own)' if own else ''}" if cycle else ""
    times = [frame.timestamp for frame in frames]
    gaps = [later - earlier for earlier, later in zip(times, times[1:])]
    typical = median(gaps) * 1000 if gaps else None
    found = f"{len(frames)} messages" + ("" if typical is None else f", typical {typical:.1f} ms")
    fails, checks = list(problems), []
    short = sum(frame.dlc < message.length for frame in frames)
    if short:
        fails.append(f"{short} messages are shorter than {message.length} bytes")
    if cycle and typical is not None and abs(typical - cycle) > CYCLE_TOLERANCE * cycle:
        fails.append("wrong cycle time")
    # The time before the first and after the last message counts too.
    pause, since = max((b - a, a) for a, b in zip([start, *times], [*times, end]))
    usual = typical or cycle
    if cycle and pause * 1000 > LONG_GAP * usual:
        checks.append(f"pause of {pause:.1f} s at {clock(since)}")
    state = "FAIL" if fails else "CHECK" if checks else "PASS" if cycle else "NOT CHECKED"
    return Result(row, message.name, state, found, expected, "; ".join(fails + checks))


def check_trace(frames, symbols, limits, zone):
    """Return a Result for every message in symbols, each followed by its signals."""
    def clock(when):
        moment = datetime.fromtimestamp(when, zone)
        return f"{moment:%H:%M:%S}.{moment.microsecond // 1000:03d}"

    received = defaultdict(list)
    for frame in frames:
        if not frame.is_remote_frame:
            received[frame.arbitration_id, frame.is_extended_id].append(frame)
    results = []
    for (can_id, extended), message in sorted(symbols.items(), key=lambda item: item[0]):
        row = f"{can_id:X}{'x' if extended else ''}"
        found = received.get((can_id, extended))
        if not found:
            results.append(Result(row, message.name, "NOT RECEIVED", "", "", ""))
            continue
        payloads = {}  # data -> [count, first time]; equal data is decoded only once
        for frame in found:
            payloads.setdefault(bytes(frame.data), [0, frame.timestamp])[0] += 1
        samples, errors = defaultdict(list), 0
        for data, (count, when) in payloads.items():
            try:
                values, raws = (message.decode(data, decode_choices=False, allow_truncated=True,
                                               scaling=scaling) for scaling in (True, False))
            except Exception:  # e.g. unknown multiplexer value
                errors += count
                continue
            for name, value in values.items():
                samples[name].append((value, raws[name], count, when))
        problems = [f"{errors} messages cannot be decoded"] if errors else []
        results.append(check_message(row, message, found, frames[0].timestamp, frames[-1].timestamp,
                                     clock, limits.get(row), problems))
        for signal in message.signals:
            child = f"{row}/{signal.name}"
            results.append(check_signal(child, signal, extended, samples[signal.name], clock,
                                        limits.get(child)))
    return results


def summary(results):
    """Return e.g. "Messages: 3 FAIL, 1 PASS" for messages and signals."""
    lines = []
    for title, signals in (("Messages", False), ("Signals", True)):
        counts = Counter(r.state for r in results if ("/" in r.row) == signals)
        lines.append(f"{title}: " + ", ".join(f"{counts[s]} {s}" for s in STATES if counts[s]))
    return lines


COLUMNS = ("CAN-ID", "Message / signal", "Result", "Found", "Expected", "Note")


def id_text(row):
    can_id = row.partition("/")[0]
    return can_id.rstrip("x").zfill(8 if can_id.endswith("x") else 3)


def table_rows(results):
    for r in results:
        yield (id_text(r.row), r.name, r.state, r.found, r.expected, r.note)


def save_csv(path, results):
    with open(path, "w", newline="", encoding="utf-8-sig") as file:  # Excel needs the mark
        writer = csv.writer(file)
        writer.writerow(COLUMNS)
        writer.writerows(table_rows(results))


def save_html(path, results, trace, sym_files):
    def cells(tag, values):
        return "".join(f"<{tag}>{html.escape(str(value))}</{tag}>" for value in values)

    rows = "\n".join(
        f'<tr class="{"signal" if "/" in r.row else "message"}" '
        f'style="background:{COLOURS[r.state]}">{cells("td", row)}</tr>'
        for r, row in zip(results, table_rows(results)))
    legend = "".join(f"<li><b>{state}</b>: {html.escape(text)}</li>" for state, text in STATES.items())
    head = "".join(f"<p>{html.escape(line)}</p>" for line in (
        f"Trace: {trace}", f"Symbol files: {', '.join(sym_files)}",
        f"Created: {datetime.now():%Y-%m-%d %H:%M}", *summary(results)))
    Path(path).write_text(f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>CAN validation report</title><style>
body {{ font: 13px "Segoe UI", sans-serif; margin: 24px; color: #1c2636 }}
p {{ margin: 3px 0 }} ul {{ padding-left: 18px }}
table {{ border-collapse: collapse; width: 100% }}
td, th {{ border: 1px solid #c9d3e2; padding: 3px 6px; text-align: left; vertical-align: top }}
th {{ background: #4a6390; color: white }} .message td {{ font-weight: 600 }}
.signal td:nth-child(2) {{ padding-left: 20px }}
@media print {{ tr {{ break-inside: avoid; print-color-adjust: exact }} body {{ margin: 0 }} }}
</style></head><body><h1>CAN validation report</h1>{head}
<ul>{legend}</ul><p>The cycle time may differ by {CYCLE_TOLERANCE:.0%}. "(own)" marks limits entered in
the app; the others come from the .sym file.</p>
<table><thead><tr>{cells("th", COLUMNS)}</tr></thead><tbody>
{rows}
</tbody></table></body></html>""", encoding="utf-8")


def parse_limit(text):
    """Return the typed number, or None for an empty field."""
    if not text.strip():
        return None
    number = float(text.replace(",", "."))
    if not math.isfinite(number):
        raise ValueError
    return number


class ValidationView:
    def __init__(self, app, frame):
        self.app = app
        self.results = []
        self.drawn_for = None
        bar = ttk.Frame(frame, padding=4)
        bar.pack(fill="x")
        self.save_button = app.button(bar, "Save report", "trace", self.save)
        app.button(bar, "Set limits", "edit", self.edit)
        ttk.Label(bar, text="Show").pack(side="left", padx=(8, 4))
        self.show = ttk.Combobox(bar, width=18, state="readonly", values=["All", "FAIL and CHECK"])
        self.show.set("All")
        self.show.pack(side="left")
        self.show.bind("<<ComboboxSelected>>", lambda _: self.fill())
        self.summary = ttk.Label(frame, padding=(6, 2, 6, 6))
        self.summary.pack(fill="x")
        self.tree = app.table(frame, 12, {
            "#0": ("Message / signal", 270), "state": ("Result", 100), "found": ("Found", 190),
            "expected": ("Expected", 150), "note": ("Note", 330)})
        self.tree.configure(striped=False)
        for state, colour in COLOURS.items():
            self.tree.tag_configure(state, background=colour)
        self.tree.bind("<Double-1>", self.double_click)

    def draw(self):
        """Check again only after the trace, the .sym files or the limits have changed."""
        source = self.app.source
        frames = getattr(source, "frames", None)
        key = (source, self.app.symbols_version, repr(self.app.limits))
        if key == self.drawn_for:
            return
        self.drawn_for = key
        self.results = []
        if frames and self.app.symbols:
            self.results = check_trace(frames, self.app.symbols, self.app.limits, source.timezone)
        self.fill()

    def fill(self):
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        self.save_button["state"] = "normal" if self.results else "disabled"
        if not self.results:
            self.summary["text"] = ("Open a recorded trace and switch on a .sym file. "
                                    "The whole trace is then checked here.")
            return
        self.summary["text"] = "\n".join(summary(self.results))
        problems = {r.row for r in self.results if r.state in ("FAIL", "CHECK")}
        problems |= {row.partition("/")[0] for row in problems}
        for r in self.results:
            if self.show.get() != "All" and r.row not in problems:
                continue
            can_id, slash, _ = r.row.partition("/")
            self.tree.insert(
                can_id if slash else "", "end", r.row, open=True, tags=(r.state,),
                text=r.name if slash else f"{id_text(can_id)}  {r.name}",
                image=self.app.icons["signal" if slash else "message"],
                values=(r.state, r.found, r.expected, r.note))
        self.tree.selection_set([row for row in selected if self.tree.exists(row)])
        for row in self.tree.selection()[:1]:
            self.tree.see(row)

    def save(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".html", initialfile=f"{Path(self.app.source.name).stem}_validation",
            filetypes=[("Report to read or print", "*.html"), ("Table for Excel", "*.csv")])
        if not path:
            return
        try:
            if path.lower().endswith(".csv"):
                save_csv(path, self.results)
            else:
                save_html(path, self.results, self.app.source.name,
                          [Path(sym).name for sym in self.app.sym_files])
        except OSError as exc:  # e.g. the old report is still open in Excel
            messagebox.showerror("Cannot save the report", str(exc))

    def double_click(self, event):
        if self.tree.identify_row(event.y):
            self.edit()
            return "break"  # do not fold the message
        return None

    def edit(self):
        rows = self.tree.selection()
        if not rows:
            messagebox.showinfo("Set limits", "Select a message or a signal in the list first.")
            return
        LimitDialog(self.app, rows[0]).window.grab_set()


class LimitDialog:
    def __init__(self, app, row):
        self.app, self.row = app, row
        can_id, slash, name = row.partition("/")
        message = app.symbols[int(can_id.rstrip("x"), 16), can_id.endswith("x")]
        self.window = window = tk.Toplevel(app.root, padx=12, pady=12, bg=style.BAR)
        window.title("Set limits")
        window.transient(app.root)
        if slash:
            signal = message.get_signal_by_name(name)
            unit = f" {signal.unit}" if signal.unit else ""
            fields = [(f"Lowest value{unit}", signal.minimum), (f"Highest value{unit}", signal.maximum)]
        else:
            fields = [("Cycle time (ms)", message.cycle_time)]
        ttk.Label(window, text=name or message.name).grid(row=0, column=0, columnspan=3, sticky="w")
        self.boxes = []
        for index, (label, default) in enumerate(fields):
            own = app.limits.get(row, [None] * len(fields))[index]
            ttk.Label(window, text=label).grid(row=index + 1, column=0, sticky="w", pady=4)
            box = ttk.Entry(window, width=16)
            box.insert(0, "" if own is None else f"{own:.10g}")
            box.grid(row=index + 1, column=1, padx=8)
            ttk.Label(window, text="no value in .sym" if default is None else f".sym: {default:.10g}").grid(
                row=index + 1, column=2, sticky="w")
            self.boxes.append(box)
        ttk.Label(window, text="An empty field uses the value from the .sym file.").grid(
            row=8, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Button(window, text="OK", style="Dialog.TButton", command=self.save).grid(
            row=9, column=2, sticky="e", pady=(10, 0))
        window.bind("<Return>", lambda _: self.save())
        window.bind("<Escape>", lambda _: window.destroy())
        self.boxes[0].focus_set()

    def save(self):
        try:
            values = [parse_limit(box.get()) for box in self.boxes]
        except ValueError:
            messagebox.showerror("Set limits", "Enter a number or leave the field empty.",
                                 parent=self.window)
            return
        if len(values) == 1 and values[0] is not None and values[0] <= 0:
            messagebox.showerror("Set limits", "The cycle time must be more than 0.", parent=self.window)
            return
        if len(values) == 2 and None not in values and values[0] > values[1]:
            messagebox.showerror("Set limits", "The lowest value is above the highest value.",
                                 parent=self.window)
            return
        if any(value is not None for value in values):
            self.app.limits[self.row] = values
        else:
            self.app.limits.pop(self.row, None)
        self.app.save_settings()
        self.window.destroy()
