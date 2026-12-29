#!/usr/bin/env bash
# One-click dependency setup for macOS / Linux
set -euo pipefail

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
echo "Setting up Python virtual environment in $SKILL_DIR/.venv ..."
python3 -m venv "$SKILL_DIR/.venv"
"$SKILL_DIR/.venv/bin/pip" install --upgrade pip
"$SKILL_DIR/.venv/bin/pip" install -r "$SKILL_DIR/requirements.txt"
"$SKILL_DIR/.venv/bin/python" -c "import guitarpro, PIL, numpy, scipy, certifi, yt_dlp; print('All dependencies installed successfully!')"
