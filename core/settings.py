"""AetherForge Studio — persistent application settings.

The module deliberately uses an INI file (instead of the registry) so every
setting is transparent, portable and easy to inspect by the user.  Paths are
resolved through :mod:`core.platform_utils`, which follows the native
convention of every supported operating system.
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings

from . import platform_utils
from .branding import APP_DIR_NAME, APP_ORGANIZATION, APP_VERSION

LOGGER = logging.getLogger(__name__)

ORGANIZATION = APP_ORGANIZATION
APPLICATION = APP_DIR_NAME
VERSION = APP_VERSION


def local_app_data_dir() -> Path:
    """Persistent data folder (kept as a public name for compatibility)."""

    return platform_utils.app_data_dir()


def default_output_dir() -> Path:
    """Default results folder: ``Pictures/AetherForge`` on every OS."""

    return platform_utils.output_dir()


def _make_dir(path: Path) -> bool:
    """Create ``path`` if possible; never raise (redirected OneDrive folders may be broken)."""

    try:
        path.mkdir(parents=True, exist_ok=True)
        return path.is_dir()
    except OSError as exc:
        LOGGER.debug("Cannot create %s: %s", path, exc)
        return False


class AppSettings:
    """Typed facade around QSettings with native cross-platform defaults."""

    def __init__(self) -> None:
        self.base_dir = local_app_data_dir()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._settings = QSettings(
            str(self.base_dir / "settings.ini"), QSettings.Format.IniFormat
        )
        self._effective_output_dir: Path | None = None
        LOGGER.info("Settings directory: %s", self.base_dir)

    # ------------------------------------------------------------------
    # Generic helpers
    # ------------------------------------------------------------------
    def value(self, key: str, default=None):
        return self._settings.value(key, default)

    def set_value(self, key: str, value) -> None:
        self._settings.setValue(key, value)
        self._settings.sync()

    def _boolean(self, key: str, default: bool) -> bool:
        raw = self._settings.value(key, default)
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in {"1", "true", "yes", "on"}

    # ------------------------------------------------------------------
    # Folders and storage
    # ------------------------------------------------------------------
    def _configured_output_dir(self) -> Path:
        raw = self._settings.value("paths/output", "")
        if raw:
            try:
                return Path(str(raw)).expanduser()
            except (OSError, ValueError):
                pass
        return default_output_dir()

    @property
    def output_dir(self) -> Path:
        if self._effective_output_dir is not None:
            return self._effective_output_dir
        return self._configured_output_dir()

    @output_dir.setter
    def output_dir(self, path: str | Path) -> None:
        self._effective_output_dir = None
        self.set_value("paths/output", str(Path(path).expanduser()))

    @property
    def cache_dir(self) -> Path:
        raw = self._settings.value("paths/cache", "")
        path = (
            Path(str(raw)).expanduser()
            if raw
            else platform_utils.app_cache_dir()
        )
        return path

    @cache_dir.setter
    def cache_dir(self, path: str | Path) -> None:
        self.set_value("paths/cache", str(Path(path).expanduser()))

    @property
    def database_path(self) -> Path:
        raw = self._settings.value("paths/database", "")
        path = Path(str(raw)).expanduser() if raw else self.base_dir / "history.db"
        return path

    @property
    def log_dir(self) -> Path:
        return self.base_dir / "logs"

    def ensure_directories(self) -> None:
        """Create every working folder, degrading gracefully when one is unavailable.

        Pictures is often redirected to OneDrive; if that target is a broken
        reparse point (Files On-Demand placeholder), creating a sub-folder fails.
        The application must keep working, so a local fallback is used instead.
        """

        for folder in (self.cache_dir, self.log_dir, self.database_path.parent):
            _make_dir(folder)

        configured = self._configured_output_dir()
        if _make_dir(configured):
            self._effective_output_dir = configured
            return

        LOGGER.warning("Output folder is unavailable, using a local fallback: %s", configured)
        for candidate in (
            Path.home() / "Pictures" / platform_utils.RESULT_FOLDER_NAME,
            Path.home() / platform_utils.RESULT_FOLDER_NAME,
            self.base_dir / "output",
        ):
            if candidate != configured and _make_dir(candidate):
                LOGGER.info("Output folder fallback: %s", candidate)
                self._effective_output_dir = candidate
                return
        self._effective_output_dir = self.base_dir / "output"

    # ------------------------------------------------------------------
    # Appearance
    # ------------------------------------------------------------------
    @property
    def theme(self) -> str:
        theme = str(self._settings.value("appearance/theme", "auto")).lower()
        return theme if theme in {"auto", "light", "dark", "oled"} else "auto"

    @theme.setter
    def theme(self, value: str) -> None:
        value = value.lower()
        if value not in {"auto", "light", "dark", "oled"}:
            value = "auto"
        self.set_value("appearance/theme", value)

    @property
    def mica_enabled(self) -> bool:
        return self._boolean("appearance/mica", True)

    @mica_enabled.setter
    def mica_enabled(self, value: bool) -> None:
        self.set_value("appearance/mica", bool(value))

    @property
    def glass_strength(self) -> int:
        """0 = dense matte surface, 100 = light Mica-like translucency."""

        try:
            value = int(self._settings.value("appearance/glass", 100))
        except (TypeError, ValueError):
            value = 100
        return max(0, min(100, value))

    @glass_strength.setter
    def glass_strength(self, value: int) -> None:
        self.set_value("appearance/glass", max(0, min(100, int(value))))

    @property
    def accent_color(self) -> str:
        """Custom accent in ``#rrggbb`` form, empty means the built-in one."""

        raw = str(self._settings.value("appearance/accent", "") or "").strip()
        if len(raw) == 7 and raw.startswith("#"):
            return raw.lower()
        return ""

    @accent_color.setter
    def accent_color(self, value: str) -> None:
        value = str(value or "").strip()
        if value and not (len(value) == 7 and value.startswith("#")):
            value = ""
        self.set_value("appearance/accent", value.lower())

    @property
    def corner_radius(self) -> int:
        try:
            value = int(self._settings.value("appearance/radius", 8))
        except (TypeError, ValueError):
            value = 8
        return value if value in {4, 8, 16} else 8

    @corner_radius.setter
    def corner_radius(self, value: int) -> None:
        value = int(value)
        if value not in {4, 8, 16}:
            value = 8
        self.set_value("appearance/radius", value)

    @property
    def density(self) -> str:
        value = str(self._settings.value("appearance/density", "comfortable")).lower()
        return value if value in {"compact", "comfortable"} else "comfortable"

    @density.setter
    def density(self, value: str) -> None:
        value = str(value).lower()
        if value not in {"compact", "comfortable"}:
            value = "comfortable"
        self.set_value("appearance/density", value)

    @property
    def animations_enabled(self) -> bool:
        return self._boolean("appearance/animations", True)

    @animations_enabled.setter
    def animations_enabled(self, value: bool) -> None:
        self.set_value("appearance/animations", bool(value))

    @property
    def language(self) -> str:
        from .i18n import DEFAULT_LANGUAGE, TRANSLATIONS

        code = str(self._settings.value("appearance/language", DEFAULT_LANGUAGE) or "")
        return code if code in TRANSLATIONS else DEFAULT_LANGUAGE

    @language.setter
    def language(self, code: str) -> None:
        from .i18n import DEFAULT_LANGUAGE, TRANSLATIONS

        code = str(code or "").lower()
        if code not in TRANSLATIONS:
            code = DEFAULT_LANGUAGE
        self.set_value("appearance/language", code)

    # ------------------------------------------------------------------
    # Generation workspace
    # ------------------------------------------------------------------
    @property
    def autosave_results(self) -> bool:
        return self._boolean("studio/autosave", True)

    @autosave_results.setter
    def autosave_results(self, value: bool) -> None:
        self.set_value("studio/autosave", bool(value))

    @property
    def show_model_meta(self) -> bool:
        return self._boolean("studio/show_model_meta", True)

    @show_model_meta.setter
    def show_model_meta(self, value: bool) -> None:
        self.set_value("studio/show_model_meta", bool(value))

    # ------------------------------------------------------------------
    # Studio defaults
    # ------------------------------------------------------------------
    @property
    def default_image_count(self) -> int:
        try:
            return max(1, min(4, int(self._settings.value("studio/image_count", 1))))
        except (TypeError, ValueError):
            return 1

    @default_image_count.setter
    def default_image_count(self, value: int) -> None:
        self.set_value("studio/image_count", max(1, min(4, int(value))))

    @property
    def last_model_photo(self) -> str:
        return str(self._settings.value("studio/last_model_photo", ""))

    @last_model_photo.setter
    def last_model_photo(self, model_id: str) -> None:
        self.set_value("studio/last_model_photo", model_id or "")

    @property
    def last_model_video(self) -> str:
        return str(self._settings.value("studio/last_model_video", ""))

    @last_model_video.setter
    def last_model_video(self, model_id: str) -> None:
        self.set_value("studio/last_model_video", model_id or "")

    @property
    def save_prompt_history(self) -> bool:
        return self._boolean("studio/save_prompt_history", True)

    @save_prompt_history.setter
    def save_prompt_history(self, value: bool) -> None:
        self.set_value("studio/save_prompt_history", bool(value))

    # ------------------------------------------------------------------
    # Window state
    # ------------------------------------------------------------------
    @property
    def window_geometry(self) -> QByteArray | None:
        data = self._settings.value("window/geometry", None)
        if isinstance(data, QByteArray):
            return data
        return None

    @window_geometry.setter
    def window_geometry(self, data: QByteArray) -> None:
        self.set_value("window/geometry", data)

    @property
    def window_state(self) -> QByteArray | None:
        data = self._settings.value("window/state", None)
        if isinstance(data, QByteArray):
            return data
        return None

    @window_state.setter
    def window_state(self, data: QByteArray) -> None:
        self.set_value("window/state", data)

    def reset_ui_settings(self) -> None:
        for key in (
            "appearance/theme",
            "appearance/mica",
            "appearance/glass",
            "appearance/accent",
            "appearance/radius",
            "appearance/density",
            "appearance/animations",
            "studio/image_count",
            "studio/last_model_photo",
            "studio/last_model_video",
            "studio/autosave",
            "studio/show_model_meta",
        ):
            self._settings.remove(key)
        self._settings.sync()
