# CAN Bus Data Logger

A Windows tool to watch, record and analyse CAN bus messages. It works with a PCAN USB dongle from
PEAK-System, or without a cable through a small ESP32 logger that you can build yourself.

Load your `.sym` file, and the tool shows readable values such as engine speed or operating hours
instead of raw bytes. Recordings are saved as `.trc` files, which PCAN-Explorer uses too.

![Graph with three signals, example data](images/graph.png)

![Live values, example data](images/values.png)

*The pictures show invented example data.*

## What it can do

| Function | Description |
|---|---|
| Live view | Shows every received message with its values, unit, cycle time and count |
| Recording | Saves all messages as `.trc` (format 1.3). Can start a new file after a set size or time |
| Replay | Opens a recorded `.trc` file and plays it from 0.1x to 50x speed |
| Decoding | Uses one or several `.sym` files at the same time (version 5 and 6) |
| Variables | Tick the variables you need; the tool then shows only these |
| Transmit | Sends messages once or in a cycle. Values can be edited by signal name |
| Wireless | Receives CAN messages over Wi-Fi from the ESP32 logger |

The tabs show the same data in different ways:

- **Values:** the latest value of each signal
- **Trace:** all messages, line by line
- **Graph:** up to 8 signals over time, in one plot or one below the other
- **Faults:** active J1939 fault codes (DM1) as SPN and FMI
- **Validation:** checks a trace against the `.sym` file and your own limits, and saves a report
- **Changes:** when a variable changed, and how long each value lasted

## Requirements

- Windows 10 or 11
- CAN bus data logger
- Python 3 with `python-can` and `cantools`, unless you use the `.exe`

Opening and analysing recorded traces works without a data logger.

## Download

Get `CAN.Bus.Data.Logger.exe` from the
[Releases](https://github.com/Hardik250601/PCAN-Trace-Recorder/releases) page and double-click it.
Python is not needed. Windows may show a warning, because the file is not signed.

## Start the tool with Python

Install the two packages once:

```powershell
python -m pip install python-can==4.6.1 cantools==46.0.0
```

Then double-click **Run CAN Bus Data Logger.bat**.

### Build a single .exe file

The `.exe` also runs on PCs without Python:

```powershell
powershell -ExecutionPolicy Bypass -File build_exe.ps1
```

The result is `dist\CAN Bus Data Logger.exe`.

## Record a trace

1. Plug in the PCAN dongle and connect it to the CAN bus.
2. Click **Add files** and choose your `.sym` file (optional).
3. Choose the **Channel** and the **Bit rate** (125, 250, 500 or 1000 kbit/s).
4. Leave **Listen only** ticked if you only want to record. The tool then sends nothing.
5. Click **Connect**. The messages appear in the **Values** tab.
6. Click **Record** and choose a file name. Click it again to stop.

To look at a recording, click **Add files**, choose the `.trc` file, and use **Play** or the slider.

> **Warning:** messages that you send reach the real machine and can make it move or stop. Untick
> **Listen only** only if you know exactly what the message does and nobody is in danger.

## Wireless CAN logger (ESP32)

The folder [`esp32_can_logger`](esp32_can_logger) contains the program for a small device that
sends CAN messages to the PC over its own Wi-Fi. It only listens and never sends on the CAN bus.

- **Parts:** ESP32-C3 SuperMini, SN65HVD230 CAN module (3.3 V)
- **Optional:** microSD module (3.3 V) to record without a PC, and an 18650 battery with level display
- **Supply:** 12 V or 24 V from the machine

All connections are in the [wiring diagram](esp32_can_logger/wiring.svg).

![Wiring diagram](esp32_can_logger/wiring.svg)

**Set it up**

1. Open `esp32_can_logger.ino` in the Arduino IDE and set your own `WIFI_PASSWORD`
   (at least 8 characters). Do not publish the file with your password in it.
2. If you do not use the battery measurement, set `PIN_BATTERY` to `-1`.
3. Choose the board **ESP32C3 Dev Module**, set **USB CDC On Boot** to **Enabled**, and upload.
4. Connect the PC to the Wi-Fi **CAN-Logger**.
5. In the tool, choose the channel **WiFi 192.168.4.1** and click **Connect**.

## Project status

- The PC tool passes its self-tests, which use simulated CAN messages.
- Recording with a real PCAN dongle still has to be confirmed.
- The ESP32 program compiles, but has not been tested on real hardware yet.

## Files

| File | Content |
|---|---|
| `can_recorder.py` | Main program: window, connection, recording, replay and sending |
| `signal_graph.py`, `changes.py`, `faults.py`, `validation.py` | The tabs with the same names |
| `wireless.py` | Connection to the ESP32 logger |
| `style.py` | Colours and icons |
| `test_*.py` | Self-tests. Run them with, for example, `python test_can_recorder.py` |
| `build_exe.ps1` | Builds the `.exe` |
| `esp32_can_logger/` | ESP32 program and wiring diagram |

## Note

This is an independent project. It is not made or supported by PEAK-System. PCAN and PCAN-Explorer
are products of PEAK-System Technik GmbH.
