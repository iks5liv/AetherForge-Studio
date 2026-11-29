"""AetherForge Mobile - сборка универсального Android APK.

Драйвер делает то же, что `flet build apk`, но обходит два ограничения
Windows, из-за которых штатная команда падает:

1. Gradle отказывается собирать проект, если путь содержит не-ASCII символы
   (например, `C:\\приложения для генерации`). Поэтому проект автоматически
   копируется в ASCII-каталог `%PUBLIC%\\AetherForgeBuild\\android_app`,
   сборка идёт там, а готовый APK возвращается в `dist\\` рядом с исходниками.
2. Flutter требует symlink-права (режим разработчика Windows), потому что в
   сгенерированном проекте есть неиспользуемый каталог `windows/`. Если
   `flet build` упал на `Building with plugins requires symlink support`,
   драйвер удаляет `windows/` и вызывает `flutter build apk` напрямую с теми
   же аргументами и переменными окружения, что передаёт Flet.

Запуск (обычно вызывается из build_android_apk.bat):

    py -3 build_android.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARTIFACT = "AetherForge-Android-Universal"
PYTHON_VERSION = "3.12"
SOURCES = ["main.py", "engine.py", "pyproject.toml", "README.md", "assets"]

TARGET_PLATFORMS = {
    "armeabi-v7a": "android-arm",
    "arm64-v8a": "android-arm64",
    "x86_64": "android-x64",
}


def say(message: str) -> None:
    print(message, flush=True)


def fail(message: str, code: int = 1) -> int:
    say("")
    say("[ОШИБКА] " + message)
    return code


def run(args: list, cwd: Path | None = None, env: dict | None = None) -> int:
    say("> " + " ".join(str(a) for a in args))
    return subprocess.call(
        [str(a) for a in args],
        cwd=str(cwd) if cwd else None,
        env=env,
    )


def is_ascii(path: Path) -> bool:
    return all(ord(ch) < 128 for ch in str(path))


def stage_sources() -> Path:
    """Копирует исходники в путь без не-ASCII символов."""
    base = Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "AetherForgeBuild"
    target = base / "android_app"
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    for name in SOURCES:
        src = ROOT / name
        dst = target / name
        if src.is_dir():
            shutil.copytree(src, dst)
        elif src.exists():
            shutil.copy2(src, dst)
    return target


def project_config() -> dict:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    flet = data.get("tool", {}).get("flet", {})
    return {
        "target_arch": flet.get("android", {}).get("target_arch")
        or ["arm64-v8a", "armeabi-v7a"],
        "build_version": str(flet.get("build_version") or data["project"]["version"]),
        "build_number": str(flet.get("build_number") or 1),
    }


def flet_build(project: Path) -> int:
    return run(
        [
            sys.executable,
            "-c",
            "import sys; from flet.cli import main; sys.exit(main())",
            "build",
            "apk",
            ".",
            "--yes",
            "--python-version",
            PYTHON_VERSION,
        ],
        cwd=project,
    )


def flutter_exe() -> Path | None:
    try:
        import flet.version as flet_version

        version = flet_version.flutter_version
    except Exception:  # noqa: BLE001 - older/newer flet layout
        version = ""
    if version:
        suffix = "flutter.bat" if os.name == "nt" else "flutter"
        candidate = Path.home() / "flutter" / str(version) / "bin" / suffix
        if candidate.exists():
            return candidate
    found = shutil.which("flutter")
    return Path(found) if found else None


def jdk_home(flutter: Path) -> str | None:
    try:
        result = subprocess.run(
            [str(flutter), "config", "--list"],
            capture_output=True,
            text=True,
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = (result.stdout or "") + (result.stderr or "")
    for line in text.splitlines():
        if "jdk-dir:" in line:
            value = line.split("jdk-dir:", 1)[1].strip()
            if value and Path(value).exists():
                return value
    return None


def android_home() -> str | None:
    for candidate in (
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        str(Path.home() / "Android" / "sdk"),
        str(Path.home() / "AppData" / "Local" / "Android" / "Sdk"),
    ):
        if candidate and Path(candidate).is_dir():
            return candidate
    return None


def flutter_build(project: Path) -> int:
    """Прямой вызов `flutter build apk` в сгенерированном Flet проекте."""
    generated = project / "build" / "flutter"
    if not (generated / "android").is_dir():
        return fail("Не найден сгенерированный Flutter-проект. Запустите сборку заново.")

    windows_dir = generated / "windows"
    if windows_dir.exists():
        say("== убираю неиспользуемый каталог windows/ (symlink-права не нужны)")
        shutil.rmtree(windows_dir, ignore_errors=True)

    flutter = flutter_exe()
    if flutter is None:
        return fail("Flutter не найден. Запустите `flet build apk . --yes` один раз.")

    config = project_config()
    platforms = [TARGET_PLATFORMS[a] for a in config["target_arch"] if a in TARGET_PLATFORMS]
    if not platforms:
        return fail("В pyproject.toml не заданы поддерживаемые ABI.")

    env = os.environ.copy()
    env["PATH"] = str(flutter.parent) + os.pathsep + env.get("PATH", "")
    home = jdk_home(flutter)
    if home:
        env["JAVA_HOME"] = home
    sdk = android_home()
    if sdk:
        env["ANDROID_HOME"] = sdk
    env["SERIOUS_PYTHON_VERSION"] = PYTHON_VERSION
    env["SERIOUS_PYTHON_SITE_PACKAGES"] = str(project / "build" / "site-packages")
    env["SERIOUS_PYTHON_APP"] = str(project / "build" / "python-app")
    env["SERIOUS_PYTHON_BUNDLE_ID"] = "com.aetherforge.mobile"

    return run(
        [
            flutter,
            "build",
            "apk",
            "--target-platform",
            ",".join(platforms),
            "--build-number",
            config["build_number"],
            "--build-name",
            config["build_version"],
            "--no-version-check",
            "--suppress-analytics",
        ],
        cwd=generated,
        env=env,
    )


def find_apk(project: Path) -> Path | None:
    candidates = [
        project / "build" / "apk" / f"{ARTIFACT}.apk",
        project / "build" / "flutter" / "build" / "app" / "outputs" / "flutter-apk" / "app-release.apk",
    ]
    candidates.extend((project / "build" / "flutter" / "build" / "app" / "outputs" / "flutter-apk").glob("*.apk"))
    for apk in candidates:
        if apk.is_file() and apk.stat().st_size > 0:
            return apk
    return None


def main() -> int:
    say("=" * 60)
    say(" AetherForge Mobile - универсальный APK (arm64-v8a + armeabi-v7a)")
    say("=" * 60)

    if not shutil.which("git"):
        return fail(
            "Git не найден в PATH. Установите Git for Windows "
            "(https://git-scm.com/download/win) и перезапустите консоль."
        )

    project = ROOT
    if not is_ascii(ROOT):
        say("== путь содержит не-ASCII символы, копирую проект в ASCII-каталог")
        project = stage_sources()
        say(f"== рабочая папка: {project}")

    code = flet_build(project)
    if code != 0:
        say("")
        say("== штатная сборка Flet не завершилась, пробую прямой flutter build")
        code = flutter_build(project)

    apk = find_apk(project)
    if apk is None:
        return fail(
            "APK не найден. Смотрите сообщения Gradle выше. "
            "Частые причины: нет Git, не включён режим разработчика Windows, "
            "не хватает места на диске."
        )

    dist = ROOT / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    target = dist / f"{ARTIFACT}.apk"
    shutil.copy2(apk, target)

    say("")
    say("=" * 60)
    say(" ГОТОВО")
    say("=" * 60)
    say(f" APK:  {target}")
    say(f" Размер: {target.stat().st_size / (1024 * 1024):.1f} МБ")
    if project != ROOT:
        say(f" (собрано в {project})")
    say("")
    say(f' Установка: adb install -r "{target}"')
    return 0


if __name__ == "__main__":
    sys.exit(main())
