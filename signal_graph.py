"""Graph tab: signals in one plot or in one strip each, all on the same time axis."""
import math
import tkinter as tk
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime
from tkinter import ttk

import style

MAX_SIGNALS = 8
MAX_LIVE_POINTS = 50_000  # per signal; older points drop out of the graph, not out of the .trc
WINDOWS = {"All": 0, "10 s": 10, "30 s": 30, "1 min": 60, "5 min": 300, "30 min": 1800}
INK, INK_2, GRID, SURFACE = "#191919", "#666666", "#e7e7e7", "#ffffff"
# One per signal; also with colour blindness, neighbours in this order can be told apart.
COLOURS = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
LEFT, RIGHT, BOTTOM, HEADER = 74, 18, 24, 22
AXIS, LEGEND = 56, 320  # one plot: width of a value axis and of a legend entry


def nice_step(span, count):
    """Return a round step (1, 2 or 5 times a power of ten) giving about count steps."""
    raw = span / count
    power = 10 ** math.floor(math.log10(raw))
    return next(m * power for m in (1, 2, 5, 10) if m * power >= raw * 0.999)


def fit_scale(low, high, count):
    """Return (lowest value, step) of a scale that shows low to high in count round steps."""
    step = nice_step(high - low, count)
    while (start := math.floor(low / step) * step) + count * step < high - step * 1e-6:
        step = nice_step(step * 1.1, 1)
    return start, step


def reduce_points(times, values, to_x, to_y):
    """Return line coordinates with at most 4 points per pixel column, keeping every peak."""
    coords, column = [], None
    first = low = high = last = 0

    def flush():
        for value in dict.fromkeys((first, low, high, last)):
            coords.extend((column, to_y(value)))

    for when, value in zip(times, values):
        x = round(to_x(when))
        if x != column:
            if column is not None:
                flush()
            column, first, low, high = x, value, value, value
        low, high, last = min(low, value), max(high, value), value
    if column is not None:
        flush()
    return coords


