"""Native desktop integration for AetherForge Studio (Windows / Linux / macOS).

The module creates the platform-native launcher that users expect:

* Windows 10/11 — ``AetherForge Studio.lnk`` on the real Desktop (OneDrive and
  redirected profiles are handled through the Shell API) that starts
  ``venv\\Scripts\\pythonw.exe`` so no console window appears.
* Linux — an XDG ``AetherForgeStudio.desktop`` entry on the Desktop **and** in
  ``~/.local/share/applications`` so the app appears in GNOME/KDE application
  menus.  The file is made executable and marked as trusted when possible.
* macOS — a real ``AetherForge Studio.app`` bundle with ``Contents/MacOS``,
  ``Info.plist`` and ``Contents/Resources/app_icon.icns``; it can be launched
  from the Desktop, from Finder and from the Dock.

All OS-specific path logic lives in :mod:`core.platform_utils`.
"""

from __future__ import annotations

import base64
import logging
import os
import plistlib
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from . import platform_utils as pu
from .branding import (
    APP_DESCRIPTION,
    APP_ID,
    APP_NAME,
    APP_VERSION,
    ensure_icon_assets,
    icon_icns_path,
    project_root,
)

LOGGER = logging.getLogger(__name__)


def shortcut_display_name() -> str:
    if pu.is_windows():
        return f"{APP_NAME}.lnk"
    if pu.is_macos():
        return f"{APP_NAME}.app"
    return f"{pu.APP_FOLDER_NAME}.desktop"


def shortcut_filename() -> str:
    if pu.is_windows():
        return f"{APP_NAME}.lnk"
    if pu.is_macos():
        return f"{APP_NAME}.app"
    return f"{pu.APP_FOLDER_NAME}.desktop"


SHORTCUT_NAME = shortcut_filename()


@dataclass(frozen=True)
class ShortcutResult:
    """Outcome of a desktop-shortcut creation request."""

    ok: bool
    path: Path | None
    created: bool
    existed: bool
    method: str = ""
    error: str = ""

    @property
    def message(self) -> str:
        if self.ok and self.created:
            return f"Ярлык создан: {self.path}"
        if self.ok and self.existed:
            return f"Ярлык уже на рабочем столе: {self.path}"
        return self.error or "Не удалось создать ярлык."


# ----------------------------------------------------------------------
# Shared locations
# ----------------------------------------------------------------------


def desktop_directory() -> Path:
    """Effective Desktop folder for the current user."""

    return pu.desktop_dir()


def applications_directory() -> Path:
    """Where Linux application-menu entries or macOS user apps live."""

    return pu.menu_dir()


def shortcut_path() -> Path:
    return desktop_directory() / shortcut_filename()


def shortcut_exists() -> bool:
    try:
        return shortcut_path().exists()
    except Exception:
        return False


def _no_window_flag() -> int:
    return pu.no_window_flags()


def _stable_icons(base: Path) -> dict[str, Path]:
    """Return icon paths that remain valid after a packaged app exits.

    In source mode the assets folder is permanent.  In a PyInstaller build the
    assets live in the temporary ``_MEIPASS`` directory, so launchers must
    reference a copy inside the per-user data folder instead.
    """

    assets = ensure_icon_assets(base)
    if not pu.is_frozen():
        return {"png": assets.png, "ico": assets.ico, "icns": assets.icns}
    target = pu.app_data_dir() / "icons"
    target.mkdir(parents=True, exist_ok=True)
    resolved: dict[str, Path] = {}
    for kind in ("png", "ico", "icns"):
        source = getattr(assets, kind)
        if source.exists():
            destination = target / source.name
            try:
                shutil.copy2(source, destination)
                resolved[kind] = destination
                continue
            except OSError:
                pass
        resolved[kind] = source
    return resolved


def _launch_executable() -> Path:
    """Executable a packaged build should be launched from."""

    appimage = os.environ.get("APPIMAGE", "").strip()
    if appimage:
        return Path(appimage)
    return Path(sys.executable).resolve()



