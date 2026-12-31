@echo off
cd /d "%~dp0"
rem Load the app once with a visible window, so that a missing package is shown.
python -c "import can_recorder"
if errorlevel 1 (
    echo.
    echo The tool cannot start. If a module is missing, run:
    echo     python -m pip install python-can cantools
    pause
    exit /b 1
)
rem pythonw runs without a black window, which could be closed by accident while recording.
start "" pythonw can_recorder.py