class SignalGraph:
    """The graph, and the list in which its signals are ticked (also used by other tabs)."""

    def __init__(self, app, plot, chooser):
        self.app = app
        self.signals = []  # all ticked ones: (can id, is extended, signal name)
        self.series = {}  # signal -> (times, values)
        self.loaded_for = None
        self.seen = 0  # live: number of the last message added
        self.drawn_for = None
        self.start, self.end = 0, 1  # visible time range
        self.hover_x = None
        self.listed_for = None
        self.colours = {}  # signal -> index in COLOURS; stays the same when others are removed
        self.left = LEFT  # x of the plot area

        bar = ttk.Frame(chooser, padding=4)
        bar.pack(fill="x")
        ttk.Label(bar, text="Search").pack(side="left")
        self.search = tk.StringVar(chooser)
        self.search.trace_add("write", lambda *_: self.fill_list())
        ttk.Entry(bar, textvariable=self.search).pack(side="left", fill="x", expand=True, padx=4)
        bar = ttk.Frame(chooser, padding=(4, 0, 4, 4))
        bar.pack(fill="x")
        # Not saved on purpose: a start always gives the same view.
        self.only_ticked = tk.BooleanVar(chooser, True)
        ttk.Checkbutton(bar, text="Show only ticked", variable=self.only_ticked,
                        command=app.clear_rows).pack(side="left")
        ttk.Button(bar, text="Untick all", command=self.remove_all).pack(side="right")
        self.list = app.table(chooser, 6, {"#0": ("Variables", 255)})
        self.list.configure(striped=False, selectmode="browse")
        self.list.tag_configure("message", background=style.MESSAGE_ROW)
        self.list.bind("<ButtonRelease-1>", self.click_list)
        self.list.bind("<space>", lambda _: self.toggle(self.list.focus()))

        bar = ttk.Frame(plot, padding=4)
        bar.pack(fill="x")
        ttk.Label(bar, text="Time shown").pack(side="left", padx=(4, 4))
        self.window = ttk.Combobox(bar, width=7, state="readonly", values=list(WINDOWS))
        self.window.set("All")
        self.window.pack(side="left")
        self.one_plot = tk.BooleanVar(plot, True)
        ttk.Checkbutton(bar, text="All signals in one plot", variable=self.one_plot,
                        command=self.changed).pack(side="left", padx=16)
        self.hint = ttk.Label(bar)
        self.hint.pack(side="left")
        self.canvas = tk.Canvas(plot, bg=SURFACE, highlightthickness=0, height=200)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Leave>", self.hover)
        self.canvas.bind("<Button-1>", self.click)

    # ---- choosing signals

    def fill_list(self):
        """List the signals of all messages in the trace or received so far; without any, of all messages."""
        source = self.app.source
        live = source.snapshot() if hasattr(source, "recent") else {}
        key = (source, self.app.symbols_version, len(live), self.search.get())
        if (key, self.signals) == self.listed_for:
            return
        if not self.listed_for or key != self.listed_for[0]:
            top = self.list.yview()[0]
            keys = set(live) or {(m.arbitration_id, m.is_extended_id)
                                 for m in getattr(source, "frames", ())} or self.app.symbols.keys()
            text = self.search.get().strip().lower()
            self.list.delete(*self.list.get_children())
            for can_id, extended in sorted(keys & self.app.symbols.keys()):
                symbol = self.app.symbols[can_id, extended]
                row = f"{can_id:X}{'x' if extended else ''}"
                title = f"{symbol.name}  ({can_id:X})"
                names = [s.name for s in symbol.signals
                         if text in s.name.lower() or text in title.lower()]
                if names:
                    self.list.insert("", "end", row, text=title, open=True, tags=("message",),
                                     image=self.app.icons["message"])
                for name in names:
                    self.list.insert(row, "end", f"{row}/{name}", text=name)
            self.list.yview_moveto(top)
        self.listed_for = key, list(self.signals)
        ticked = {f"{can_id:X}{'x' if extended else ''}/{name}" for can_id, extended, name in self.signals}
        for message in self.list.get_children():
            for row in self.list.get_children(message):
                self.list.item(row, image=self.app.icons["checked" if row in ticked else "unchecked"])

    def click_list(self, event):
        # Not for clicks on a heading or on the space below the last line.
        if self.list.identify_region(event.x, event.y) in ("tree", "cell"):
            self.toggle(self.list.identify_row(event.y))

    def toggle(self, row):
        """Show or hide the signal of a line in the list."""
        can_id, slash, name = row.partition("/")
        if not slash:
            return
        signal = (int(can_id.rstrip("x"), 16), can_id.endswith("x"), name)
        if signal in self.signals:
            self.remove(signal)
        else:
            self.add(signal)

    def add(self, signal):
        if signal in self.signals:
            return
        self.signals.append(signal)
        self.changed()

    def remove(self, signal):
        self.signals.remove(signal)
        self.series.pop(signal, None)
        self.changed()

    def remove_all(self):
        self.signals.clear()
        self.series.clear()
        self.changed()

    def changed(self):
        self.drawn_for = None
        self.app.save_settings()
        self.hint["text"] = (f"Only the first {MAX_SIGNALS} of {len(self.signals)} ticked are plotted"
                             if len(self.signals) > MAX_SIGNALS else "")
        self.app.clear_rows()
        self.fill_list()
        self.draw()

    @property
    def plotted(self):
        return self.signals[:MAX_SIGNALS]

    # ---- data

    def load(self):
        """Read new points. Runs on every refresh, so live data continues on other tabs."""
        source = self.app.source
        if self.loaded_for != (source, self.app.symbols_version):
            self.loaded_for = (source, self.app.symbols_version)
            self.series.clear()
            self.drawn_for = None
            self.seen = 0
        if source is None or not self.signals:
            return
        missing = [s for s in self.signals if s not in self.series]
        for signal in missing:
            self.series[signal] = ([], [])
        if hasattr(source, "recent"):
            messages, first = source.recent()
            split = max(0, self.seen + 1 - first)
            self.add_points(missing, messages[:split])
            self.add_points(self.signals, messages[split:])
            self.seen = first + len(messages) - 1
            for times, values in self.series.values():
                del times[:-MAX_LIVE_POINTS], values[:-MAX_LIVE_POINTS]
        elif missing:
            self.add_points(missing, source.frames)

    def add_points(self, signals, messages):
        wanted = defaultdict(list)
        for signal in signals:
            if signal[:2] in self.app.symbols:
                wanted[signal[:2]].append(signal)
        for msg in messages:
            key = (msg.arbitration_id, msg.is_extended_id)
            if key not in wanted or msg.is_remote_frame:
                continue
            try:
                decoded = self.app.symbols[key].decode(
                    bytes(msg.data), decode_choices=False, allow_truncated=True)
            except Exception:  # unknown multiplexer value: this message has no point
                continue
            for signal in wanted[key]:
                value = decoded.get(signal[2])
                if value is not None and math.isfinite(value):
                    times, values = self.series[signal]
                    times.append(msg.timestamp)
                    values.append(value)

    # ---- drawing

    def now(self):
        """Time of the current message: slider position, or the newest live message."""
        source = self.app.source
        if hasattr(source, "frames"):
            return source.frames[source.position - 1].timestamp
        return max((times[-1] for times, _ in self.series.values() if times), default=0)

    def set_range(self):
        source, span = self.app.source, WINDOWS[self.window.get()]
        if hasattr(source, "frames"):
            first, last = source.frames[0].timestamp, source.frames[-1].timestamp
            centre = self.now() + span / 2
        else:
            first = min((times[0] for times, _ in self.series.values() if times), default=0)
            last = centre = self.now()
        if span:
            last = max(first + span, min(centre, last))
            first = last - span
        self.start, self.end = first, max(last, first + 0.001)

    def to_x(self, when):
        width = self.canvas.winfo_width() - self.left - RIGHT
        return self.left + (when - self.start) / (self.end - self.start) * width

    def to_time(self, x):
        width = max(1, self.canvas.winfo_width() - self.left - RIGHT)
        share = min(1, max(0, (x - self.left) / width))
        return self.start + share * (self.end - self.start)

    def plots(self):
        """Yield (signals, top, bottom) of each plot area."""
        end = self.canvas.winfo_height() - BOTTOM
        if self.one_plot.get():
            yield self.plotted, self.legend(len(self.plotted) - 1)[1] + HEADER / 2 + 26, end - 6
            return
        height = end / len(self.plotted)
        for index, signal in enumerate(self.plotted):
            yield [signal], index * height + HEADER, (index + 1) * height - 6

    def legend(self, index):
        """Return (x, y, right end) of the name and value of a signal."""
        width = self.canvas.winfo_width()
        if self.one_plot.get():
            columns = max(1, (width - 20) // LEGEND)
            x = 10 + index % columns * LEGEND
            return x, (index // columns + 0.5) * HEADER, x + LEGEND - 16
        height = (self.canvas.winfo_height() - BOTTOM) / len(self.plotted)
        return self.left, index * height + HEADER / 2, width - RIGHT

    def unit(self, signal):
        symbol = self.app.symbols.get(signal[:2])
        return next((s.unit or "" for s in symbol.signals if s.name == signal[2]), "") if symbol else ""

    def visible(self, signal):
        """Return the (times, values) in the visible time range."""
        times, values = self.series[signal]
        begin, stop = bisect_left(times, self.start), bisect_right(times, self.end)
        return times[begin:stop], values[begin:stop]

    def axes(self, signals):
        """Group signals that share a value axis: those with the same unit."""
        groups = defaultdict(list)
        for signal in signals:
            if self.visible(signal)[0]:
                unit = self.unit(signal)
                groups[unit if unit.strip("[]- ") else signal].append(signal)
        return list(groups.values())

    def draw(self):
        canvas = self.canvas
        self.load()
        if self.app.source is None or not self.plotted:
            canvas.delete("all")
            self.drawn_for = None
            canvas.create_text(
                20, 20, anchor="nw", fill=INK_2,
                text="1.  Click Add files and choose your trace (.trc) and symbol file (.sym).\n"
                     "2.  Tick the signals in the list on the left. They appear here in one plot.")
            return
        self.set_range()
        state = (canvas.winfo_width(), canvas.winfo_height(), self.start, self.end, self.one_plot.get(),
                 tuple(self.plotted), sum(len(times) for times, _ in self.series.values()))
        if state != self.drawn_for:  # while playing, often only the cursor moves
            self.drawn_for = state
            canvas.delete("all")
            self.colours = {s: c for s, c in self.colours.items() if s in self.plotted}
            for signal in self.plotted:
                if signal not in self.colours:
                    self.colours[signal] = min(set(range(MAX_SIGNALS)) - set(self.colours.values()))
            plots = [(self.axes(signals), top, bottom) for signals, top, bottom in self.plots()]
            count = max(len(axes) for axes, _, _ in plots)
            self.left = LEFT if count <= 1 else 12 + count * AXIS
            self.draw_time_axis()
            for axes, top, bottom in plots:
                self.draw_plot(axes, top, bottom)
            for index, signal in enumerate(self.plotted):
                self.draw_legend(index, signal)
        self.draw_cursor()

    def draw_time_axis(self):
        canvas, zone = self.canvas, self.app.source.timezone
        span, bottom = self.end - self.start, self.canvas.winfo_height() - BOTTOM
        count = max(2, (canvas.winfo_width() - self.left - RIGHT) // 110)
        steps = [0.001, 0.01, 0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600, 7200, 21600]
        step = next((s for s in steps if span / s <= count), 86400)
        for index in range(math.ceil(self.start / step), math.floor(self.end / step) + 1):
            x = self.to_x(index * step)
            when = datetime.fromtimestamp(index * step, zone)
            text = f"{when:%H:%M:%S}" + (f".{round(when.microsecond / 1000):03d}" if step < 1 else "")
            canvas.create_line(x, 0, x, bottom, fill=GRID)
            canvas.create_text(x, bottom + 4, anchor="n", fill=INK_2, text=text)

    def draw_plot(self, axes, top, bottom):
        """Draw signals on shared grid lines, with one value axis for each group in axes."""
        canvas, right = self.canvas, self.canvas.winfo_width() - RIGHT
        # The header covers the grid lines so that the text stays readable.
        header = top if self.one_plot.get() else HEADER
        canvas.create_rectangle(0, top - header, right + RIGHT, top - 1, fill=SURFACE, outline="")
        count = max(3, int(bottom - top) // 40)
        scales = []
        for group in axes:
            values = [value for signal in group for value in self.visible(signal)[1]]
            low, high = min(values), max(values)
            if low == high:
                low, high = low - 1, high + 1
            scales.append((*fit_scale(low, high, count), high))
        if len(scales) == 1:  # no other axis needs the same grid lines: use the full height
            low, step, high = scales[0]
            count = math.ceil((high - low) / step - 1e-6)
        for index in range(count + 1 if scales else 0):
            y = bottom - index / count * (bottom - top)
            canvas.create_line(self.left, y, right, y, fill=GRID)
            for column, (low, step, _) in enumerate(scales):
                x = self.left - (len(scales) - 1 - column) * AXIS - 8
                canvas.create_text(x, y, anchor="e", fill=INK_2, text=f"{low + index * step:.6g}")
        for column, (group, (low, step, _)) in enumerate(zip(axes, scales)):
            if self.one_plot.get():  # the axis line shows the colours of its signals
                x, part = self.left - (len(axes) - 1 - column) * AXIS - 3, (bottom - top) / len(group)
                for index, signal in enumerate(group):
                    canvas.create_line(x, top + index * part, x, top + (index + 1) * part, width=3,
                                       fill=COLOURS[self.colours[signal]])
                canvas.create_text(x + 2, top - 15, anchor="e", fill=INK_2, text=self.unit(group[0]))
            for signal in group:
                self.draw_line(signal, lambda value, low=low, step=step: bottom - (
                    value - low) / (count * step) * (bottom - top))

    def draw_line(self, signal, to_y):
        colour = COLOURS[self.colours[signal]]
        coords = reduce_points(*self.visible(signal), self.to_x, to_y)
        if len(coords) >= 4:
            self.canvas.create_line(*coords, fill=colour, width=2)
        if len(coords) <= (2 if self.one_plot.get() else 80):  # few points: show each one
            for x, y in zip(coords[::2], coords[1::2]):
                self.canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill=colour, outline=SURFACE)

    def draw_legend(self, index, signal):
        x, y, right = self.legend(index)
        self.canvas.create_line(x, y, x + 16, y, width=4, fill=COLOURS[self.colours[signal]])
        tag = f"remove{index}"
        self.canvas.create_text(right, y, anchor="e", text="\u2715", fill=INK_2, tags=tag)
        self.canvas.tag_bind(tag, "<Button-1>", lambda _: self.canvas.after_idle(self.remove, signal))

    def draw_cursor(self):
        """Draw the time line and the value of each signal at that time."""
        canvas = self.canvas
        canvas.delete("cursor")
        when = self.now() if self.hover_x is None else self.to_time(self.hover_x)
        x, bottom = self.to_x(when), canvas.winfo_height() - BOTTOM
        top = next(self.plots())[1]
        canvas.create_line(x, top, x, bottom, fill=INK, tags="cursor")
        clock = datetime.fromtimestamp(when, self.app.source.timezone)
        for number, signal in enumerate(self.plotted):
            times, values = self.series[signal]
            index = bisect_right(times, when) - 1
            if index >= 0:
                value = f"{values[index]:.6g} {self.unit(signal)}"
            else:
                value = "-" if signal[:2] in self.app.symbols else "its .sym file is not active"
            left, y, _right = self.legend(number)
            canvas.create_text(left + 22, y, anchor="w", fill=INK, tags="cursor",
                               text=f"{signal[2]}:  {value}")
        label = canvas.create_text(
            min(max(x, self.left + 40), canvas.winfo_width() - 60), bottom + 4, anchor="n", fill=INK,
            text=f"{clock:%H:%M:%S}.{clock.microsecond // 1000:03d}", tags="cursor")
        box = canvas.bbox(label)
        canvas.create_rectangle(box[0] - 6, box[1], box[2] + 6, box[3], fill=SURFACE, outline=INK_2,
                                tags="cursor")
        canvas.tag_raise(label)

    def hover(self, event):
        self.hover_x = event.x if event.type == tk.EventType.Motion else None
        if self.drawn_for:
            self.draw_cursor()

    def click(self, event):
        """Move the trace to the clicked time."""
        source = self.app.source
        if any(tag.startswith("remove") for tag in self.canvas.gettags("current")):
            return  # the remove mark of a signal has its own click
        if self.drawn_for and hasattr(source, "frames") and self.left <= event.x <= (
                self.canvas.winfo_width() - RIGHT):
            position = bisect_right(source.frames, self.to_time(event.x), key=lambda m: m.timestamp)
            source.move_to(max(1, position))
            self.app.slider.set(source.position)
