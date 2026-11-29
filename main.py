"""AetherForge Studio — entry point.

Run with:  python main.py   (or the native desktop shortcut, which uses
pythonw.exe on Windows so no console window appears)
"""

from __future__ import annotations

import logging
import sys
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Import the OS layer first and configure Qt before PySide6 is imported.  This
# is what lets Linux select X11/Wayland correctly and macOS enable its layer.
from core import platform_utils  # noqa: E402

platform_utils.configure_qt_environment()

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402
from qfluentwidgets import Theme, setTheme, setThemeColor  # noqa: E402

from core.branding import (  # noqa: E402
    APP_ID,
    APP_NAME,
    APP_ORGANIZATION,
    APP_VERSION,
    ensure_icon_assets,
    qicon,
)
from core.database import Database
from core.desktop_shortcut import create_shortcut_async, wait_for_pending_shortcuts
from core.i18n import i18n, tr
from core.settings import AppSettings
from ui.app_state import AppState
from ui.main_window import MainWindow
from ui.widgets import apply_app_style, set_design_tokens


def _configure_logging(log_dir: Path) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "app.log"
    handler = RotatingFileHandler(
        log_path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    root.addHandler(handler)
    return log_path


def _install_exception_hook(logger: logging.Logger) -> None:
    def hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        logger.error("Unhandled exception:\n%s", text)
        # Never build widgets from a worker thread or after the event loop has
        # stopped: Qt would abort the process instead of showing the dialog.
        if threading.current_thread() is not threading.main_thread():
            return
        application = QApplication.instance()
        if application is None:
            return
        try:
            box = QMessageBox()
            box.setIcon(QMessageBox.Icon.Critical)
            box.setWindowTitle(f"{APP_NAME} " + tr("— ошибка"))
            box.setText(tr("Произошла непредвиденная ошибка."))
            box.setDetailedText(text)
            box.exec()
        except Exception:
            pass

    sys.excepthook = hook


def _prepare_branding(logger: logging.Logger):
    """Generate the brand icons (first run) and return them for the window."""

    try:
        assets = ensure_icon_assets(ROOT)
        logger.info(
            "Brand assets %s: png=%s ico=%s icns=%s",
            "created" if assets.created else "ready",
            assets.png,
            assets.ico,
            assets.icns,
        )
    except Exception:
        logger.exception("Brand icon generation failed")
    try:
        return qicon(ROOT)
    except Exception:
        logger.exception("Brand icon loading failed")
        return None


def _arm_desktop_shortcut(logger: logging.Logger) -> None:
    """Create the desktop shortcut in the background without blocking startup."""

    def report(result) -> None:
        if result.ok:
            status = "created" if result.created else "ready"
            logger.info("Desktop shortcut %s: %s", status, result.path)
        else:
            logger.warning("Desktop shortcut not created: %s", result.error)

    try:
        create_shortcut_async(report, ROOT, force=False)
    except Exception:
        logger.exception("Desktop shortcut dispatch failed")


def main() -> int:
    platform_utils.set_app_user_model_id(APP_ID)
    settings = AppSettings()
    log_path = _configure_logging(settings.log_dir)
    logger = logging.getLogger("aetherforge")
    logger.info("Starting %s %s; log=%s", APP_NAME, APP_VERSION, log_path)
    logger.info("Platform: %s", platform_utils.summary_line())
    logger.info("Data folder: %s", platform_utils.app_data_dir())
    _install_exception_hook(logger)
    # Folders are prepared after logging so a redirected/unavailable Pictures
    # folder is reported in app.log instead of vanishing into stderr.
    try:
        settings.ensure_directories()
        logger.info("Output folder: %s", settings.output_dir)
    except Exception:  # pragma: no cover - defensive, folders are best effort
        logger.exception("Could not prepare working folders")

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ORGANIZATION)
    app.setApplicationVersion(APP_VERSION)
    if platform_utils.is_linux():
        # Gives the taskbar/dock a stable identity for the .desktop launcher.
        try:
            QApplication.setDesktopFileName(platform_utils.APP_FOLDER_NAME)
        except Exception:
            pass
    if platform_utils.is_macos():
        # Standard macOS behaviour: closing the last window quits the app.
        app.setQuitOnLastWindowClosed(True)
    logger.info(
        "System theme: %s · Fluent effect: %s · media backend: %s",
        platform_utils.system_theme(),
        platform_utils.appearance_effect_name(),
        platform_utils.media_backend_name(),
    )

    brand_icon = _prepare_branding(logger)
    if brand_icon is not None:
        app.setWindowIcon(brand_icon)

    theme = settings.theme
    i18n.attach(settings)
    setTheme(
        {"light": Theme.LIGHT, "dark": Theme.DARK, "oled": Theme.DARK}.get(
            theme, Theme.AUTO
        ),
        save=False,
        lazy=False,
    )
    setThemeColor(
        QColor(settings.accent_color or "#6C5CE7"), save=False, lazy=False
    )
    set_design_tokens(
        radius=settings.corner_radius,
        density=settings.density,
        glass=settings.glass_strength,
        accent=settings.accent_color,
        oled=theme == "oled",
        animations=settings.animations_enabled,
        model_meta=settings.show_model_meta,
    )
    app.setProperty("animationsEnabled", settings.animations_enabled)
    apply_app_style(app)

    database = Database(settings.database_path)
    try:
        database.initialize()
    except Exception as exc:
        logger.exception("Database initialization failed")
        QMessageBox.critical(
            None,
            APP_NAME,
            tr("Не удалось открыть базу истории:") + f"\n{exc}",
        )
        return 1

    state = AppState(settings, database, ROOT)
    window = MainWindow(state)
    window.show()
    state.start()
    _arm_desktop_shortcut(logger)

    exit_code = app.exec()
    wait_for_pending_shortcuts()
    logger.info("Application exited with code %s", exit_code)
    return int(exit_code)


if __name__ == "__main__":
    sys.exit(main())
