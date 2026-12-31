"""Colours, ttk styles and icons of the main window."""
import re
import tkinter as tk
from tkinter import ttk

FRAME = "#2f4266"  # behind the panels
CAPTION = "#4a6390"
BAR = "#dfe6f1"  # toolbars and status bar
HOVER, PRESSED = "#fdf3c8", "#ffe08a"
SELECTED_TAB = "#fff0b3"
BORDER = "#9fb0ca"
INK, INK_OFF = "#1c2636", "#7c8698"
STRIPE, MESSAGE_ROW = "#f5f8fc", "#e6eefa"
SELECTION = "#3169c6"

_ENVELOPE = ('<rect x="1.5" y="3.5" width="13" height="9" rx="1" fill="{0}" stroke="{1}"/>'
             '<path d="M2 4 L8 9 L14 4" fill="none" stroke="{1}"/>')
_PAGE = '<path d="M3 1.5 H10 L13 4.5 V14.5 H3 Z" fill="#fff" stroke="#6a7a94"/>'
_FOLDER = '<path d="M1.5 13.5 V3.5 H6 L7.5 5 H14.5 V13.5 Z" fill="#ffd766" stroke="#b98a16"/>'
_PLUG = ('<path d="M5 1.5 V5 M11 1.5 V5" stroke="#4b5a73" stroke-width="2"/>'
         '<path d="M3 5 H13 V8 C13 13 3 13 3 8 Z" fill="{0}" stroke="{1}"/>'
         '<path d="M8 12 V15.5" stroke="#4b5a73" stroke-width="2"/>')
