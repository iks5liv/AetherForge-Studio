#!/usr/bin/env python3
"""Build standalone AetherForge Studio releases for the current OS.

The script wraps PyInstaller and produces the native artifact users expect:

* Windows  — ``AetherForge-Windows.exe`` (one-file, plus an Inno Setup
  installer when Inno Setup is available).
* macOS    — ``AetherForge Studio.app`` and ``AetherForge-macOS.dmg``.
* Linux    — an AppDir / ``AetherForge-Linux-x86_64.AppImage`` when
  ``appimagetool`` is installed, otherwise a portable zip of the onedir build.

Usage::

    python -m pip install -r requirements-build.txt
    python build_release.py
    python build_release.py --onefile --no-dmg
    python build_release.py --install-build-deps

The same script is used by ``.github/workflows/build-release.yml`` so a GitHub
tag automatically publishes installers for Windows, Linux, Intel macOS and
Apple Silicon macOS.
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import platform_utils  # noqa: E402
from core.branding import (  # noqa: E402
    APP_DESCRIPTION,
    APP_ID,
    APP_NAME,
    APP_VERSION,
    ensure_icon_assets,
    icon_icns_path,
    icon_ico_path,
    icon_png_path,
)

IS_WINDOWS = platform_utils.is_windows()
IS_MACOS = platform_utils.is_macos()
IS_LINUX = platform_utils.is_linux()

BUILD_NAME = "AetherForgeStudio"
DEFAULT_DIST = ROOT / "dist"
DEFAULT_BUILD = ROOT / "build"
RELEASE_DIR = ROOT / "release"


# ----------------------------------------------------------------------
# Process helpers
# ----------------------------------------------------------------------


def _env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if IS_LINUX and not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
        # Icon rendering needs a QGuiApplication; offscreen makes CI headless.
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
    return env


def run(command: list[str], *, check: bool = True, cwd: Path | None = None) -> int:
    print("$", " ".join(command), flush=True)
    completed = subprocess.run(
        command,
        cwd=str(cwd or ROOT),
        env=_env(),
        check=False,
    )
    if check and completed.returncode != 0:
        raise SystemExit(
            f"Команда завершилась с кодом {completed.returncode}: {' '.join(command)}"
        )
    return completed.returncode


def find_executable(*names: str) -> str | None:
    for name in names:
        located = shutil.which(name)
        if located:
            return located
    return None


def pyinstaller_available() -> bool:
    return (
        subprocess.run(
            [sys.executable, "-m", "PyInstaller", "--version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=_env(),
            check=False,
        ).returncode
        == 0
    )


def ensure_build_dependencies() -> None:
    if pyinstaller_available():
        print("PyInstaller: already installed")
        return
    requirements = ROOT / "requirements-build.txt"
    if not requirements.exists():
        raise SystemExit(
            "PyInstaller не установлен. Выполните: "
            f"{sys.executable} -m pip install pyinstaller"
        )
    run([sys.executable, "-m", "pip", "install", "-r", str(requirements)])


# ----------------------------------------------------------------------
# Icons
# ----------------------------------------------------------------------


def prepare_icons() -> dict[str, Path]:
    print("\n== Generating PNG / ICO / ICNS icons ==")
    run([sys.executable, "-m", "core.branding", "--force"])
    assets = ensure_icon_assets(ROOT, force=False)
    if not assets.png.exists():
        raise SystemExit("assets/app_icon.png не создан.")
    return {
        "png": icon_png_path(ROOT),
        "ico": icon_ico_path(ROOT),
        "icns": icon_icns_path(ROOT),
    }


# ----------------------------------------------------------------------
# PyInstaller
# ----------------------------------------------------------------------


def pyinstaller_command(args: argparse.Namespace, icons: dict[str, Path]) -> list[str]:
    icon: Path | None = None
    if IS_WINDOWS:
        icon = icons["ico"]
    elif IS_MACOS:
        icon = icons["icns"] if icons["icns"].exists() else icons["png"]

    onefile = args.onefile
    if onefile is None:
        onefile = IS_WINDOWS

    command: list[str] = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name",
        BUILD_NAME if not IS_MACOS else APP_NAME,
    ]
    if icon is not None:
        # Linux has no executable icon concept; PyInstaller would warn.
        command.extend(["--icon", str(icon)])
    command.extend([
        "--add-data",
        f"{ROOT / 'assets'}{os.pathsep}assets",
        "--collect-all",
        "qfluentwidgets",
        "--collect-data",
        "qfluentwidgets",
        "--hidden-import",
        "PySide6.QtMultimedia",
        "--hidden-import",
        "PySide6.QtMultimediaWidgets",
        "--hidden-import",
        "PySide6.QtNetwork",
        "--hidden-import",
        "PySide6.QtSvg",
        "--hidden-import",
        "PySide6.QtXml",
        "--hidden-import",
        "PySide6.QtOpenGLWidgets",
        "--paths",
        str(ROOT),
        "--distpath",
        str(DEFAULT_DIST),
        "--workpath",
        str(DEFAULT_BUILD),
        "--specpath",
        str(DEFAULT_BUILD),
    ])
    if IS_LINUX:
        command.extend(["--hidden-import", "PySide6.QtDBus"])
    if IS_MACOS:
        command.extend(["--osx-bundle-identifier", APP_ID])
        if args.target_arch:
            command.extend(["--target-arch", args.target_arch])
    if onefile:
        command.append("--onefile")
    else:
        command.append("--onedir")
    command.append(str(ROOT / "main.py"))
    return command


def run_pyinstaller(args: argparse.Namespace, icons: dict[str, Path]) -> Path:
    if DEFAULT_DIST.exists() and args.clean:
        shutil.rmtree(DEFAULT_DIST, ignore_errors=True)
    if DEFAULT_BUILD.exists() and args.clean:
        shutil.rmtree(DEFAULT_BUILD, ignore_errors=True)
    DEFAULT_DIST.mkdir(parents=True, exist_ok=True)

    print("\n== Running PyInstaller ==")
    run(pyinstaller_command(args, icons))

    if IS_MACOS:
        artifact = DEFAULT_DIST / f"{APP_NAME}.app"
        if not artifact.exists():
            raise SystemExit(f"PyInstaller не создал {artifact}")
        # Ad-hoc signature avoids the harshest Gatekeeper warnings for
        # unsigned local builds. A real Developer ID can be supplied later.
        codesign = find_executable("codesign")
        if codesign:
            run([codesign, "--force", "--deep", "--sign", "-", str(artifact)], check=False)
        return artifact
    if IS_WINDOWS:
        exe = DEFAULT_DIST / f"{BUILD_NAME}.exe"
        if not exe.exists():
            raise SystemExit(f"PyInstaller не создал {exe}")
        return exe
    onedir = DEFAULT_DIST / BUILD_NAME
    if onedir.exists():
        return onedir
    binary = DEFAULT_DIST / BUILD_NAME
    if binary.exists():
        return binary
    raise SystemExit("PyInstaller не создал ожидаемый Linux-артефакт.")


# ----------------------------------------------------------------------
# Windows: Inno Setup installer
# ----------------------------------------------------------------------


def _inno_setup_compiler() -> str | None:
    located = find_executable("iscc", "ISCC")
    if located:
        return located
    candidates = (
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    )
    return next((str(path) for path in candidates if path.exists()), None)


def build_windows_installer(exe: Path, icons: dict[str, Path], args: argparse.Namespace) -> Path | None:
    compiler = _inno_setup_compiler()
    if args.no_installer:
        return None
    if not compiler:
        print(
            "Inno Setup не найден — пропускаю .exe-инсталлятор. "
            "Установите Inno Setup 6 и повторите сборку."
        )
        return None
    output_name = "AetherForge-Windows-Setup"
    script = DEFAULT_BUILD / "aetherforge.iss"
    script.parent.mkdir(parents=True, exist_ok=True)
    # Inno Setup treats "{" as the start of a constant, so a literal brace has
    # to be doubled: AppId={{AetherForge...} keeps the AppId stable as a string.
    app_id_escaped = "{{" + APP_ID + "}"
    script.write_text(
        f"""[Setup]
