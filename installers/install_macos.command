#!/bin/bash
# AetherForge Studio — macOS one-click installer (Intel & Apple Silicon).
#
# Double-click this file in Finder, or run:
#   bash installers/install_macos.command
#
# It creates a local virtual environment, installs the Python dependencies,
# generates app_icon.png / .ico / .icns, builds a native "AetherForge Studio.app"
# on the Desktop and launches it. The bundle also appears in the Dock.

set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

APP_NAME="AetherForge Studio"
VENV_DIR="$ROOT/venv"
NO_LAUNCH=0

for arg in "$@"; do
    case "$arg" in
        --no-launch) NO_LAUNCH=1 ;;
        --help|-h)
            sed -n '1,16p' "$0"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 2
            ;;
    esac
done

chmod +x "$0" 2>/dev/null || true

echo "=============================================================="
echo " ${APP_NAME} — macOS installer"
echo "=============================================================="
echo " Project: $ROOT"
echo " Architecture: $(uname -m) · macOS $(sw_vers -productVersion 2>/dev/null || echo '?')"

# ----------------------------------------------------------------------
# 1. Python 3.10+
# ----------------------------------------------------------------------
PYTHON=""
for candidate in \
    /opt/homebrew/bin/python3.13 \
    /opt/homebrew/bin/python3.12 \
    /opt/homebrew/bin/python3.11 \
    /opt/homebrew/bin/python3.10 \
    /usr/local/bin/python3.13 \
    /usr/local/bin/python3.12 \
    /usr/local/bin/python3.11 \
    /usr/local/bin/python3.10 \
    python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
        if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
            PYTHON="$(command -v "$candidate")"
            break
        fi
    fi
done

if [ -z "$PYTHON" ]; then
    echo "ERROR: Python 3.10+ was not found." >&2
    echo "Install Python 3.12 from https://www.python.org/downloads/macos/" >&2
    echo "or run: brew install python@3.12" >&2
    echo "Then double-click this installer again." >&2
    read -r -p "Press Enter to close..." _ || true
    exit 1
fi
echo " Python: $PYTHON ($("$PYTHON" --version 2>&1))"

# Tkinter is only needed for the optional graphical wizard. The .command
# installer works without it.
if ! "$PYTHON" -c "import tkinter" >/dev/null 2>&1; then
    echo " Note: tkinter is unavailable; the terminal installer will be used."
fi

# ----------------------------------------------------------------------
# 2. Virtual environment
# ----------------------------------------------------------------------
VENV_PY="$VENV_DIR/bin/python"
if [ ! -x "$VENV_PY" ]; then
    echo "[1/5] Creating the virtual environment ..."
    "$PYTHON" -m venv "$VENV_DIR"
else
    echo "[1/5] Virtual environment found."
fi

# ----------------------------------------------------------------------
# 3. Dependencies
# ----------------------------------------------------------------------
echo "[2/5] Updating pip ..."
"$VENV_PY" -m pip install --upgrade pip setuptools wheel

echo "[3/5] Installing dependencies (PySide6, Fluent Widgets, httpx, Pillow) ..."
"$VENV_PY" -m pip install --prefer-binary --no-input -r requirements.txt

echo "[4/5] Checking sources and generating icons ..."
"$VENV_PY" -m compileall -q core ui main.py
"$VENV_PY" -m core.branding --force

echo "[5/5] Building the native .app bundle ..."
"$VENV_PY" -m core.desktop_shortcut --force

APP_PATH="$HOME/Desktop/AetherForge Studio.app"
echo
echo "AetherForge Studio installed."
echo "  app      : $APP_PATH"
echo "  command  : $VENV_PY $ROOT/main.py"
echo "  logs     : $HOME/Library/Logs/AetherForgeStudio/launcher.log"

if [ "$NO_LAUNCH" -eq 1 ]; then
    echo " Launch skipped (--no-launch)."
    exit 0
fi

if [ -d "$APP_PATH" ]; then
    echo " Opening AetherForge Studio ..."
    open "$APP_PATH"
else
    echo " WARNING: .app bundle not found; starting main.py directly." >&2
    exec "$VENV_PY" "$ROOT/main.py"
fi
