"""Changes tab: when one variable changed its value, and how long each value lasted."""
from datetime import datetime
from tkinter import ttk

MAX_ROWS = 50_000  # shortcut: only the first changes of a trace are listed, page the table if too few
LIVE_ROWS = 500  # live, the table is filled again on every change: only the newest changes


def find_changes(times, values):
    """Return [(time, old value, new value, seconds since the last change)].

    The first entry is the first value seen; it has no old value and no duration.
    """
    changes = []
    for when, value in zip(times, values):
        if not changes:
            changes.append((when, None, value, None))
        elif value != changes[-1][2]:
            changes.append((when, changes[-1][2], value, when - changes[-1][0]))
    return changes


def clock_jumps(times):
    """Return [(time before, seconds)] for each place where the clock of a trace goes back.

    PCAN recordings can do this at a bus warning. A duration across it is not exact.
    """
    return [(old, old - new) for old, new in zip(times, times[1:]) if new < old]


class ChangesView:
    def __init__(self, app, frame):
        self.app = app
        self.signal = None
        self.drawn_for = None
        bar = ttk.Frame(frame, padding=4)
        bar.pack(fill="x")
        ttk.Label(bar, text="Variable").pack(side="left", padx=4)
        self.box = ttk.Combobox(bar, width=50, state="readonly")
        self.box.pack(side="left")
        self.box.bind("<<ComboboxSelected>>", lambda _: self.choose())
        self.summary = ttk.Label(frame, padding=(8, 2, 6, 6))
        self.summary.pack(fill="x")
        self.tree = app.table(frame, 12, {
            "#0": ("Change", 80), "clock": ("Time", 120), "seconds": ("Seconds from start", 140),
            "old": ("Old value", 170), "new": ("New value", 170),
            "duration": ("Time since last change", 170)})

    def choose(self):
        self.signal = self.app.graph.signals[self.box.current()]
        self.draw()

    def text(self, value):
        """Return the value as in the Values table: name or number with unit."""
        if value is None:
            return ""
        symbol = self.app.symbols.get(self.signal[:2])
        signal = next((s for s in symbol.signals if s.name == self.signal[2]), None) if symbol else None
        if signal and signal.choices and value in signal.choices:
            return str(signal.choices[value])
        return f"{value:.10g} {signal.unit or '' if signal else ''}".strip()

    def draw(self):
        graph, source = self.app.graph, self.app.source
        if self.signal not in graph.signals:
            self.signal = graph.signals[0] if graph.signals else None
        names = [f"{name}  ({can_id:X})" for can_id, _, name in graph.signals]
        self.box["values"] = names
        self.box.set(names[graph.signals.index(self.signal)] if self.signal else "")
        times, values = graph.series.get(self.signal, ((), ()))
        key = (source, self.app.symbols_version, self.signal, len(times), times[-1] if times else 0)
        if key == self.drawn_for:
            return
        self.drawn_for = key
        self.tree.delete(*self.tree.get_children())
        if not times:
            self.summary["text"] = (
                "This variable has no values yet." if self.signal and source else
                "Open a trace, then tick variables in the list on the left. Choose one of them here.")
            return
        changes = find_changes(times, values)
        start = source.frames[0].timestamp if hasattr(source, "frames") else times[0]
        live = not hasattr(source, "frames")
        numbered = list(enumerate(changes))
        for number, (when, old, new, duration) in numbered[-LIVE_ROWS:] if live else numbered[:MAX_ROWS]:
            clock = datetime.fromtimestamp(when, source.timezone)
            self.tree.insert("", "end", text=number or "Start", values=(
                f"{clock:%H:%M:%S}.{clock.microsecond // 1000:03d}", f"{when - start:.3f}",
                self.text(old), self.text(new), "" if duration is None else
                "unknown (clock jump)" if duration < 0 else f"{duration:.3f} s"))
        if live:
            self.tree.yview_moveto(1)
        durations = [change[3] for change in changes[1:] if change[3] >= 0]
        lines = [f"{len(changes) - 1} changes. Last value: {self.text(changes[-1][2])}, "
                 f"for {times[-1] - changes[-1][0]:.3f} s until the last message."]
        if durations:
            lines.append(f"Time between changes: shortest {min(durations):.3f} s, "
                         f"average {sum(durations) / len(durations):.3f} s, longest {max(durations):.3f} s")
        for when, seconds in [] if live else clock_jumps([m.timestamp for m in source.frames])[:3]:
            clock = datetime.fromtimestamp(when, source.timezone)
            lines.append(f"Note: the clock in this trace jumps back {seconds:.3f} s at {clock:%H:%M:%S}. "
                         "A time measured across it is not exact.")
        if len(changes) > (LIVE_ROWS if live else MAX_ROWS):
            lines.append(f"The table shows only the newest {LIVE_ROWS} changes." if live else
                         f"The table shows only the first {MAX_ROWS} lines.")
        self.summary["text"] = "\n".join(lines)
