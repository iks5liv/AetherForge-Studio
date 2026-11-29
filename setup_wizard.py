#!/usr/bin/env python3
"""AetherForge Studio — one-click cross-platform installer.

The wizard uses only the Python standard library (``tkinter``) so it can run
*before* PySide6 or any other dependency is installed.  It creates a virtual
environment, upgrades pip, installs ``requirements.txt`` with live progress,
generates the PNG/ICO/ICNS icons, creates the native desktop launcher and
optionally starts the application.

It works on Windows 10/11, Linux (X11/Wayland) and macOS (Intel/Apple Silicon)::

    python setup_wizard.py            # graphical wizard
    python setup_wizard.py --cli      # headless install for CI/terminal
    python setup_wizard.py --cli --no-launch
"""

from __future__ import annotations

import argparse
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

APP_NAME = "AetherForge Studio"
ROOT = Path(__file__).resolve().parent
REQUIREMENTS = ROOT / "requirements.txt"
VENV_DIR = ROOT / "venv"
IS_WINDOWS = sys.platform.startswith("win")
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
MIN_PYTHON = (3, 10)


# ----------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------


def _creation_flags() -> int:
    if IS_WINDOWS:
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def _new_process_group() -> int:
    if IS_WINDOWS:
        return int(
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
    return 0


def venv_python(windowed: bool = False) -> Path:
    if IS_WINDOWS:
        name = "pythonw.exe" if windowed else "python.exe"
        return VENV_DIR / "Scripts" / name
    return VENV_DIR / "bin" / "python"


def _subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    return env


def open_project_folder() -> None:
    try:
        if IS_WINDOWS:
            os.startfile(str(ROOT))  # type: ignore[attr-defined]
        elif IS_MACOS:
            subprocess.Popen(["open", str(ROOT)])
        else:
            opener = shutil.which("xdg-open")
            if opener:
                subprocess.Popen([opener, str(ROOT)])
    except Exception:
        pass


def platform_text() -> str:
    if IS_WINDOWS:
        build = 0
        try:
            build = int(sys.getwindowsversion().build)
        except Exception:
            pass
        return "Windows 11" if build >= 22000 else "Windows 10/11"
    if IS_MACOS:
        return "macOS (Intel / Apple Silicon)"
    if IS_LINUX:
        session = os.environ.get("XDG_SESSION_TYPE", "").strip()
        if os.environ.get("WAYLAND_DISPLAY"):
            session = "Wayland"
        elif os.environ.get("DISPLAY"):
            session = session or "X11"
        return f"Linux ({session or 'X11/Wayland'})"
    return sys.platform


# ----------------------------------------------------------------------
# Installer engine (UI independent)
# ----------------------------------------------------------------------


class Installer:
    """Runs the installation steps and reports through a callback."""

    def __init__(
        self,
        root: Path = ROOT,
        emit=None,
        force: bool = False,
        launch: bool = True,
    ) -> None:
        self.root = Path(root)
        self.emit = emit or (lambda *_args: None)
        self.force = bool(force)
        self.launch = bool(launch)
        self.started = time.perf_counter()

    # -- reporting -----------------------------------------------------
    def _log(self, line: str) -> None:
        self.emit("log", line)

    def _status(self, text: str, progress: int | None = None) -> None:
        self.emit("status", text)
        if progress is not None:
            self.emit("progress", max(0, min(100, int(progress))))

    # -- process helpers ----------------------------------------------
    def _run(self, command: list[str], label: str) -> None:
        self._log(f"$ {' '.join(command)}")
        try:
            completed = subprocess.run(
                command,
                cwd=str(self.root),
                env=_subprocess_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=1800,
                creationflags=_creation_flags(),
            )
        except Exception as exc:
            raise RuntimeError(f"{label}: {exc}") from exc
        output = completed.stdout.decode("utf-8", "replace") if completed.stdout else ""
        for line in output.splitlines():
            self._log(line)
        if completed.returncode != 0:
            raise RuntimeError(
                f"{label} завершился с кодом {completed.returncode}. "
                "Подробности выше."
            )

    def _run_stream(
        self,
        command: list[str],
        label: str,
        progress_start: int,
        progress_end: int,
    ) -> None:
        self._log(f"$ {' '.join(command)}")
        parser = _PipProgressParser(progress_start, progress_end)
        try:
            process = subprocess.Popen(
                command,
                cwd=str(self.root),
                env=_subprocess_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=_creation_flags(),
            )
        except Exception as exc:
            raise RuntimeError(f"{label}: {exc}") from exc
        if process.stdout is not None:
            for raw_line in process.stdout:
                line = raw_line.rstrip("\r\n")
                if not line:
                    continue
                self._log(line)
                value = parser.feed(line)
                if value is not None:
                    self._status(label, value)
        code = process.wait()
        if code != 0:
            raise RuntimeError(
                f"{label} завершился с кодом {code}. Проверьте сеть и "
                "системные зависимости (см. лог выше)."
            )
        self._status(label, progress_end)

    # -- steps ---------------------------------------------------------
    def _check_python(self) -> None:
        self._status("Проверка Python…", 2)
        if sys.version_info < MIN_PYTHON:
            raise RuntimeError(
                f"Требуется Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+. "
                f"Найден {sys.version.split()[0]}."
            )
        if not REQUIREMENTS.exists():
            raise RuntimeError(f"Файл зависимостей не найден: {REQUIREMENTS}")
        self._log(f"Python: {sys.version.split()[0]} ({sys.executable})")
        self._log(f"Платформа: {platform_text()}")
        self._log(f"Проект: {self.root}")
        self._log(f"Виртуальное окружение: {VENV_DIR}")

    def _create_venv(self) -> None:
        self._status("Создание виртуального окружения…", 6)
        target = venv_python()
        if target.exists() and not self.force:
            self._log(f"Виртуальное окружение уже существует: {VENV_DIR}")
            return
        command = [sys.executable, "-m", "venv"]
        if self.force and VENV_DIR.exists():
            command.append("--clear")
        command.append(str(VENV_DIR))
        self._run(command, "Создание venv")
        if not venv_python().exists():
            raise RuntimeError(
                "Не удалось создать venv. На Linux установите пакет "
                "python3-venv, на macOS — Python 3.11+ с python.org."
            )

    def _install_pip(self) -> None:
        self._status("Обновление pip…", 12)
        python = str(venv_python())
        self._run_stream(
            [
                python,
                "-m",
                "pip",
                "install",
                "--upgrade",
                "pip",
                "setuptools",
                "wheel",
            ],
            "Обновление pip",
            10,
            18,
        )

    def _install_requirements(self) -> None:
        self._status("Установка зависимостей…", 20)
        python = str(venv_python())
        self._run_stream(
            [
                python,
                "-m",
                "pip",
                "install",
                "--prefer-binary",
                "--no-input",
                "-r",
                str(REQUIREMENTS),
            ],
            "Установка зависимостей",
            18,
            72,
        )

    def _compile_check(self) -> None:
        self._status("Проверка исходников…", 78)
        self._run(
            [str(venv_python()), "-m", "compileall", "-q", "core", "ui", "main.py"],
            "Проверка компиляции",
        )

    def _generate_icons(self) -> None:
        self._status("Генерация иконок PNG / ICO / ICNS…", 86)
        self._run(
            [str(venv_python()), "-m", "core.branding", "--force"],
            "Генерация иконок",
        )

    def _create_shortcut(self) -> None:
        self._status("Создание ярлыка на Рабочем столе…", 93)
        self._run(
            [str(venv_python()), "-m", "core.desktop_shortcut", "--force"],
            "Создание ярлыка",
        )

    def _launch_app(self) -> None:
        self._status("Запуск AetherForge Studio…", 99)
        app_bundle = Path.home() / "Desktop" / f"{APP_NAME}.app"
        if IS_MACOS and app_bundle.exists():
            self._log(f"Открываю {app_bundle}")
            try:
                subprocess.Popen(["open", str(app_bundle)])
                return
            except Exception as exc:
                self._log(f"Не удалось открыть .app, запускаю main.py: {exc}")
        executable = venv_python(windowed=True)
        if not executable.exists():
            executable = venv_python()
        self._log(f"Запуск: {executable} main.py")
        try:
            if IS_WINDOWS:
                subprocess.Popen(
                    [str(executable), str(self.root / "main.py")],
                    cwd=str(self.root),
                    env=_subprocess_env(),
                    creationflags=_new_process_group(),
                    close_fds=True,
                )
            else:
                subprocess.Popen(
                    [str(executable), str(self.root / "main.py")],
                    cwd=str(self.root),
                    env=_subprocess_env(),
                    start_new_session=True,
                    close_fds=True,
                )
        except Exception as exc:
            self._log(f"Не удалось запустить приложение: {exc}")
            self.emit("launch_failed", str(exc))

    # -- public --------------------------------------------------------
    def install(self) -> bool:
        try:
            self._check_python()
            self._create_venv()
            self._install_pip()
            self._install_requirements()
            self._compile_check()
            self._generate_icons()
            self._create_shortcut()
            if self.launch:
                self._launch_app()
            elapsed = time.perf_counter() - self.started
            self._status(f"Готово за {elapsed:.0f} с", 100)
            self._log("")
            self._log(f"✅ {APP_NAME} установлен.")
            self._log(f"   Ярлык: {self._shortcut_hint()}")
            self._log("   Запуск: venv" + ("\\Scripts\\python" if IS_WINDOWS else "/bin/python") + " main.py")
            self.emit("done", True)
            return True
        except Exception as exc:
            self._log("")
            self._log(f"❌ Ошибка: {exc}")
            self.emit("error", str(exc))
            self.emit("done", False)
            return False

    @staticmethod
    def _shortcut_hint() -> str:
        if IS_WINDOWS:
            return "AetherForge Studio.lnk на Рабочем столе"
        if IS_MACOS:
            return "AetherForge Studio.app на Рабочем столе"
        return "AetherForgeStudio.desktop на Рабочем столе и в меню приложений"


class _PipProgressParser:
    """Turn pip's collection/installation phases into smooth progress."""

    def __init__(self, start: int, end: int) -> None:
        self.start = start
        self.end = end
        self.value = start

    def feed(self, line: str) -> int | None:
        lower = line.lower()
        if lower.startswith("collecting ") or lower.startswith("obtaining "):
            self.value = min(self.end - 2, self.value + 1)
            return self.value
        if lower.startswith("installing collected packages"):
            self.value = max(self.value, self.start + int((self.end - self.start) * 0.85))
            return self.value
        if lower.startswith("successfully installed"):
            self.value = self.end
            return self.value
        return None


# ----------------------------------------------------------------------
# Tkinter wizard
# ----------------------------------------------------------------------


class SetupWizard:
    BG = "#0f1424"
    PANEL = "#171e33"
    TEXT = "#eef2ff"
    MUTED = "#9aa7c7"
    ACCENT = "#6c5ce7"

    def __init__(self, args: argparse.Namespace) -> None:
        import tkinter as tk
        from tkinter import messagebox, scrolledtext, ttk

        self.tk = tk
        self.ttk = ttk
        self.messagebox = messagebox
        self.args = args
        self.queue: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.installing = False
        self.finished = False

        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} · Установка")
        self.root.configure(bg=self.BG)
        self.root.geometry("780x600")
        self.root.minsize(680, 520)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._configure_style()
        self._build()

    # -- styling -------------------------------------------------------
    def _configure_style(self) -> None:
        style = self.ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Install.Horizontal.TProgressbar",
            troughcolor="#0a0f1d",
            background=self.ACCENT,
            bordercolor="#0a0f1d",
            lightcolor=self.ACCENT,
            darkcolor=self.ACCENT,
            thickness=14,
        )
        style.configure(
            "Install.TButton",
            background="#242e4a",
            foreground=self.TEXT,
            borderwidth=0,
            padding=(16, 9),
            font=("Segoe UI", 10),
        )
        style.map(
            "Install.TButton",
            background=[("active", "#2e3a5c"), ("disabled", "#1b2238")],
            foreground=[("disabled", "#6f7a96")],
        )
        style.configure(
            "Accent.TButton",
            background=self.ACCENT,
            foreground="#ffffff",
            borderwidth=0,
            padding=(20, 10),
            font=("Segoe UI", 10, "bold"),
        )
        style.map(
            "Accent.TButton",
            background=[("active", "#7c6cff"), ("disabled", "#3b3a66")],
            foreground=[("disabled", "#a8a4d8")],
        )

    # -- layout --------------------------------------------------------
    def _build(self) -> None:
        tk, ttk = self.tk, self.ttk
        header = tk.Frame(self.root, bg=self.BG)
        header.pack(fill="x", padx=28, pady=(24, 10))
        tk.Label(
            header,
            text=APP_NAME,
            bg=self.BG,
            fg=self.TEXT,
            font=("Segoe UI", 24, "bold"),
        ).pack(anchor="w")
        tk.Label(
            header,
            text="AI Фото и Видео Студия · установка в один клик для Windows, Linux и macOS",
            bg=self.BG,
            fg=self.MUTED,
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(4, 0))

        info = tk.Frame(self.root, bg=self.PANEL, bd=0)
        info.pack(fill="x", padx=28, pady=10)
        details = (
            f"Операционная система: {platform_text()}\n"
            f"Python: {sys.version.split()[0]}  ·  {sys.executable}\n"
            f"Папка проекта: {ROOT}\n"
            f"Виртуальное окружение: {VENV_DIR}"
        )
        tk.Label(
            info,
            text=details,
            bg=self.PANEL,
            fg=self.TEXT,
            justify="left",
            anchor="w",
            font=("Consolas", 9),
            padx=16,
            pady=12,
        ).pack(fill="x")

        self.status_var = tk.StringVar(value="Нажмите «Установить», чтобы начать.")
        tk.Label(
            self.root,
            textvariable=self.status_var,
            bg=self.BG,
            fg=self.TEXT,
            anchor="w",
            font=("Segoe UI", 10),
        ).pack(fill="x", padx=30, pady=(6, 4))

        self.progress = ttk.Progressbar(
            self.root,
            style="Install.Horizontal.TProgressbar",
            mode="determinate",
            maximum=100,
            value=0,
        )
        self.progress.pack(fill="x", padx=30, pady=(0, 12))

        log_frame = tk.Frame(self.root, bg=self.PANEL)
        log_frame.pack(fill="both", expand=True, padx=28, pady=(0, 12))
        self.log = tk.Text(
            log_frame,
            bg="#0a0f1d",
            fg="#c9d4f0",
            insertbackground=self.TEXT,
            relief="flat",
            wrap="word",
            font=("Consolas", 9),
            padx=12,
            pady=10,
            height=12,
        )
        self.log.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        scroll.pack(side="right", fill="y")
        self.log.configure(yscrollcommand=scroll.set, state="disabled")

        buttons = tk.Frame(self.root, bg=self.BG)
        buttons.pack(fill="x", padx=28, pady=(0, 22))
        self.install_button = ttk.Button(
            buttons,
            text="Установить",
            style="Accent.TButton",
            command=self.start_install,
        )
        self.install_button.pack(side="left")
        self.launch_button = ttk.Button(
            buttons,
            text="Запустить приложение",
            style="Install.TButton",
            command=self.launch_app,
            state="disabled",
        )
        self.launch_button.pack(side="left", padx=(10, 0))
        ttk.Button(
            buttons,
            text="Открыть папку проекта",
            style="Install.TButton",
            command=open_project_folder,
        ).pack(side="left", padx=(10, 0))
        ttk.Button(
            buttons,
            text="Выход",
            style="Install.TButton",
            command=self._on_close,
        ).pack(side="right")

    # -- logging -------------------------------------------------------
    def append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    # -- install flow --------------------------------------------------
    def start_install(self) -> None:
        if self.installing:
            return
        self.installing = True
        self.finished = False
        self.install_button.configure(state="disabled", text="Установка…")
        self.launch_button.configure(state="disabled")
        self.progress.configure(value=0)
        self.status_var.set("Подготовка…")
        self.append_log("=" * 64)
        self.append_log(f"{APP_NAME} · установка · {time.strftime('%Y-%m-%d %H:%M:%S')}")
        self.append_log("=" * 64)

        installer = Installer(
            ROOT,
            emit=lambda kind, value: self.queue.put((kind, value)),
            force=self.args.force,
            launch=False,
        )

        def work() -> None:
            installer.install()

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()
        self.root.after(80, self._poll)

    def _poll(self) -> None:
        while True:
            try:
                kind, value = self.queue.get_nowait()
            except queue.Empty:
                break
            if kind == "log":
                self.append_log(str(value))
            elif kind == "status":
                self.status_var.set(str(value))
            elif kind == "progress":
                self.progress.configure(value=int(value))
            elif kind == "error":
                self.messagebox.showerror(
                    APP_NAME,
                    f"Установка не завершена:\n\n{value}\n\n"
                    "Полный лог — в окне установщика.",
                )
            elif kind == "done":
                self.installing = False
                self.finished = bool(value)
                self.install_button.configure(
                    state="normal",
                    text="Переустановить" if self.finished else "Повторить",
                )
                if self.finished:
                    self.launch_button.configure(state="normal")
                    self.progress.configure(value=100)
                    if not self.args.no_launch:
                        self.launch_app()
        if self.installing:
            self.root.after(80, self._poll)

    def launch_app(self) -> None:
        app_bundle = Path.home() / "Desktop" / f"{APP_NAME}.app"
        if IS_MACOS and app_bundle.exists():
            try:
                subprocess.Popen(["open", str(app_bundle)])
                self.status_var.set("Приложение запущено.")
                return
            except Exception:
                pass
        executable = venv_python(windowed=True)
        if not executable.exists():
            executable = venv_python()
        if not executable.exists():
            self.messagebox.showwarning(APP_NAME, "Сначала завершите установку.")
            return
        try:
            if IS_WINDOWS:
                subprocess.Popen(
                    [str(executable), str(ROOT / "main.py")],
                    cwd=str(ROOT),
                    env=_subprocess_env(),
                    creationflags=_new_process_group(),
                    close_fds=True,
                )
            else:
                subprocess.Popen(
                    [str(executable), str(ROOT / "main.py")],
                    cwd=str(ROOT),
                    env=_subprocess_env(),
                    start_new_session=True,
                    close_fds=True,
                )
            self.status_var.set("Приложение запущено.")
        except Exception as exc:
            self.messagebox.showerror(APP_NAME, f"Не удалось запустить приложение:\n{exc}")

    def _on_close(self) -> None:
        if self.installing:
            if not self.messagebox.askyesno(
                APP_NAME,
                "Установка ещё выполняется. Закрыть окно? "
                "Процесс может остаться в фоне.",
            ):
                return
        self.root.destroy()

    def run(self) -> int:
        self.root.mainloop()
        return 0