_WAVE = '<path d="M1 8 H4 V4 H8 V12 H12 V8 H15" fill="none" stroke="{0}" stroke-width="1.8"/>'
_DOT = '<circle cx="8" cy="8" r="5" fill="{0}" stroke="{1}"/>'
ICONS = {  # drawn on a 16 x 16 grid
    "app": '<rect x="0.5" y="0.5" width="15" height="15" rx="3" fill="#2f5fae"/>'
           '<path d="M2 8 H4.5 V4.5 H8 V11.5 H11.5 V8 H14" fill="none" stroke="#fff" stroke-width="1.6"/>',
    "add": _FOLDER + '<path d="M11.5 8 V15 M8 11.5 H15" stroke="#1e8e3e" stroke-width="2.4"/>',
    "folder": _FOLDER,
    "trace": _PAGE + '<path d="M5 6 H11 M5 8.5 H11 M5 11 H11" stroke="#3169c6"/>',
    "sym": _PAGE + '<path d="M5 9 H6.5 V6.5 H9 V11.5 H11" fill="none" stroke="#98a3b5" stroke-width="1.4"/>',
    "sym_on": _PAGE + '<path d="M4.5 9 L7.2 11.8 L12 5.5" fill="none" stroke="#1e8e3e" stroke-width="2.2"/>',
    "delete": '<path d="M3.5 3.5 L12.5 12.5 M12.5 3.5 L3.5 12.5" stroke="#c5221f" stroke-width="2.4"/>',
    "edit": '<path d="M2.5 13.5 L3.5 10 L11 2.5 L13.5 5 L6 12.5 Z" fill="#ffd766" stroke="#7d6112"/>',
    "connect": _PLUG.format("#57b36a", "#1e7a37"),
    "disconnect": _PLUG.format("#e5736d", "#a52320"),
    "record": '<circle cx="8" cy="8" r="6" fill="#d93025" stroke="#96180f"/>',
    "stop": '<rect x="3" y="3" width="10" height="10" fill="#3c4a63"/>',
    "play": '<path d="M4 2 L13.5 8 L4 14 Z" fill="#1e8e3e"/>',
    "pause": '<path d="M5 2.5 V13.5 M11 2.5 V13.5" stroke="#3c4a63" stroke-width="3.2"/>',
    "send": '<path d="M1 2 L15 8 L1 14 L3.5 8 Z" fill="#3169c6"/>'
            '<path d="M3.5 8 H9" stroke="#fff" stroke-width="1.4"/>',
    "cycle": '<path d="M13 8 A5 5 0 1 1 10.5 3.7" fill="none" stroke="#3169c6" stroke-width="2"/>'
             '<path d="M9.5 0.5 L14.5 3.5 L9.8 7 Z" fill="#3169c6"/>',
    "filter": '<path d="M1.5 2.5 H14.5 L9.5 8.5 V14 L6.5 12 V8.5 Z" fill="#8fb1e6" stroke="#35579a"/>',
    "message": _ENVELOPE.format("#fff7d6", "#a07d1c"),
    "receive": _ENVELOPE.format("#d8f0dd", "#1e7a37"),
    "transmit": _ENVELOPE.format("#dbe7fb", "#2c57a5"),
    "signal": _WAVE.format("#12a594"),
    "table": '<rect x="1.5" y="2.5" width="13" height="11" fill="#fff" stroke="#5a6f94"/>'
             '<rect x="2" y="3" width="12" height="3" fill="#8fb1e6"/>'
             '<path d="M2 9.5 H14 M6.5 6 V13" stroke="#5a6f94"/>',
    "graph": '<rect x="1.5" y="1" width="14" height="13.5" fill="#fff"/><path d="M2 1.5 V14 H15" fill="none" stroke="#5a6f94" stroke-width="1.4"/>'
             '<path d="M3 11 L6 6 L9 9 L14 3" fill="none" stroke="#d93025" stroke-width="1.8"/>',
    "faults": '<path d="M8 1.5 L15 14 H1 Z" fill="#ffc93c" stroke="#a87800"/>'
              '<path d="M8 5.5 V10 M8 11.2 V12.8" stroke="#3a2c00" stroke-width="1.7"/>',
    "bus": '<path d="M1 8 H15 M4 8 V3 M8 8 V13 M12 8 V3" stroke="#8fa6cc" stroke-width="1.8"/>'
           '<circle cx="4" cy="3" r="2" fill="#6ea3ff"/><circle cx="8" cy="13" r="2" fill="#4cc46a"/>'
           '<circle cx="12" cy="3" r="2" fill="#ffb400"/>',
    "details": '<circle cx="8" cy="8" r="6.5" fill="#fff"/>'
               '<path d="M8 7 V12 M8 3.8 V5.6" stroke="#3169c6" stroke-width="2"/>',
    "unchecked": '<rect x="1.5" y="1.5" width="13" height="13" rx="2" fill="#fff" stroke="#6a7a94"/>',
    "checked": '<rect x="1.5" y="1.5" width="13" height="13" rx="2" fill="#3169c6" stroke="#2c57a5"/>'
               '<path d="M4 8 L7 11 L12 5" fill="none" stroke="#fff" stroke-width="2"/>',
    "off": _DOT.format("#b4bccb", "#7c8698"),
    "good": _DOT.format("#34b354", "#1e7a37"),
    "warning": _DOT.format("#ffb400", "#a87800"),
}


def _grey(match):
    """Turn one colour into a light grey, for the icons of disabled buttons."""
    digits = match[1] if len(match[1]) == 6 else "".join(2 * digit for digit in match[1])
    red, green, blue = bytes.fromhex(digits)
    level = 150 + round((0.3 * red + 0.6 * green + 0.1 * blue) * 0.3)
    return f"#{level:02x}{level:02x}{level:02x}"


