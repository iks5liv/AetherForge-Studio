"""Cross-platform operating-system layer for AetherForge Studio.

The module is intentionally dependency-free: it only uses the Python standard
library and can be imported before PySide6.  Every OS-specific decision in the
application (storage folders, desktop integration, dark-mode detection,
Fluent/Mica support, opening files in the native file manager, first-frame
extraction) goes through this single module.

Supported targets
-----------------
* Windows 10 and Windows 11 (x86_64 / arm64)
* Linux with X11 or Wayland (XDG directories)
* macOS 11+ on Intel (x86_64) and Apple Silicon (arm64)
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Iterable

# ----------------------------------------------------------------------
# Canonical application locations
# ----------------------------------------------------------------------

APP_FOLDER_NAME = "AetherForgeStudio"
APP_DISPLAY_NAME = "AetherForge Studio"
RESULT_FOLDER_NAME = "AetherForge"
APP_BUNDLE_IDENTIFIER = "app.aetherforge.studio"

# Windows known-folder GUIDs (used for OneDrive-redirected Desktop/Pictures).
_FOLDERID_DESKTOP = "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"
_FOLDERID_PICTURES = "33E28130-4E1E-4676-835A-98395C3BC3BB"


# ----------------------------------------------------------------------
# Platform / architecture detection
# ----------------------------------------------------------------------


def is_windows() -> bool:
    return sys.platform.startswith("win")


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def platform_key() -> str:
    """Return a short stable key: ``windows``, ``macos``, ``linux`` or ``other``."""

    if is_windows():
        return "windows"
    if is_macos():
        return "macos"
    if is_linux():
        return "linux"
    return "other"


def platform_label() -> str:
    """Human readable platform name used in the UI and log files."""

    if is_windows():
        return "Windows 11" if is_windows_11() else "Windows 10"
    if is_macos():
        version = platform.mac_ver()[0] or "macOS"
        return f"macOS {version}".strip()
    if is_linux():
        return f"Linux {platform.release()}".strip()
    return platform.system() or "Unknown"


def architecture() -> str:
    """Normalised CPU architecture: ``x86_64``, ``arm64``, ``x86`` …"""

    machine = (platform.machine() or "").strip().lower()
    aliases = {
        "amd64": "x86_64",
        "x64": "x86_64",
        "x86-64": "x86_64",
        "i386": "x86",
        "i686": "x86",
        "aarch64": "arm64",
        "armv8": "arm64",
        "armv8l": "arm64",
        "arm64e": "arm64",
    }
    return aliases.get(machine, machine or "unknown")


def is_arm() -> bool:
    return architecture() in {"arm64", "armv7", "armv6"}


def is_x86() -> bool:
    return architecture() in {"x86_64", "x86"}


def is_64bit() -> bool:
    return sys.maxsize > 2**32


def python_executable() -> Path:
    return Path(sys.executable).resolve()


def windows_build() -> int:
    """Windows build number, or ``0`` on other systems / unusual builds."""

    if not is_windows():
        return 0
    try:
        return int(sys.getwindowsversion().build)
    except Exception:
        try:
            return int(platform.version().split(".")[2])
        except Exception:
            return 0


def is_windows_11() -> bool:
    return is_windows() and windows_build() >= 22000


def is_windows_10() -> bool:
    return is_windows() and 0 < windows_build() < 22000


def session_type() -> str:
    """Display server on Linux, or ``desktop`` on Windows/macOS."""

    if is_windows() or is_macos():
        return "desktop"
    if not is_linux():
        return "unknown"
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    desktop = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
    if desktop in {"wayland", "x11"}:
        return desktop
    if os.environ.get("DISPLAY"):
        return "x11"
    return "unknown"


def is_wayland() -> bool:
    return session_type() == "wayland"


def is_x11() -> bool:
    return session_type() == "x11"


def is_frozen() -> bool:
    """True when running from a PyInstaller build."""

    return bool(getattr(sys, "frozen", False))


def bundle_root() -> Path:
    """Root that contains ``main.py`` in source mode or bundled resources."""

    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def resource_path(relative: str | Path) -> Path:
    """Resolve a bundled resource both in source and frozen builds."""

    candidate = Path(relative)
    if candidate.is_absolute():
        return candidate
    return bundle_root() / candidate


# ----------------------------------------------------------------------
# XDG helpers
# ----------------------------------------------------------------------


def home_dir() -> Path:
    return Path.home()


def xdg_config_home() -> Path:
    raw = os.environ.get("XDG_CONFIG_HOME", "").strip()
    return Path(raw).expanduser() if raw else home_dir() / ".config"


def xdg_data_home() -> Path:
    raw = os.environ.get("XDG_DATA_HOME", "").strip()
    return Path(raw).expanduser() if raw else home_dir() / ".local" / "share"


def xdg_cache_home() -> Path:
    raw = os.environ.get("XDG_CACHE_HOME", "").strip()
    return Path(raw).expanduser() if raw else home_dir() / ".cache"


def _xdg_user_dir(key: str, fallback: Path) -> Path:
    """Read ``$XDG_CONFIG_HOME/user-dirs.dirs`` and expand ``$HOME``."""

    config = xdg_config_home() / "user-dirs.dirs"
    try:
        for raw_line in config.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            if name.strip() != key:
                continue
            value = value.strip().strip("\"'")
            value = value.replace("$HOME", str(home_dir())).replace(
                "${HOME}", str(home_dir())
            )
            if value:
                return Path(value).expanduser()
    except (OSError, ValueError):
        pass
    return fallback


# ----------------------------------------------------------------------
# Windows known folders
# ----------------------------------------------------------------------


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _windows_known_folder(guid_text: str) -> Path | None:
    """Resolve a ``FOLDERID_*`` through the Windows Shell API.

    Works with Desktop folders redirected to OneDrive or another drive.  Any
    failure (including running on a stripped-down Windows build) returns
    ``None`` so callers can fall back to an environment path.
    """

    if not is_windows():
        return None
    try:
        import uuid
        from ctypes import wintypes

        guid = _GUID.from_buffer_copy(uuid.UUID(guid_text).bytes_le)
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_GUID),
            wintypes.DWORD,
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_wchar_p),
        ]
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        buffer = ctypes.c_wchar_p()
        result = shell32.SHGetKnownFolderPath(
            ctypes.byref(guid), 0, None, ctypes.byref(buffer)
        )
        if result != 0 or not buffer.value:
            return None
        try:
            return Path(buffer.value)
        finally:
            ole32.CoTaskMemFree(ctypes.cast(buffer, ctypes.c_void_p))
    except Exception:
        return None


def _windows_desktop_from_registry() -> Path | None:
    if not is_windows():
        return None
    try:
        import winreg
    except Exception:
        return None
    locations = (
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
        r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
    )
    for key_path in locations:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                raw, _ = winreg.QueryValueEx(key, "Desktop")
        except OSError:
            continue
        expanded = os.path.expandvars(str(raw)).strip()
        if expanded:
            return Path(expanded)
    return None


# ----------------------------------------------------------------------
# User directories
# ----------------------------------------------------------------------


def desktop_dir() -> Path:
    """Effective Desktop folder for the current user."""

    if is_windows():
        for finder in (
            lambda: _windows_known_folder(_FOLDERID_DESKTOP),
            _windows_desktop_from_registry,
        ):
            found = finder()
            if found is not None:
                return found
        return home_dir() / "Desktop"
    if is_macos():
        return home_dir() / "Desktop"
    if is_linux():
        return _xdg_user_dir("XDG_DESKTOP_DIR", home_dir() / "Desktop")
    return home_dir() / "Desktop"


def pictures_dir() -> Path:
    """Effective Pictures folder for the current user."""

    if is_windows():
        found = _windows_known_folder(_FOLDERID_PICTURES)
        if found is not None:
            return found
        userprofile = Path(os.environ.get("USERPROFILE", str(home_dir())))
        candidate = userprofile / "Pictures"
        if candidate.exists():
            return candidate
        onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
        if onedrive:
            candidate = Path(onedrive) / "Pictures"
            if candidate.exists():
                return candidate
        return candidate
    if is_macos():
        return home_dir() / "Pictures"
    if is_linux():
        return _xdg_user_dir("XDG_PICTURES_DIR", home_dir() / "Pictures")
    return home_dir() / "Pictures"


def output_dir() -> Path:
    """Default folder for generated photos and videos."""

    return pictures_dir() / RESULT_FOLDER_NAME


def app_data_dir() -> Path:
    """Persistent application data (settings, SQLite history, logs, cache).

    * Windows: ``%APPDATA%\\AetherForgeStudio``
    * macOS:   ``~/Library/Application Support/AetherForgeStudio``
    * Linux:   ``$XDG_DATA_HOME/AetherForgeStudio`` (``~/.local/share``)
    """

    if is_windows():
        base = os.environ.get("APPDATA", "").strip()
        root = Path(base) if base else home_dir() / "AppData" / "Roaming"
    elif is_macos():
        root = home_dir() / "Library" / "Application Support"
    elif is_linux():
        root = xdg_data_home()
    else:
        root = home_dir() / f".{APP_FOLDER_NAME.lower()}"
    return root / APP_FOLDER_NAME


def app_config_dir() -> Path:
    """Configuration directory following each OS convention."""

    if is_windows():
        return app_data_dir()
    if is_macos():
        return home_dir() / "Library" / "Application Support" / APP_FOLDER_NAME
    if is_linux():
        return xdg_config_home() / APP_FOLDER_NAME
    return home_dir() / f".{APP_FOLDER_NAME.lower()}"


def app_cache_dir() -> Path:
    if is_windows():
        base = os.environ.get("LOCALAPPDATA", "").strip()
        root = Path(base) if base else home_dir() / "AppData" / "Local"
        return root / APP_FOLDER_NAME / "cache"
    if is_macos():
        return home_dir() / "Library" / "Caches" / APP_FOLDER_NAME
    if is_linux():
        return xdg_cache_home() / APP_FOLDER_NAME
    return app_data_dir() / "cache"


def log_dir() -> Path:
    return app_data_dir() / "logs"


def menu_dir() -> Path:
    """Application-menu directory (Linux) or ``~/Applications`` (macOS)."""

    if is_linux():
        return xdg_data_home() / "applications"
    if is_macos():
        return home_dir() / "Applications"
    return app_data_dir()


# ----------------------------------------------------------------------
# System appearance
# ----------------------------------------------------------------------


def _windows_transparency_enabled() -> bool:
    if not is_windows():
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "EnableTransparency")
        return bool(int(value))
    except Exception:
        return True


def is_remote_session() -> bool:
    if not is_windows():
        return False
    try:
        return bool(ctypes.windll.user32.GetSystemMetrics(0x1000))  # SM_REMOTESESSION
    except Exception:
        return False


def system_theme() -> str:
    """Return ``dark``, ``light`` or ``auto`` from the native OS setting."""

    try:
        if is_windows():
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(value) else "dark"
        if is_macos():
            completed = subprocess.run(
                ["defaults", "read", "-g", "AppleInterfaceStyle"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=2,
                check=False,
            )
            return "dark" if b"dark" in completed.stdout.lower() else "light"
        if is_linux():
            for command in (
                ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                ["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"],
                [
                    "kreadconfig6",
                    "--file",
                    "kdeglobals",
                    "--group",
                    "General",
                    "--key",
                    "ColorScheme",
                ],
                [
                    "kreadconfig5",
                    "--file",
                    "kdeglobals",
                    "--group",
                    "General",
                    "--key",
                    "ColorScheme",
                ],
            ):
                executable = shutil.which(command[0])
                if not executable:
                    continue
                completed = subprocess.run(
                    [executable, *command[1:]],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=2,
                    check=False,
                )
                text = completed.stdout.decode("utf-8", "replace").strip().lower()
                if "prefer-dark" in text or "dark" in text:
                    return "dark"
                if "prefer-light" in text or "light" in text:
                    return "light"
            gtk_theme = os.environ.get("GTK_THEME", "").lower()
            if "dark" in gtk_theme:
                return "dark"
            if gtk_theme:
                return "light"
    except Exception:
        pass
    return "auto"


def is_dark_mode() -> bool:
    return system_theme() == "dark"


# ----------------------------------------------------------------------
# Fluent / Mica / transparent window support
# ----------------------------------------------------------------------


def mica_available() -> bool:
    """Windows 11 Mica is usable on this machine.

    Windows 10 (build < 22000), remote sessions, disabled transparency and
    high-contrast themes all return ``False`` so callers can fall back to the
    plain Fluent background instead of calling DWM and crashing.
    """

    if not is_windows() or windows_build() < 22000:
        return False
    if is_remote_session():
        return False
    if not _windows_transparency_enabled():
        return False
    try:
        if ctypes.windll.user32.GetHighContrast() != 0:
            return False
    except Exception:
        pass
    return True


def acrylic_available() -> bool:
    """Acrylic works on Windows 10 1809+ and Windows 11."""

    if not is_windows() or windows_build() < 17763:
        return False
    if is_remote_session() or not _windows_transparency_enabled():
        return False
    return True


def native_transparency_available() -> bool:
    return mica_available() or acrylic_available()


def appearance_effect_name() -> str:
    if mica_available():
        return "Mica"
    if acrylic_available():
        return "Acrylic"
    if is_macos():
        return "Vibrancy"
    if is_linux():
        return "Fluent"
    return "Fluent"


# ----------------------------------------------------------------------
# Qt / multimedia environment
# ----------------------------------------------------------------------


def configure_qt_environment() -> None:
    """Prepare environment variables *before* ``QApplication`` is created.

    On Linux the helper respects an explicit ``QT_QPA_PLATFORM`` and otherwise
    lets Qt auto-select Wayland; on pure X11 it selects ``xcb`` so the app never
    falls into a non-existent platform plugin.  Windows and macOS need no
    platform override.
    """

    if is_linux():
        platform_plugin = os.environ.get("QT_QPA_PLATFORM", "").strip()
        if not platform_plugin:
            if os.environ.get("WAYLAND_DISPLAY"):
                # Qt 6 prefers Wayland when both backends are present. Leave it.
                pass
            elif os.environ.get("DISPLAY"):
                os.environ["QT_QPA_PLATFORM"] = "xcb"
        # Qt 6.5+ ships an FFmpeg multimedia backend; GStreamer remains a valid
        # user override. Never force a backend that may be missing: the video
        # player has a preview/poster fallback when codecs are unavailable.
    elif is_macos():
        os.environ.setdefault("QT_MAC_WANTS_LAYER", "1")


def set_app_user_model_id(app_id: str) -> bool:
    """Give the Windows taskbar a stable identity for the app icon.

    Safe no-op on macOS and Linux.  Never raises: an unavailable Shell API
    must not prevent the application from starting.
    """

    if not is_windows():
        return False
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id))
        return True
    except Exception:
        return False


def media_backend_name() -> str:
    override = os.environ.get("QT_MEDIA_BACKEND", "").strip()
    if override:
        return override
    if is_macos():
        return "AVFoundation"
    if is_windows():
        return "Windows Media Foundation"
    if is_linux():
        return "FFmpeg (Qt 6)"
    return "Qt Multimedia"


def gstreamer_available() -> bool:
    """Best-effort check for Linux GStreamer runtime libraries."""

    if not is_linux():
        return False
    if shutil.which("gst-inspect-1.0"):
        return True
    candidates = (
        Path("/usr/lib/x86_64-linux-gnu/libgstreamer-1.0.so.0"),
        Path("/usr/lib/aarch64-linux-gnu/libgstreamer-1.0.so.0"),
        Path("/usr/lib64/libgstreamer-1.0.so.0"),
        Path("/usr/lib/libgstreamer-1.0.so.0"),
    )
    return any(path.exists() for path in candidates)


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None


def ffmpeg_extract_frame(
    video_path: str | Path, timeout: float = 10.0, seek_seconds: float = 0.3
) -> bytes | None:
    """Extract one PNG frame with the system ``ffmpeg`` binary.

    Used as a preview fallback on Linux systems where Qt Multimedia lacks the
    required GStreamer/FFmpeg codecs.  Returns the PNG bytes or ``None``.
    """

    executable = shutil.which("ffmpeg")
    if not executable:
        return None
    source = Path(video_path)
    if not source.is_file():
        return None
    command = [
        executable,
        "-v",
        "error",
        "-ss",
        f"{max(0.0, float(seek_seconds)):.2f}",
        "-i",
        str(source),
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-vcodec",
        "png",
        "-",
    ]
    kwargs: dict = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "timeout": timeout,
    }
    if is_windows():
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(command, check=False, **kwargs)
    except Exception:
        return None
    if completed.returncode != 0 or not completed.stdout:
        return None
    return completed.stdout


# ----------------------------------------------------------------------
# Python / virtual-environment launchers
# ----------------------------------------------------------------------


def venv_dir(root: str | Path | None = None) -> Path:
    base = Path(root) if root else bundle_root()
    return base / "venv"


def venv_python(
    root: str | Path | None = None, windowed: bool = False
) -> Path:
    """Return the interpreter inside ``venv``/``.venv`` (or the current one)."""

    base = Path(root) if root else bundle_root()
    candidates: list[Path] = []
    for folder in ("venv", ".venv"):
        if is_windows():
            scripts = base / folder / "Scripts"
            if windowed:
                candidates.append(scripts / "pythonw.exe")
            candidates.append(scripts / "python.exe")
        else:
            candidates.append(base / folder / "bin" / "python")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    executable = Path(sys.executable)
    if is_windows() and windowed:
        sibling = executable.with_name("pythonw.exe")
        if sibling.exists():
            return sibling
    return executable


def pythonw_executable(root: str | Path | None = None) -> Path:
    """Backward-compatible alias used by the desktop-shortcut module."""

    return venv_python(root, windowed=True)


def launch_command(
    root: str | Path | None = None, windowed: bool = False
) -> list[str]:
    base = Path(root) if root else bundle_root()
    return [str(venv_python(base, windowed=windowed)), str(base / "main.py")]


def no_window_flags() -> int:
    """Creation flags that suppress a console window where supported."""

    if is_windows():
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


# ----------------------------------------------------------------------
# Native shell integration
# ----------------------------------------------------------------------


def file_manager_name() -> str:
    if is_windows():
        return "Проводник"
    if is_macos():
        return "Finder"
    if is_linux():
        return "файловый менеджер"
    return "файловый менеджер"


def open_path(path: str | Path) -> bool:
    """Open a file or folder with the default OS application."""

    target = Path(path).expanduser()
    try:
        if is_windows():
            os.startfile(str(target))  # type: ignore[attr-defined]
            return True
        if is_macos():
            subprocess.Popen(
                ["open", str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        if is_linux():
            executable = shutil.which("xdg-open")
            if executable:
                subprocess.Popen(
                    [executable, str(target)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True
        return webbrowser.open(target.as_uri())
    except Exception:
        try:
            return webbrowser.open(target.as_uri())
        except Exception:
            return False


def reveal_in_file_manager(path: str | Path) -> bool:
    """Show a file *selected* in Explorer / Finder / the Linux file manager.

    * Windows: ``explorer /select,"path"``
    * macOS:   ``open -R "path"``
    * Linux:   ``xdg-open "folder"`` (selection is not standardised)
    """

    target = Path(path).expanduser()
    try:
        if target.is_dir():
            return open_path(target)
        if not target.exists():
            return open_path(target.parent if target.parent.exists() else home_dir())
        if is_windows():
            command = f'explorer /select,"{target}"'
            subprocess.Popen(command, shell=False)
            return True
        if is_macos():
            subprocess.Popen(
                ["open", "-R", str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        if is_linux():
            folder = target.parent
            executable = shutil.which("xdg-open")
            if executable:
                subprocess.Popen(
                    [executable, str(folder)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True
        return open_path(target.parent)
    except Exception:
        return False


def open_url(url: str) -> bool:
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


# ----------------------------------------------------------------------
# Diagnostics
# ----------------------------------------------------------------------


def summary() -> dict[str, str]:
    """Structured platform information for logs and the About panel."""

    return {
        "platform": platform_label(),
        "key": platform_key(),
        "system": platform.system(),
        "release": platform.release(),
        "version": platform.version(),
        "architecture": architecture(),
        "python": platform.python_version(),
        "session": session_type(),
        "theme": system_theme(),
        "effect": appearance_effect_name(),
        "media_backend": media_backend_name(),
        "data_dir": str(app_data_dir()),
        "output_dir": str(output_dir()),
        "desktop_dir": str(desktop_dir()),
        "ffmpeg": "yes" if ffmpeg_available() else "no",
        "gstreamer": "yes" if gstreamer_available() else "no",
    }


def summary_line() -> str:
    info = summary()
    return (
        f"{info['platform']} · {info['architecture']} · Python {info['python']} · "
        f"session {info['session']} · media {info['media_backend']}"
    )


def ensure_directories(paths: Iterable[str | Path]) -> list[Path]:
    """Create every folder that can be created, returning the failures."""

    failed: list[Path] = []
    for raw in paths:
        path = Path(raw).expanduser()
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError:
            failed.append(path)
    return failed


if __name__ == "__main__":  # pragma: no cover - manual diagnostics
    for key, value in summary().items():
        print(f"{key:>15}: {value}")
