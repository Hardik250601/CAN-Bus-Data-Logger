"""Self-check of validation.py. Run: python test_validation.py"""
import csv
import tempfile
from datetime import timezone
from pathlib import Path

import can

from can_recorder import load_sym
from validation import check_trace, save_csv, save_html, summary

SYM = """FormatVersion=6.0 // test
Title="Validation"

{SENDRECEIVE}

[Engine]
ID=18FEF100h
Type=Extended
Len=8
CycleTime=100
Sig=Speed 0
Sig=Temp 16
Sig=Load 24
Sig=Lamp 32
Sig=Level 40

[Silent]
ID=18FEF200h
Type=Extended
Len=8
CycleTime=100
Sig=Load 0

{SIGNALS}
Sig=Speed unsigned 16 /u:rpm /f:0.125 /max:8031 /min:0
Sig=Temp unsigned 8 /u:C /o:-40 /max:100 /min:-40
Sig=Load unsigned 8 /u:% /max:100 /min:0
Sig=Lamp unsigned 2 /max:3 /min:0
Sig=Level unsigned 8
"""


def main():
    with tempfile.TemporaryDirectory() as folder:
        sym = Path(folder, "v.sym")
        sym.write_text(SYM, encoding="cp1252")
        symbols = load_sym(sym)

        def frame(number, speed=8000, temp=120, load=50, lamp=3, level=7, step=0.1, size=8):
            data = speed.to_bytes(2, "little") + bytes([temp, load, lamp, level, 0, 0])
            return can.Message(arbitration_id=0x18FEF100, is_extended_id=True, data=data[:size],
                               timestamp=1000 + number * step)

        def check(frames, limits=None):
            return {r.row.replace("18FEF100x", "E"): r
                    for r in check_trace(frames, symbols, limits or {}, timezone.utc)}

        good = check([frame(n, load=n) for n in range(50)])
        assert good["E"].state == "PASS" and "typical 100.0 ms" in good["E"].found, good["E"]
        assert good["E/Load"].state == "PASS" and good["E/Load"].found == "0 to 49 %"
        # Limits that allow every value must never look like a pass.
        assert good["E/Speed"].state == good["E/Level"].state == "NOT CHECKED"
        assert "never changes" in good["E/Speed"].note and "never changes" not in good["E/Load"].note
        assert good["E/Lamp"].state == "NO DATA"
        assert good["18FEF200x"].state == "NOT RECEIVED" and "18FEF200x/Load" not in good

        # 200 - 40 = 160 C is too high; FF is "not available" and FE an error code, not values.
        bad = check([frame(n, temp={3: 200, 4: 255}.get(n, 120), load=254 if n == 5 else 50)
                     for n in range(50)])
        assert bad["E/Temp"].state == "FAIL" and bad["E/Temp"].found == "80 to 160 C"
        assert "in 1 messages, first at 00:16:40.300" in bad["E/Temp"].note
        assert "not available in 2 %" in bad["E/Temp"].note
        assert bad["E/Load"].state == "CHECK" and bad["E/Load"].found == "50 to 50 %"

        # Own limits win over the .sym file; one empty field keeps the .sym value.
        own = check([frame(n) for n in range(50)],
                    {"18FEF100x/Speed": [None, 900.0], "18FEF100x/Load": [60.0, None], "18FEF100x": [50.0]})
        assert own["E/Speed"].state == "FAIL" and own["E/Speed"].expected == "0 to 900 rpm (own)"
        assert own["E/Load"].state == "FAIL" and own["E/Load"].expected == "60 to 100 % (own)"
        assert own["E"].state == "FAIL" and own["E"].note == "wrong cycle time"

        # Cycle time, pauses (also at the end of the trace) and short messages.
        assert check([frame(n, step=0.119) for n in range(50)])["E"].state == "PASS"
        assert check([frame(n, step=0.13) for n in range(50)])["E"].state == "FAIL"
        pause = check([frame(n) for n in range(60) if not 20 < n < 40])["E"]
        assert pause.state == "CHECK" and pause.note == "pause of 2.0 s at 00:16:42.000", pause
        other = can.Message(arbitration_id=0x123, is_extended_id=False, timestamp=1010)
        assert "pause of 5.1 s" in check([frame(n) for n in range(50)] + [other])["E"].note
        assert "shorter than 8" in check([frame(n, size=4) for n in range(50)])["E"].note
        assert check([frame(0)])["E"].state == "PASS"  # one message: no cycle time to judge

        results = check_trace([frame(n) for n in range(50)], symbols, {}, timezone.utc)
        assert summary(results) == ["Messages: 1 PASS, 1 NOT RECEIVED",
                                    "Signals: 2 PASS, 2 NOT CHECKED, 1 NO DATA"], summary(results)
        report, table = Path(folder, "r.html"), Path(folder, "r.csv")
        save_html(report, results, "<trace>.trc", ["v.sym"])
        text = report.read_text(encoding="utf-8")
        assert "&lt;trace&gt;.trc" in text and text.count("<tr class=") == 7
        save_csv(table, results)
        rows = list(csv.reader(table.open(encoding="utf-8-sig", newline="")))
        assert len(rows) == 8 and rows[1][:3] == ["18FEF100", "Engine", "PASS"], rows
    print("OK")


if __name__ == "__main__":
    main()
