#!/usr/bin/env bash
# macOS / Linux launcher
set -e
cd "$(dirname "$0")"
if [ ! -x ".venv/bin/python" ]; then
  echo "[1/2] Creating virtual environment..."
  python3 -m venv .venv
  echo "[2/2] Installing dependencies..."
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
fi
exec .venv/bin/python run.py "$@"
