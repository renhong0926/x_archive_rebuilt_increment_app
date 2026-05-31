$ErrorActionPreference = "Stop"

python -m pip install pyinstaller
python -m PyInstaller `
  --noconfirm `
  --windowed `
  --name "X Archive Builder" `
  x_archive_app.py

Write-Host "Built: dist\X Archive Builder.exe"
