#!/usr/bin/env bash
# AetherForge Studio — Linux one-click installer (Ubuntu/Debian/Fedora/Arch/openSUSE).
#
# Usage:
#   bash installers/install_linux.sh
#   bash installers/install_linux.sh --skip-system   # dependencies already installed
#   bash installers/install_linux.sh --no-launch
#
# The script installs the system libraries Qt Multimedia/XCB needs, creates a
# local virtual environment, installs Python dependencies, generates the
# PNG/ICO/ICNS icons and adds a .desktop entry to the Desktop and application
# menu (GNOME, KDE, XFCE, …). Wayland and X11 are both supported.

set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

APP_NAME="AetherForge Studio"
VENV_DIR="$ROOT/venv"
SKIP_SYSTEM=0
NO_LAUNCH=0

for arg in "$@"; do
    case "$arg" in
        --skip-system) SKIP_SYSTEM=1 ;;
        --no-launch)   NO_LAUNCH=1 ;;
        --help|-h)
            sed -n '1,20p' "$0"
            exit 0
            ;;
        *)
            echo "Unknown option: $arg" >&2
            exit 2
            ;;
    esac
done

# Make this script executable when it was extracted without the bit set.
chmod +x "$0" 2>/dev/null || true

echo "=============================================================="
echo " ${APP_NAME} — Linux installer"
echo "=============================================================="
echo " Project: $ROOT"
if [ -n "${WAYLAND_DISPLAY:-}" ]; then
    echo " Session: Wayland (${WAYLAND_DISPLAY})"
elif [ -n "${DISPLAY:-}" ]; then
    echo " Session: X11 (${DISPLAY})"
else
    echo " Session: no DISPLAY/WAYLAND_DISPLAY detected (headless?)"
fi

# ----------------------------------------------------------------------
# 1. Python 3.10+
# ----------------------------------------------------------------------
PYTHON=""
for candidate in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
        if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
            PYTHON="$(command -v "$candidate")"
            break
        fi
    fi
done

if [ -z "$PYTHON" ]; then
    echo "ERROR: Python 3.10+ was not found." >&2
    echo "Install it with your package manager (python3) and rerun this script." >&2
    exit 1
fi
echo " Python: $PYTHON ($("$PYTHON" --version 2>&1))"

# ----------------------------------------------------------------------
# 2. System packages (Qt xcb, OpenGL, GStreamer codecs, tkinter)
# ----------------------------------------------------------------------
as_root() {
    if [ "$(id -u)" -eq 0 ]; then
        "$@"
    elif command -v sudo >/dev/null 2>&1; then
        if [ -t 0 ]; then
            sudo "$@"
        else
            sudo -n "$@"
        fi
    else
        echo "WARNING: sudo is not available; install these packages manually: $*" >&2
        return 1
    fi
}

install_system_packages() {
    if [ "$SKIP_SYSTEM" -eq 1 ]; then
        echo " Skipping system package installation (--skip-system)."
        return 0
    fi

    local id=""
    local like=""
    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        id="${ID:-}"
        like="${ID_LIKE:-}"
    fi

    echo " Installing system packages for Qt / GStreamer / XCB ..."
    case "$id $like" in
        *debian*|*ubuntu*|*linuxmint*|*pop*)
            as_root apt-get update -y || true
            as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y \
                python3 python3-venv python3-pip python3-tk \
                libxcb-cursor0 libxcb-xinerama0 libxkbcommon-x11-0 \
                libgl1 libegl1 libdbus-1-3 libnss3 \
                gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
                gstreamer1.0-plugins-bad gstreamer1.0-libav ffmpeg || true
            ;;
        *fedora*)
            as_root dnf install -y \
                python3 python3-pip python3-tkinter \
                xcb-util-cursor libxkbcommon-x11 mesa-libGL mesa-libEGL \
                dbus-libs nss \
                gstreamer1-plugins-base gstreamer1-plugins-good \
                gstreamer1-plugins-bad-free gstreamer1-libav ffmpeg || true
            ;;
        *arch*|*manjaro*)
            as_root pacman -Sy --needed --noconfirm \
                python tk python-pip xcb-util-cursor libxkbcommon xorg-xrandr \
                mesa dbus nss \
                gst-plugins-base gst-plugins-good gst-plugins-bad gst-libav ffmpeg || true
            ;;
        *opensuse*|*suse*)
            as_root zypper --non-interactive install \
                python3 python3-pip python3-tk \
                libxcb-cursor0 libxkbcommon-x11-0 libGL1 libEGL1 \
                libdbus-1-3 mozilla-nss \
                gstreamer-plugins-base gstreamer-plugins-good \
                gstreamer-plugins-bad gstreamer-plugins-libav ffmpeg || true
            ;;
        *)
            echo " WARNING: unknown distribution '$id'. Install manually:" >&2
            echo "   python3-venv, python3-tk, libxcb-cursor0, libgl1," >&2
            echo "   gstreamer1.0-plugins-good, gstreamer1.0-libav" >&2
            ;;
    esac
}

if ! "$PYTHON" -c "import venv" >/dev/null 2>&1; then
    install_system_packages
fi
if ! command -v gst-inspect-1.0 >/dev/null 2>&1; then
    install_system_packages
fi

# ----------------------------------------------------------------------
# 3. Virtual environment and Python dependencies
# ----------------------------------------------------------------------
VENV_PY="$VENV_DIR/bin/python"
if [ ! -x "$VENV_PY" ]; then
    echo "[1/5] Creating the virtual environment ..."
    if ! "$PYTHON" -m venv "$VENV_DIR"; then
        echo "ERROR: venv creation failed. Install python3-venv (Debian/Ubuntu)." >&2
        exit 1
    fi
else
    echo "[1/5] Virtual environment found."
fi

echo "[2/5] Updating pip ..."
"$VENV_PY" -m pip install --upgrade pip setuptools wheel

echo "[3/5] Installing dependencies ..."
"$VENV_PY" -m pip install --prefer-binary --no-input -r requirements.txt

echo "[4/5] Checking sources and generating icons ..."
"$VENV_PY" -m compileall -q core ui main.py
"$VENV_PY" -m core.branding --force

echo "[5/5] Creating the Linux desktop entry ..."
"$VENV_PY" -m core.desktop_shortcut --force

echo
echo "AetherForge Studio installed."
echo "  launcher : $HOME/Desktop/AetherForgeStudio.desktop"
echo "  menu     : $HOME/.local/share/applications/AetherForgeStudio.desktop"
echo "  command  : $VENV_PY $ROOT/main.py"

if [ "$NO_LAUNCH" -eq 1 ]; then
    echo " Launch skipped (--no-launch)."
    exit 0
fi

if [ -z "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    echo " No graphical session detected; start the app later with:"
    echo "   $VENV_PY $ROOT/main.py"
    exit 0
fi

echo " Starting AetherForge Studio ..."
exec "$VENV_PY" "$ROOT/main.py"