def load_icons(root):
    """Return {name: image}. The caller must keep it, or Tk drops the images."""
    def image(body, zoom=1, width=19):  # 3 pixels more than drawn: space before the text
        return tk.PhotoImage(
            master=root, format=f"svg -scale {zoom}",
            data=f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="16">{body}</svg>')

    icons = {name: image(body) for name, body in ICONS.items()}
    for name, body in ICONS.items():
        icons[f"{name} disabled"] = image(re.sub(r"#(\w{6}|\w{3})\b", _grey, body))
    icons["app"], icons["app_large"] = image(ICONS["app"], width=16), image(ICONS["app"], 3, 16)
    return icons


def apply(root, icons):
    """Set the look of all ttk widgets."""
    style = ttk.Style(root)
    style.theme_use("clam")  # the Windows theme ignores most colours
    flat = {"bordercolor": BORDER, "lightcolor": BAR, "darkcolor": BAR}
    style.configure(".", background=BAR, foreground=INK, focuscolor=BORDER, **flat)
    style.configure("Caption.TLabel", background=CAPTION, foreground="white", padding=(6, 3),
                    font=("Segoe UI Semibold", 9))
    style.configure("TPanedwindow", background=FRAME)
    style.configure("Sash", sashthickness=6, background=FRAME, bordercolor=FRAME,
                    lightcolor=FRAME, darkcolor=FRAME, gripcount=0)

    style.configure("TButton", padding=(6, 3), relief="flat", anchor="center", width=0,
                    bordercolor=BAR)
    style.map("TButton", foreground=[("disabled", INK_OFF)],
              background=[("disabled", BAR), ("pressed", PRESSED), ("active", HOVER)],
              bordercolor=[("disabled", BAR), ("active", "#d9a400"), ("focus", BORDER)],
              lightcolor=[("pressed", PRESSED), ("active", HOVER)],
              darkcolor=[("pressed", PRESSED), ("active", HOVER)])
    style.configure("Dialog.TButton", padding=(12, 3), bordercolor=BORDER, background="#f4f7fb")
    style.element_create("Box.indicator", "image", icons["unchecked"],
                         ("disabled", "selected", icons["checked disabled"]),
                         ("disabled", icons["unchecked disabled"]), ("selected", icons["checked"]))
    style.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
        ("Box.indicator", {"side": "left"}),
        ("Checkbutton.focus", {"side": "left", "children": [("Checkbutton.label", {"sticky": "nswe"})]})]})])
    style.map("TCheckbutton", background=[("active", BAR)], foreground=[("disabled", INK_OFF)])
    for box in ("TEntry", "TCombobox"):
        style.configure(box, fieldbackground="white", padding=2, lightcolor="white", darkcolor="white",
                        selectbackground=SELECTION, selectforeground="white")
        style.map(box, fieldbackground=[("disabled", BAR), ("readonly", "white")],
                  foreground=[("disabled", INK_OFF)], bordercolor=[("focus", SELECTION)],
                  lightcolor=[("focus", "white")])
    style.configure("TCombobox", background=BAR, arrowcolor=INK, arrowsize=13)
    style.map("TCombobox", background=[("disabled", BAR), ("active", HOVER)],
              selectbackground=[("readonly", "white")], selectforeground=[("readonly", INK)])
    root.option_add("*TCombobox*Listbox.selectBackground", SELECTION)

    style.configure("TNotebook", background=CAPTION, tabmargins=(4, 4, 4, 0), bordercolor=CAPTION,
                    lightcolor=CAPTION, darkcolor=CAPTION)
    style.configure("TNotebook.Tab", padding=(10, 3), background=CAPTION, foreground="white",
                    bordercolor=CAPTION, lightcolor=CAPTION, darkcolor=CAPTION)
    style.map("TNotebook.Tab", padding=[("selected", (10, 3))], expand=[("selected", (0, 0, 0, 0))],
              background=[("selected", SELECTED_TAB), ("active", "#6b85b3")],
              lightcolor=[("selected", SELECTED_TAB), ("active", "#6b85b3")],
              foreground=[("selected", INK)])

    style.configure("Treeview", rowheight=21, background="white", fieldbackground="white",
                    stripedbackground=STRIPE, borderwidth=0, lightcolor="white", bordercolor="white")
    style.map("Treeview", background=[("selected", SELECTION)], foreground=[("selected", "white")])
    style.configure("Treeview.Heading", background="#edf1f7", foreground=INK, relief="flat",
                    padding=(4, 3), bordercolor="#c9d3e2", lightcolor="#edf1f7", darkcolor="#c9d3e2")
    style.map("Treeview.Heading", background=[("active", HOVER)])
    for bar in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(bar, background="#c3cedf", troughcolor="#eef2f8", bordercolor="#eef2f8",
                        lightcolor="#c3cedf", darkcolor="#c3cedf", arrowcolor="#4b5a73", gripcount=0,
                        arrowsize=13)
        style.map(bar, background=[("disabled", "#eef2f8"), ("active", "#9fb3d1")],
                  lightcolor=[("disabled", "#eef2f8")], darkcolor=[("disabled", "#eef2f8")],
                  arrowcolor=[("disabled", "#c3cedf")])
    root.configure(background=FRAME)