AppId={app_id_escaped}
AppName={APP_NAME}
AppVersion={APP_VERSION}
AppPublisher=AetherForge
AppPublisherURL=https://aetherforge.app
AppSupportURL=https://aetherforge.app
DefaultDirName={{autopf}}\\AetherForge Studio
DefaultGroupName={APP_NAME}
DisableProgramGroupPage=yes
OutputDir={RELEASE_DIR}
OutputBaseFilename={output_name}
SetupIconFile="{icons['ico']}"
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={{app}}\\AetherForgeStudio.exe

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{exe}"; DestDir: "{{app}}"; DestName: "AetherForgeStudio.exe"; Flags: ignoreversion

[Icons]
Name: "{{group}}\\{APP_NAME}"; Filename: "{{app}}\\AetherForgeStudio.exe"
Name: "{{autodesktop}}\\{APP_NAME}"; Filename: "{{app}}\\AetherForgeStudio.exe"
Name: "{{group}}\\Удалить {APP_NAME}"; Filename: "{{uninstallexe}}"

[Run]
Filename: "{{app}}\\AetherForgeStudio.exe"; Description: "Запустить {APP_NAME}"; Flags: nowait postinstall skipifsilent
""",
        encoding="utf-8",
    )
    print("\n== Building Windows installer with Inno Setup ==")
    run([compiler, str(script)])
    installer = RELEASE_DIR / f"{output_name}.exe"
    return installer if installer.exists() else None


# ----------------------------------------------------------------------
# macOS: DMG
# ----------------------------------------------------------------------


def build_dmg(app_path: Path, args: argparse.Namespace) -> Path | None:
    if args.no_dmg:
        return None
    hdiutil = find_executable("hdiutil")
    if not hdiutil:
        print("hdiutil недоступен — пропускаю DMG.")
        return None
    dmg = RELEASE_DIR / "AetherForge-macOS.dmg"
    print("\n== Creating macOS DMG ==")
    # hdiutil occasionally aborts with "Resource busy" on shared CI runners while
    # a previous disk image is still detaching, so retry a few times and treat a
    # missing DMG as non-fatal (the .app zip is always produced).
    for attempt in range(1, 4):
        if dmg.exists():
            dmg.unlink()
        code = run(
            [
                hdiutil,
                "create",
                "-volname",
                APP_NAME,
                "-srcfolder",
                str(app_path),
                "-ov",
                "-format",
                "UDZO",
                str(dmg),
            ],
            check=False,
        )
        if code == 0 and dmg.exists():
            return dmg
        print(
            f"hdiutil failed (attempt {attempt}/3, exit code {code}); retrying...",
            flush=True,
        )
        time.sleep(5 * attempt)
    print("WARNING: DMG creation failed - shipping the .app zip instead.")
    return None


def copy_macos_app(app_path: Path) -> Path:
    destination = RELEASE_DIR / app_path.name
    if destination.exists():
        shutil.rmtree(destination, ignore_errors=True)
    ditto = find_executable("ditto")
    if ditto:
        run([ditto, str(app_path), str(destination)])
    else:
        shutil.copytree(app_path, destination)
    return destination


# ----------------------------------------------------------------------
# Linux: AppImage / portable zip
# ----------------------------------------------------------------------


def linux_arch() -> str:
    return "aarch64" if platform_utils.is_arm() else "x86_64"


def build_appimage(onedir: Path, icons: dict[str, Path], args: argparse.Namespace) -> Path | None:
    if args.no_appimage:
        return None
    appimagetool = find_executable("appimagetool", "appimagetool-x86_64.AppImage")
    if not appimagetool:
        print(
            "appimagetool не установлен — создаю портативный zip. "
            "Скачайте appimagetool с https://github.com/AppImage/appimagetool "
            "и повторите сборку для .AppImage."
        )
        return None

    appdir = DEFAULT_BUILD / "AetherForgeStudio.AppDir"
    if appdir.exists():
        shutil.rmtree(appdir, ignore_errors=True)
    bin_dir = appdir / "usr" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(onedir, bin_dir, dirs_exist_ok=True)

    # Launcher used by AppImage; keeps relative paths independent of $HOME.
    apprun = appdir / "AppRun"
    apprun.write_text(
        "#!/bin/sh\n"
        'HERE="$(dirname "$(readlink -f "$0")")"\n'
        f'exec "$HERE/usr/bin/{BUILD_NAME}" "$@"\n',
        encoding="utf-8",
    )
    apprun.chmod(0o755)

    icon = icons["png"]
    shutil.copy2(icon, appdir / "aetherforge-studio.png")
    shutil.copy2(icon, appdir / ".DirIcon")
    (appdir / "aetherforge-studio.desktop").write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        f"Comment={APP_DESCRIPTION}\n"
        "Exec=AetherForgeStudio\n"
        "Icon=aetherforge-studio\n"
        "Terminal=false\n"
        "Categories=Graphics;Video;AudioVideo;\n"
        "StartupWMClass=AetherForgeStudio\n",
        encoding="utf-8",
    )

    output = RELEASE_DIR / f"AetherForge-Linux-{linux_arch()}.AppImage"
    env = _env()
    env["ARCH"] = linux_arch()
    print("\n== Building Linux AppImage ==")
    completed = subprocess.run(
        [appimagetool, "--appimage-extract-and-run", str(appdir), str(output)]
        if appimagetool.endswith(".AppImage")
        else [appimagetool, str(appdir), str(output)],
        cwd=str(ROOT),
        env=env,
        check=False,
    )
    if completed.returncode != 0:
        print("appimagetool завершился с ошибкой; остаётся портативный zip.")
        return None
    return output if output.exists() else None


def build_linux_zip(onedir: Path) -> Path:
    archive = RELEASE_DIR / f"AetherForge-Linux-{linux_arch()}.zip"
    if archive.exists():
        archive.unlink()
    print("\n== Creating portable Linux zip ==")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(onedir.rglob("*")):
            if path.is_file():
                bundle.write(path, Path(BUILD_NAME) / path.relative_to(onedir))
    return archive


def build_linux_readme() -> Path:
    path = RELEASE_DIR / "README-Linux.txt"
    path.write_text(
        f"""{APP_NAME} {APP_VERSION} — Linux