# ----------------------------------------------------------------------
# Windows: .lnk through PowerShell / COM
# ----------------------------------------------------------------------


def _ps_quote(value: object) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _ps_preamble() -> list[str]:
    """Force UTF-8 on the PowerShell console streams.

    Without this, paths containing Cyrillic characters come back decoded with
    the OEM code page and no longer match the real file-system paths.
    """

    return [
        "$OutputEncoding = New-Object System.Text.UTF8Encoding($false)",
        "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)",
        "[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)",
    ]


def _powershell_executable() -> Path | None:
    if not pu.is_windows():
        return None
    located = shutil.which("powershell.exe") or shutil.which("powershell")
    if located:
        return Path(located)
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    candidate = (
        Path(system_root)
        / "System32"
        / "WindowsPowerShell"
        / "v1.0"
        / "powershell.exe"
    )
    return candidate if candidate.exists() else None


def _run_powershell(lines: list[str], timeout: float) -> tuple[int, str, str]:
    """Execute PowerShell lines and return ``(returncode, stdout, stderr)``."""

    executable = _powershell_executable()
    if executable is None:
        return -1, "", "PowerShell не найден."
    encoded = base64.b64encode(
        "\n".join(_ps_preamble() + lines).encode("utf-16-le")
    ).decode("ascii")
    try:
        completed = subprocess.run(
            [
                str(executable),
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                encoded,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            creationflags=_no_window_flag(),
        )
    except Exception as exc:  # pragma: no cover - host dependent
        return -1, "", str(exc)
    stdout = completed.stdout.decode("utf-8-sig", "replace")
    stderr = completed.stderr.decode("utf-8-sig", "replace")
    return completed.returncode, stdout, stderr


def _same_path(left: str | Path | None, right: str | Path | None) -> bool:
    if not left or not right:
        return False
    try:
        a = os.path.normcase(os.path.abspath(str(left).strip().strip('"')))
        b = os.path.normcase(os.path.abspath(str(right).strip().strip('"')))
    except (OSError, ValueError):
        return False
    return a == b


def _create_via_powershell(
    link: Path,
    target: Path,
    script: Path | None,
    working_dir: Path,
    icon: Path | None,
) -> bool:
    executable = _powershell_executable()
    if executable is None:
        return False
    icon_location = f"{icon},0" if icon else f"{target},0"
    arguments = f'"{script}"' if script else ""
    lines = [
        "$ErrorActionPreference = 'Stop'",
        "$ws = New-Object -ComObject WScript.Shell",
        f"$sc = $ws.CreateShortcut({_ps_quote(link)})",
        f"$sc.TargetPath = {_ps_quote(target)}",
        f"$sc.Arguments = {_ps_quote(arguments)}",
        f"$sc.WorkingDirectory = {_ps_quote(working_dir)}",
        f"$sc.IconLocation = {_ps_quote(icon_location)}",
        f"$sc.Description = {_ps_quote(APP_DESCRIPTION)}",
        "$sc.WindowStyle = 1",
        "$sc.Save()",
        f"if (-not (Test-Path -LiteralPath {_ps_quote(link)})) {{ exit 2 }}",
        "exit 0",
    ]
    code, stdout, stderr = _run_powershell(lines, timeout=60)
    if code == 0 and link.exists():
        return True
    detail = (stderr or stdout or "PowerShell вернул ошибку").strip()
    raise RuntimeError(detail[:400])


def _create_via_com(
    link: Path,
    target: Path,
    script: Path | None,
    working_dir: Path,
    icon: Path | None,
) -> bool:
    try:
        import pythoncom  # type: ignore
        from win32com.client import Dispatch  # type: ignore
    except Exception:
        return False
    pythoncom.CoInitialize()
    try:
        shell = Dispatch("WScript.Shell")
        shortcut = shell.CreateShortcut(str(link))
        shortcut.TargetPath = str(target)
        shortcut.Arguments = f'"{script}"' if script else ""
        shortcut.WorkingDirectory = str(working_dir)
        shortcut.IconLocation = f"{icon},0" if icon else f"{target},0"
        shortcut.Description = APP_DESCRIPTION
        shortcut.WindowStyle = 1
        shortcut.Save()
        return link.exists()
    finally:
        try:
            pythoncom.CoUninitialize()
        except Exception:
            pass


def _read_shortcut_target(link: Path) -> str | None:
    """Return the current target of an existing Windows shortcut."""

    if _powershell_executable() is None:
        return None
    lines = [
        "$ws = New-Object -ComObject WScript.Shell",
        f"$sc = $ws.CreateShortcut({_ps_quote(link)})",
        "Write-Output $sc.TargetPath",
    ]
    code, stdout, _ = _run_powershell(lines, timeout=30)
    if code != 0:
        return None
    lines_out = [line.strip() for line in stdout.splitlines() if line.strip()]
    return lines_out[0] if lines_out else None


def _ensure_windows(
    base: Path, desktop: Path, force: bool
) -> ShortcutResult:
    link = desktop / shortcut_filename()
    existed = link.exists()
    if pu.is_frozen():
        target = _launch_executable()
        script: Path | None = None
        working_dir = target.parent
    else:
        target = pu.pythonw_executable(base)
        script = base / "main.py"
        working_dir = base
    if existed and not force:
        current = _read_shortcut_target(link)
        if current is None or _same_path(current, target):
            return ShortcutResult(True, link, False, True, "existing")

    icon: Path | None = None
    try:
        candidate = _stable_icons(base)["ico"]
        icon = candidate if candidate.exists() else None
    except Exception as exc:  # pragma: no cover - icon is best effort
        LOGGER.warning("Icon generation before shortcut failed: %s", exc)

    errors: list[str] = []
    for method, factory in (
        ("powershell", _create_via_powershell),
        ("com", _create_via_com),
    ):
        try:
            if factory(link, target, script, working_dir, icon):
                LOGGER.info("Desktop shortcut created via %s: %s", method, link)
                return ShortcutResult(True, link, True, existed, method)
        except Exception as exc:
            errors.append(f"{method}: {exc}")
    return ShortcutResult(
        False,
        link,
        False,
        existed,
        "",
        "; ".join(errors) or "Не удалось создать ярлык.",
    )


# ----------------------------------------------------------------------
# Linux: XDG .desktop entry
# ----------------------------------------------------------------------


def _desktop_quote(value: str | Path) -> str:
    """Quote one ``Exec=`` argument according to the Desktop Entry spec."""

    text = str(value)
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("`", "\\`")
        .replace("$", "\\$")
    )
    return f'"{escaped}"'


