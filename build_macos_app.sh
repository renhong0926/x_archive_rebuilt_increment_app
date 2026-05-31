#!/usr/bin/env bash
set -euo pipefail

python3 -m PyInstaller \
  --noconfirm \
  --windowed \
  --name "X Archive Builder" \
  x_archive_app.py

echo "Built: dist/X Archive Builder.app"