========================================

Запуск из распакованного архива:
  ./{BUILD_NAME}/{BUILD_NAME}

Если встроенный видеоплеер не воспроизводит MP4, установите кодеки:
  Ubuntu/Debian : sudo apt install gstreamer1.0-plugins-good gstreamer1.0-libav ffmpeg
  Fedora        : sudo dnf install gstreamer1-plugins-good gstreamer1-libav ffmpeg
  Arch          : sudo pacman -S gst-plugins-good gst-libav ffmpeg

Wayland и X11 поддерживаются автоматически. При проблемах с платформенным
плагином задайте QT_QPA_PLATFORM=xcb или QT_QPA_PLATFORM=wayland.

Ярлык в меню приложений:
  python -m core.desktop_shortcut --force
""",
        encoding="utf-8",
    )
    return path


# ----------------------------------------------------------------------
# Release assembly
# ----------------------------------------------------------------------


def copy_common_docs() -> None:
    for name in ("README.md", "LICENSE", "requirements.txt"):
        source = ROOT / name
        if source.exists():
            shutil.copy2(source, RELEASE_DIR / name)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=f"Сборка автономного релиза {APP_NAME} для текущей ОС"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--onefile",
        dest="onefile",
        action="store_true",
        help="собрать один исполняемый файл (по умолчанию в Windows)",
    )
    mode.add_argument(
        "--onedir",
        dest="onefile",
        action="store_false",
        help="собрать папку с исполняемым файлом (по умолчанию в Linux/macOS)",
    )
    parser.set_defaults(onefile=None)
    parser.add_argument(
        "--install-build-deps",
        action="store_true",
        help="установить PyInstaller из requirements-build.txt",
    )
    parser.add_argument(
        "--target-arch",
        default="",
        help="macOS: universal2, x86_64 или arm64 (по умолчанию текущая)",
    )
    parser.add_argument("--no-dmg", action="store_true", help="не создавать macOS DMG")
    parser.add_argument(
        "--no-appimage", action="store_true", help="не создавать Linux AppImage"
    )
    parser.add_argument(
        "--no-installer", action="store_true", help="не создавать Windows Inno Setup"
    )
    parser.add_argument(
        "--no-clean", dest="clean", action="store_false", help="не удалять build/dist"
    )
    parser.set_defaults(clean=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    print("=" * 64)
    print(f" {APP_NAME} {APP_VERSION} — release builder")
    print(f" Host: {platform_utils.summary_line()}")
    print(f" Project: {ROOT}")
    print("=" * 64)

    if args.install_build_deps:
        ensure_build_dependencies()
    if not pyinstaller_available():
        raise SystemExit(
            "PyInstaller не установлен. Выполните:\n"
            f"  {sys.executable} -m pip install -r requirements-build.txt\n"
            "или повторите с флагом --install-build-deps."
        )

    icons = prepare_icons()
    if args.clean and RELEASE_DIR.exists():
        shutil.rmtree(RELEASE_DIR, ignore_errors=True)
    RELEASE_DIR.mkdir(parents=True, exist_ok=True)
    copy_common_docs()
    artifact = run_pyinstaller(args, icons)

    produced: list[Path] = []
    if IS_WINDOWS:
        # The PyInstaller name is AetherForgeStudio.exe; publish the requested
        # AetherForge-Windows.exe alongside it.
        published = RELEASE_DIR / "AetherForge-Windows.exe"
        shutil.copy2(artifact, published)
        produced.append(published)
        installer = build_windows_installer(artifact, icons, args)
        if installer:
            produced.append(installer)
    elif IS_MACOS:
        app_copy = copy_macos_app(artifact)
        produced.append(app_copy)
        dmg = build_dmg(artifact, args)
        if dmg:
            produced.append(dmg)
    elif IS_LINUX:
        if artifact.is_dir():
            appimage = build_appimage(artifact, icons, args)
            if appimage:
                produced.append(appimage)
            produced.append(build_linux_zip(artifact))
            produced.append(build_linux_readme())
        else:
            published = RELEASE_DIR / "AetherForge-Linux"
            shutil.copy2(artifact, published)
            produced.append(published)
    else:
        raise SystemExit(f"Сборка не поддерживается на {platform_utils.platform_label()}.")

    print("\n" + "=" * 64)
    print(" Release artifacts")
    print("=" * 64)
    for path in produced:
        size = path.stat().st_size if path.exists() else 0
        print(f"  {path}  ({size / (1024 * 1024):.1f} MB)")
    print(f"\nOutput directory: {RELEASE_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