def _desktop_entry_text(base: Path) -> str:
    icons = _stable_icons(base)
    icon = icons["png"]
    if pu.is_frozen():
        target = _launch_executable()
        exec_line = _desktop_quote(target)
        working_dir = target.parent
    else:
        python = pu.venv_python(base)
        script = base / "main.py"
        exec_line = f"{_desktop_quote(python)} {_desktop_quote(script)}"
        working_dir = base
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.5\n"
        f"Name={APP_NAME}\n"
        f"GenericName=AI Photo & Video Studio\n"
        f"Comment={APP_DESCRIPTION}\n"
        f"Exec={exec_line}\n"
        f"Path={working_dir}\n"
        f"Icon={icon}\n"
        "Terminal=false\n"
        "StartupNotify=true\n"
        f"StartupWMClass={pu.APP_FOLDER_NAME}\n"
        "Categories=Graphics;Video;AudioVideo;2DGraphics;RasterGraphics;\n"
        "Keywords=AI;Image;Video;Generation;OpenCode;Flux;StableDiffusion;\n"
        "MimeType=image/png;image/jpeg;video/mp4;\n"
        "Actions=NewWindow;\n"
        "\n"
        "[Desktop Action NewWindow]\n"
        "Name=Открыть новое окно\n"
        f"Exec={exec_line}\n"
    )