# ----------------------------------------------------------------------
# CLI mode
# ----------------------------------------------------------------------


def run_cli(args: argparse.Namespace) -> int:
    def emit(kind: str, value) -> None:
        if kind == "log":
            print(value, flush=True)
        elif kind == "status":
            print(f"\n== {value} ==", flush=True)
        elif kind == "error":
            print(f"ERROR: {value}", file=sys.stderr, flush=True)

    installer = Installer(
        ROOT,
        emit=emit,
        force=args.force,
        launch=not args.no_launch,
    )
    return 0 if installer.install() else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=f"{APP_NAME} — установщик в один клик (Windows / Linux / macOS)"
    )
    parser.add_argument(
        "--cli",
        action="store_true",
        help="установить без графического интерфейса",
    )
    parser.add_argument(
        "--no-launch",
        action="store_true",
        help="не запускать приложение после установки",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="пересоздать виртуальное окружение и заново установить зависимости",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    args = build_parser().parse_args(argv)
    if args.cli:
        return run_cli(args)
    try:
        wizard = SetupWizard(args)
    except Exception as exc:
        print(f"Не удалось открыть графический установщик: {exc}", file=sys.stderr)
        print("Запускаю установку в режиме командной строки…", file=sys.stderr)
        return run_cli(args)
    return wizard.run()


if __name__ == "__main__":
    raise SystemExit(main())
