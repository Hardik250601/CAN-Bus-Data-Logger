# Builds dist\PCAN Trace Recorder.exe. Run it again after every change of the app.
# The build tools go into build\venv; the folder build can be deleted at any time.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = 'build\venv\Scripts\python.exe'

function Invoke-Step {
    & $args[0] @($args | Select-Object -Skip 1)
    if ($LASTEXITCODE) { throw "Step failed: $args" }
}

if (-not (Test-Path $python)) { Invoke-Step python -m venv build\venv }
Invoke-Step $python -m pip install --quiet --disable-pip-version-check python-can==4.6.1 cantools==46.0.0 pyinstaller==6.22.3
# python-can loads the PCAN driver module by name, so PyInstaller must be told about it.
Invoke-Step $python -m PyInstaller --noconfirm --log-level WARN --onefile --windowed --name 'PCAN Trace Recorder' --icon ..\app.ico --specpath build --workpath build\work --hidden-import can.interfaces.pcan can_recorder.py
Get-Item 'dist\PCAN Trace Recorder.exe' | Select-Object Name, Length