def _write_executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    try:
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass


def _mark_desktop_trusted(path: Path) -> None:
    """GNOME requires the ``metadata::trusted`` flag to launch desktop icons."""

    gio = shutil.which("gio")
    if not gio:
        return
    try:
        subprocess.run(
            [gio, "set", str(path), "metadata::trusted", "true"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except Exception:
        pass


def _ensure_linux(base: Path, desktop: Path, force: bool) -> ShortcutResult:
    entry = desktop / shortcut_filename()
    menu_entry = applications_directory() / shortcut_filename()
    existed = entry.exists() and menu_entry.exists()
    desired = _desktop_entry_text(base)

    if not force and existed:
        try:
            if entry.read_text(encoding="utf-8") == desired and menu_entry.read_text(
                encoding="utf-8"
            ) == desired:
                return ShortcutResult(True, entry, False, True, "existing")
        except OSError:
            pass

    try:
        ensure_icon_assets(base)
    except Exception as exc:
        LOGGER.warning("Icon generation before .desktop failed: %s", exc)

    errors: list[str] = []
    try:
        _write_executable(entry, desired)
        _mark_desktop_trusted(entry)
    except OSError as exc:
        errors.append(f"desktop: {exc}")

    try:
        menu_dir = applications_directory()
        menu_dir.mkdir(parents=True, exist_ok=True)
        _write_executable(menu_entry, desired)
    except OSError as exc:
        errors.append(f"applications: {exc}")

    # Refresh the menu cache when the helper exists; failures are harmless.
    for command in (
        ["update-desktop-database", str(applications_directory())],
        ["gtk-update-icon-cache", "-q", str(base / "assets")],
    ):
        executable = shutil.which(command[0])
        if executable:
            try:
                subprocess.run(
                    [executable, *command[1:]],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                )
            except Exception:
                pass

    if entry.exists():
        LOGGER.info("Linux desktop entry created: %s", entry)
        return ShortcutResult(
            True,
            entry,
            True,
            existed,
            "xdg-desktop-entry" if not errors else "xdg-desktop-entry (partial)",
        )
    return ShortcutResult(
        False,
        entry,
        False,
        existed,
        "",
        "; ".join(errors) or "Не удалось создать .desktop ярлык.",
    )


# ----------------------------------------------------------------------
# macOS: native .app bundle
# ----------------------------------------------------------------------


def _macos_info_plist(base: Path, icon_name: str | None = None) -> dict:
    icon_name = icon_name or icon_icns_path(base).name
    return {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleIdentifier": APP_ID,
        "CFBundleExecutable": "launcher",
        "CFBundleIconFile": icon_name,
        "CFBundlePackageType": "APPL",
        "CFBundleSignature": "????",
        "CFBundleShortVersionString": APP_VERSION,
        "CFBundleVersion": APP_VERSION,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleDevelopmentRegion": "ru",
        "LSMinimumSystemVersion": "11.0",
        "LSApplicationCategoryType": "public.app-category.graphics-design",
        "NSHighResolutionCapable": True,
        "NSSupportsAutomaticGraphicsSwitching": True,
        "NSRequiresAquaSystemAppearance": False,
        "LSMultipleInstancesProhibited": False,
    }


def _macos_launcher_script(base: Path) -> str:
    python = pu.venv_python(base)
    script = base / "main.py"
    quoted_python = shlex_quote(str(python))
    quoted_script = shlex_quote(str(script))
    quoted_root = shlex_quote(str(base))
    return (
        "#!/bin/bash\n"
        "# AetherForge Studio launcher — generated by core.desktop_shortcut\n"
        "set -u\n"
        f'ROOT={quoted_root}\n'
        f'PYTHON={quoted_python}\n'
        'LOG_DIR="$HOME/Library/Logs/AetherForgeStudio"\n'
        'mkdir -p "$LOG_DIR" 2>/dev/null || true\n'
        'if [ ! -x "$PYTHON" ]; then\n'
        '    PYTHON="$(command -v python3 || command -v python || true)"\n'
        'fi\n'
        'if [ -z "${PYTHON:-}" ]; then\n'
        '    osascript -e \'display alert "AetherForge Studio" message "Python 3.11+ не найден. Запустите installers/install_macos.command."\' >/dev/null 2>&1 || true\n'
        '    exit 1\n'
        'fi\n'
        'cd "$ROOT" || exit 1\n'
        'export PYTHONUTF8=1\n'
        'export PYTHONIOENCODING=utf-8\n'
        f'exec "$PYTHON" {quoted_script} "$@" >>"$LOG_DIR/launcher.log" 2>&1\n'
    )


def shlex_quote(value: str) -> str:
    """POSIX single-quote without importing :mod:`shlex` on Windows."""

    return "'" + value.replace("'", "'\\''") + "'"


def _codesign_app(app_path: Path) -> None:
    """Ad-hoc sign the bundle so Gatekeeper is friendlier on first launch."""

    codesign = shutil.which("codesign")
    if not codesign:
        return
    try:
        subprocess.run(
            [codesign, "--force", "--deep", "--sign", "-", str(app_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=30,
            check=False,
        )
    except Exception:
        pass


def _ensure_macos(base: Path, desktop: Path, force: bool) -> ShortcutResult:
    app_path = desktop / shortcut_filename()
    contents = app_path / "Contents"
    macos_dir = contents / "MacOS"
    resources = contents / "Resources"
    launcher = macos_dir / "launcher"
    plist_path = contents / "Info.plist"

    existed = app_path.exists()
    desired_launcher = _macos_launcher_script(base)
    if not force and existed and launcher.exists():
        try:
            if launcher.read_text(encoding="utf-8") == desired_launcher:
                return ShortcutResult(True, app_path, False, True, "existing")
        except OSError:
            pass

    try:
        assets = ensure_icon_assets(base)
        icon = assets.icns if assets.icns.exists() else assets.png
    except Exception as exc:
        LOGGER.warning("Icon generation before .app failed: %s", exc)
        icon = None

    try:
        macos_dir.mkdir(parents=True, exist_ok=True)
        resources.mkdir(parents=True, exist_ok=True)
        _write_executable(launcher, desired_launcher)
        icon_name = icon.name if icon and icon.exists() else None
        with plist_path.open("wb") as handle:
            plistlib.dump(_macos_info_plist(base, icon_name), handle)
        (contents / "PkgInfo").write_bytes(b"APPL????")
        if icon and icon.exists():
            target_icon = resources / icon.name
            shutil.copy2(icon, target_icon)
    except OSError as exc:
        return ShortcutResult(
            False,
            app_path,
            False,
            existed,
            "",
            f"macOS bundle: {exc}",
        )

    _codesign_app(app_path)
    LOGGER.info("macOS application bundle created: %s", app_path)
    return ShortcutResult(True, app_path, True, existed, "macos-app-bundle")


def _ensure_macos_frozen(desktop: Path, force: bool) -> ShortcutResult:
    """Expose an already-bundled ``.app`` on the Desktop with a symlink.

    PyInstaller builds are real ``.app`` bundles; rebuilding a second bundle
    would only point at the temporary extraction directory.  A symlink is what
    Finder expects and keeps working after the build is moved to /Applications.
    """

    executable = _launch_executable()
    bundle = executable
    for parent in executable.parents:
        if parent.suffix == ".app":
            bundle = parent
            break
    if bundle.suffix != ".app":
        return ShortcutResult(
            False,
            None,
            False,
            False,
            "",
            "Запущенный файл не находится внутри .app-бандла.",
        )
    link = desktop / shortcut_filename()
    existed = link.exists() or link.is_symlink()
    if existed and not force:
        try:
            if link.resolve() == bundle.resolve():
                return ShortcutResult(True, link, False, True, "existing")
        except OSError:
            pass
    try:
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(bundle, target_is_directory=True)
    except OSError as exc:
        return ShortcutResult(
            False, link, False, existed, "", f"macOS symlink: {exc}"
        )
    LOGGER.info("macOS .app linked to the Desktop: %s -> %s", link, bundle)
    return ShortcutResult(True, link, True, existed, "macos-app-symlink")


# ----------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------


def ensure_desktop_shortcut(
    root: str | Path | None = None,
    force: bool = False,
    icon_path: str | Path | None = None,
) -> ShortcutResult:
    """Check for the desktop launcher and create it when missing."""

    base = Path(root) if root else project_root()
    try:
        desktop = desktop_directory()
        desktop.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        return ShortcutResult(
            False, None, False, False, "", f"Рабочий стол недоступен: {exc}"
        )

    if pu.is_windows():
        return _ensure_windows(base, desktop, force)
    if pu.is_macos():
        if pu.is_frozen():
            return _ensure_macos_frozen(desktop, force)
        return _ensure_macos(base, desktop, force)
    if pu.is_linux():
        return _ensure_linux(base, desktop, force)
    return ShortcutResult(
        False,
        None,
        False,
        False,
        "",
        f"Интеграция с рабочим столом не поддерживается на {pu.platform_label()}.",
    )


def create_desktop_shortcut(
    root: str | Path | None = None,
    force: bool = True,
) -> ShortcutResult:
    """Always (re)create the launcher — used by the Settings button."""

    return ensure_desktop_shortcut(root, force=force)


_RUNNING_TASKS: set = set()


def create_shortcut_async(
    on_finished,
    root: str | Path | None = None,
    force: bool = False,
):
    """Run :func:`ensure_desktop_shortcut` off the GUI thread.

    The task must not be deleted by ``QThreadPool`` (``autoDelete`` off) while
    Python still owns the object: deleting a Python-owned ``QRunnable`` from
    the pool thread while its wrapper is alive is a known source of access
    violations inside ``Qt6Core``.  The strong reference in ``_RUNNING_TASKS``
    guarantees the object outlives ``run()``.
    """

    from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

    class _Signals(QObject):
        finished = Signal(object)

    class _Task(QRunnable):
        def __init__(self) -> None:
            super().__init__()
            self.setAutoDelete(False)
            self.signals = _Signals()

        def run(self) -> None:  # pragma: no cover - thread body
            try:
                result = ensure_desktop_shortcut(root, force=force)
            except Exception as exc:
                result = ShortcutResult(False, None, False, False, "", str(exc))
            try:
                self.signals.finished.emit(result)
            except RuntimeError:
                LOGGER.debug("Shortcut finished after the Qt object was destroyed")

    task = _Task()
    task.signals.finished.connect(on_finished)
    task.signals.finished.connect(lambda *_: _RUNNING_TASKS.discard(task))
    _RUNNING_TASKS.add(task)
    QThreadPool.globalInstance().start(task)
    return task.signals


def wait_for_pending_shortcuts(timeout_ms: int = 10000) -> bool:
    """Block until background shortcut tasks finish (used while shutting down)."""

    if not _RUNNING_TASKS:
        return True
    try:
        from PySide6.QtCore import QThreadPool
    except Exception:  # pragma: no cover - Qt is always present in the app
        return False
    done = QThreadPool.globalInstance().waitForDone(int(timeout_ms))
    return bool(done)


# ----------------------------------------------------------------------
# CLI: python -m core.desktop_shortcut
# ----------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    force = "--force" in args or "-f" in args
    result = ensure_desktop_shortcut(force=force)
    if result.ok and result.created:
        print(f"{APP_NAME}: ярлык создан ({result.method})")
        print(f"  {result.path}")
        return 0
    if result.ok:
        print(f"{APP_NAME}: ярлык уже существует")
        print(f"  {result.path}")
        return 0
    print(f"{APP_NAME}: не удалось создать ярлык")
    print(f"  {result.error}")
    return 1


if __name__ == "__main__":  # pragma: no cover - script entry point
    raise SystemExit(main())
