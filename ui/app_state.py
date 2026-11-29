"""Shared application state and background-job orchestration.

The state object is the single source of truth for credentials, discovered
models, theme settings and running jobs.  Pages subscribe to its signals
instead of talking to providers directly.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication
from qfluentwidgets import Theme, setTheme, setThemeColor

from core.database import Database
from core.i18n import i18n, tr
from core.model_discovery import (
    DiscoveryResult,
    ModelInfo,
    best_text_model,
)
from core.opencode_harvester import (
    Credential,
    HarvestResult,
    make_manual_credential,
)
from core.settings import AppSettings, VERSION
from core.workers import (
    DiscoveryWorker,
    HarvestWorker,
    JobManager,
    PingWorker,
)
from ui.widgets import apply_app_style, refresh_design, set_design_tokens


CACHE_TTL_SECONDS = 60 * 30
# Provider tariffs change without notice, so the catalog is re-read in the
# background while the app is open.  Cached prices stay on screen meanwhile.
PRICE_REFRESH_SECONDS = 60 * 15


def model_signature(
    models: list[ModelInfo],
) -> tuple[tuple[str, str, str, str, str, str], ...]:
    """Comparable snapshot of everything a model row shows."""
    return tuple(
        (
            model.id,
            model.name,
            model.quality_label,
            model.price_label,
            model.price_currency,
            model.price_unit,
        )
        for model in models
    )



class AppState(QObject):
    credentialsChanged = Signal()
    modelsChanged = Signal()
    activeCredentialChanged = Signal(object)
    jobsChanged = Signal()
    mediaChanged = Signal()
    themeChanged = Signal()
    appearanceChanged = Signal()
    languageChanged = Signal(str)
    statusMessage = Signal(str)
    harvestFinished = Signal(object)
    discoveryFinished = Signal(str, object)

    def __init__(
        self,
        settings: AppSettings,
        database: Database,
        project_root: str | Path,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings
        self.database = database
        self.project_root = Path(project_root)
        self.jobs = JobManager(self)
        self.jobs.jobsChanged.connect(self.jobsChanged)
        self.harvest_result: HarvestResult | None = None
        self.credentials: list[Credential] = []
        self.manual_credentials: list[Credential] = []
        self._active_id = ""
        self._model_cache: dict[str, list[ModelInfo]] = {}
        self._model_meta: dict[str, dict[str, Any]] = {}
        self._discovery_workers: dict[str, DiscoveryWorker] = {}
        self._last_discovery: dict[str, float] = {}
        self._silent_refresh: set[str] = set()
        self._refresh_timer: QTimer | None = None
        self._harvesting = False
        i18n.attach(settings)
        i18n.languageChanged.connect(self.languageChanged)
        self._sync_design_tokens()

    # ------------------------------------------------------------------
    # Credentials
    # ------------------------------------------------------------------
    @property
    def active_credential(self) -> Credential | None:
        if not self._active_id:
            return None
        for credential in self.credentials:
            if credential.id == self._active_id:
                return credential
        return None

    @property
    def active_id(self) -> str:
        return self._active_id

    def start(self) -> None:
        self.refresh_credentials()
        self._start_price_refresh()

    def refresh_credentials(self) -> None:
        if self._harvesting:
            return
        self._harvesting = True
        worker = HarvestWorker(self.project_root)
        worker.succeeded.connect(self._on_harvest_succeeded)
        worker.failed.connect(self._on_harvest_failed)
        worker.finished.connect(self._on_harvest_finished)
        self.jobs.submit(worker)
        self.statusMessage.emit(
            tr("Сканирование ключей OpenCode и системного окружения…")
        )

    def _on_harvest_succeeded(self, result: HarvestResult) -> None:
        self.harvest_result = result
        stale_active = self._active_id
        merged: list[Credential] = []
        seen: set[str] = set()
        for credential in list(result.credentials) + list(self.manual_credentials):
            if credential.id in seen:
                continue
            seen.add(credential.id)
            merged.append(credential)
        merged.sort(key=lambda item: (item.priority, item.provider, item.label))
        self.credentials = merged
        self.credentialsChanged.emit()

        stored = str(self.settings.value("credentials/active", "") or "")
        candidates = {credential.id for credential in merged}
        chosen = ""
        for option in (stale_active, stored):
            if option and option in candidates:
                chosen = option
                break
        if not chosen:
            preferred = [
                credential
                for credential in merged
                if credential.has_endpoint and credential.key
            ]
            chosen = preferred[0].id if preferred else (merged[0].id if merged else "")
        if chosen:
            self.set_active_credential(chosen)
        else:
            self._active_id = ""
            self.activeCredentialChanged.emit(None)
            self.modelsChanged.emit()
            self.statusMessage.emit(
                tr("Ключи не найдены. Добавьте ключ вручную на странице «Ключи».")
            )
        self.harvestFinished.emit(result)

    def _on_harvest_failed(self, message: str) -> None:
        self.statusMessage.emit(
            tr("Сканирование ключей не удалось: {}").format(message)
        )

    def _on_harvest_finished(self) -> None:
        self._harvesting = False

    def add_manual_credential(
        self,
        key: str,
        base_url: str,
        provider: str,
        label: str = "",
    ) -> Credential:
        credential = make_manual_credential(key, base_url, provider, label)
        self.manual_credentials = [
            item for item in self.manual_credentials if item.id != credential.id
        ]
        self.manual_credentials.append(credential)
        self.credentials = [
            item for item in self.credentials if item.id != credential.id
        ] + [credential]
        self.credentialsChanged.emit()
        self.set_active_credential(credential.id)
        return credential

    def set_active_credential(self, credential_id: str) -> None:
        credential = next(
            (item for item in self.credentials if item.id == credential_id), None
        )
        if credential is None:
            return
        changed = self._active_id != credential.id
        self._active_id = credential.id
        self.settings.set_value("credentials/active", credential.id)
        if changed:
            self.activeCredentialChanged.emit(credential)
        cached = self._load_cached_models(credential.id)
        if cached:
            self.modelsChanged.emit()
        stale = (
            time.time() - self._last_discovery.get(credential.id, 0.0)
            >= PRICE_REFRESH_SECONDS
        )
        self.start_discovery(credential.id, force=not cached or stale)

    # ------------------------------------------------------------------
    # Model discovery
    # ------------------------------------------------------------------
    def _start_price_refresh(self) -> None:
        """Re-read provider tariffs on a timer so price labels never go stale."""
        if self._refresh_timer is not None:
            return
        timer = QTimer(self)
        timer.setInterval(PRICE_REFRESH_SECONDS * 1000)
        timer.timeout.connect(self._refresh_prices)
        timer.start()
        self._refresh_timer = timer

    def _refresh_prices(self) -> None:
        credential = self.active_credential
        if credential is None or not credential.key or not credential.has_endpoint:
            return
        if credential.id in self._discovery_workers:
            return
        self._silent_refresh.add(credential.id)
        self.start_discovery(credential.id, force=True)

    @property
    def models(self) -> list[ModelInfo]:
        return self._model_cache.get(self._active_id, [])

    def models_for(self, credential_id: str) -> list[ModelInfo]:
        return self._model_cache.get(credential_id, [])

    def text_models(self) -> list[ModelInfo]:
        return [model for model in self.models if model.category == "text"]

    def best_text_model(self) -> ModelInfo | None:
        return best_text_model(self.models)

    def start_discovery(self, credential_id: str, force: bool = False) -> None:
        credential = next(
            (item for item in self.credentials if item.id == credential_id), None
        )
        if credential is None:
            return
        worker = self._discovery_workers.get(credential_id)
        if worker is not None and worker.isRunning():
            return
        if not force:
            last = self._last_discovery.get(credential_id, 0.0)
            if time.time() - last < CACHE_TTL_SECONDS and self._model_cache.get(credential_id):
                return
        self._last_discovery[credential_id] = time.time()
        worker = DiscoveryWorker(credential)
        self._discovery_workers[credential_id] = worker
        worker.succeeded.connect(
            lambda result, cid=credential_id: self._on_discovery_succeeded(cid, result)
        )
        worker.failed.connect(
            lambda message, cid=credential_id: self._on_discovery_failed(cid, message)
        )
        worker.finished.connect(
            lambda cid=credential_id: self._discovery_workers.pop(cid, None)
        )
        self.jobs.submit(worker)

    def _on_discovery_succeeded(
        self, credential_id: str, result: DiscoveryResult
    ) -> None:
        silent = credential_id in self._silent_refresh
        self._silent_refresh.discard(credential_id)
        self._persist_discovery(credential_id, result)
        previous = self._model_cache.get(credential_id, [])
        changed = bool(result.models) and (
            model_signature(previous) != model_signature(result.models)
        )
        if result.models and changed:
            # Only swap (and repaint) when the catalog really changed, so a
            # background tariff check never disturbs an open model list.
            self._model_cache[credential_id] = list(result.models)
        if credential_id == self._active_id:
            if changed:
                self.modelsChanged.emit()
            if result.models and changed:
                self.statusMessage.emit(
                    tr("Каталог: {} моделей · {}").format(
                        len(result.models), result.source
                    )
                )
            elif not silent and result.models:
                self.statusMessage.emit(
                    tr("Каталог актуален: {} моделей").format(len(result.models))
                )
            for warning in result.errors[:2]:
                self.statusMessage.emit(tr("Каталог: {}").format(warning))
        self.discoveryFinished.emit(credential_id, result)

    def _on_discovery_failed(self, credential_id: str, message: str) -> None:
        self._silent_refresh.discard(credential_id)
        if credential_id == self._active_id and not self.models:
            self.statusMessage.emit(
                tr("Каталог моделей недоступен: {}").format(message)
            )
        self.discoveryFinished.emit(credential_id, None)

    def _persist_discovery(self, credential_id: str, result: DiscoveryResult) -> None:
        payload = {
            "fetched_at": result.fetched_at
            or datetime.now(timezone.utc).isoformat(),
            "endpoint": result.endpoint,
            "source": result.source,
            "models": [model.to_dict() for model in result.models],
            "warnings": list(result.warnings),
            "errors": list(result.errors),
        }
        try:
            self.database.cache_set(f"models:{credential_id}", payload)
        except Exception:
            pass
        self._model_meta[credential_id] = payload

    def _load_cached_models(self, credential_id: str) -> list[ModelInfo]:
        if credential_id in self._model_cache:
            return self._model_cache[credential_id]
        try:
            payload = self.database.cache_get(f"models:{credential_id}")
        except Exception:
            payload = None
        if not isinstance(payload, dict):
            return []
        models: list[ModelInfo] = []
        for item in payload.get("models") or []:
            if isinstance(item, dict):
                try:
                    models.append(ModelInfo.from_dict(item))
                except Exception:
                    continue
        if models:
            self._model_cache[credential_id] = models
            self._model_meta[credential_id] = payload
        return models

    def cached_meta(self, credential_id: str) -> dict[str, Any]:
        if credential_id in self._model_meta:
            return self._model_meta[credential_id]
        self._load_cached_models(credential_id)
        return self._model_meta.get(credential_id, {})

    def refresh_models(self, force: bool = True) -> None:
        if self.active_credential is None:
            self.statusMessage.emit(tr("Сначала выберите ключ или добавьте новый."))
            return
        self.start_discovery(self._active_id, force=force)

    def clear_model_cache(self) -> int:
        removed = 0
        for credential in self.credentials:
            try:
                self.database.cache_delete(f"models:{credential.id}")
                removed += 1
            except Exception:
                pass
            self._model_cache.pop(credential.id, None)
            self._model_meta.pop(credential.id, None)
            self._last_discovery.pop(credential.id, None)
        self.modelsChanged.emit()
        return removed

    # ------------------------------------------------------------------
    # Ping
    # ------------------------------------------------------------------
    def ping_credential(self, credential: Credential | None = None) -> PingWorker | None:
        target = credential or self.active_credential
        if target is None:
            self.statusMessage.emit(tr("Нет активного ключа для проверки."))
            return None
        worker = PingWorker(target)
        self.jobs.submit(worker)
        return worker

    # ------------------------------------------------------------------
    # Appearance
    # ------------------------------------------------------------------
    def apply_theme(self, name: str) -> None:
        name = name if name in {"auto", "light", "dark", "oled"} else "auto"
        self.settings.theme = name
        mapping = {
            "auto": Theme.AUTO,
            "light": Theme.LIGHT,
            "dark": Theme.DARK,
            "oled": Theme.DARK,
        }
        setTheme(mapping[name], save=False, lazy=False)
        self._sync_design_tokens()
        self.themeChanged.emit()

    def _accent_value(self) -> str:
        custom = self.settings.accent_color
        if custom:
            return custom
        from PySide6.QtGui import QPalette

        app = QApplication.instance()
        if isinstance(app, QApplication):
            highlight = app.palette().color(QPalette.ColorRole.Highlight)
            if highlight.isValid() and highlight.saturation() > 40:
                return highlight.name()
        return "#6C5CE7"

    def apply_accent(self, color: str | None) -> None:
        """``None``/empty restores the built-in AetherForge violet."""

        self.settings.accent_color = color or ""
        self._sync_design_tokens()
        self.appearanceChanged.emit()

    def apply_glass(self, value: int) -> None:
        value = max(0, min(100, int(value)))
        self.settings.glass_strength = value
        self.settings.mica_enabled = value > 0
        self._sync_design_tokens()
        self.appearanceChanged.emit()

    def apply_corner_radius(self, value: int) -> None:
        self.settings.corner_radius = int(value)
        self._sync_design_tokens()

    def apply_density(self, value: str) -> None:
        self.settings.density = value
        self._sync_design_tokens()
        self.modelsChanged.emit()

    def apply_animations(self, enabled: bool) -> None:
        self.settings.animations_enabled = bool(enabled)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setProperty("animationsEnabled", bool(enabled))
            self._apply_animation_flags(app)
        self.appearanceChanged.emit()

    def apply_model_meta(self, enabled: bool) -> None:
        self.settings.show_model_meta = bool(enabled)
        set_design_tokens(model_meta=bool(enabled))
        self.modelsChanged.emit()

    def set_language(self, code: str) -> bool:
        return i18n.set_language(code)

    def reset_design(self) -> None:
        self.settings.reset_ui_settings()
        setTheme(Theme.AUTO, save=False, lazy=False)
        self.settings.mica_enabled = True
        self._sync_design_tokens()
        self.themeChanged.emit()
        self.appearanceChanged.emit()
        self.modelsChanged.emit()

    def _sync_design_tokens(self) -> None:
        settings = self.settings
        set_design_tokens(
            radius=settings.corner_radius,
            density=settings.density,
            glass=settings.glass_strength,
            accent=settings.accent_color,
            oled=settings.theme == "oled",
            animations=settings.animations_enabled,
            model_meta=settings.show_model_meta,
        )
        try:
            setThemeColor(QColor(self._accent_value()), save=False, lazy=False)
        except Exception:
            pass
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setProperty("animationsEnabled", bool(settings.animations_enabled))
            refresh_design(app)
            self._apply_animation_flags(app)

    @staticmethod
    def _apply_animation_flags(app: QApplication) -> None:
        enabled = bool(app.property("animationsEnabled"))
        try:
            from PySide6.QtCore import Qt

            for name in (
                "UI_AnimateCombo",
                "UI_AnimateMenu",
                "UI_AnimateTooltip",
                "UI_FadeTooltip",
            ):
                effect = getattr(Qt.UIEffect, name, None)
                if effect is not None:
                    app.setEffectEnabled(effect, enabled)
        except Exception:
            pass

    def apply_mica(self, enabled: bool) -> None:
        self.settings.mica_enabled = bool(enabled)
        self.settings.glass_strength = 100 if enabled else 0
        self._sync_design_tokens()
        self.appearanceChanged.emit()

    def toggle_theme(self) -> None:
        from qfluentwidgets import isDarkTheme

        self.apply_theme("light" if isDarkTheme() else "dark")

    # ------------------------------------------------------------------
    # Jobs
    # ------------------------------------------------------------------
    def cancel_job(self, job_id: str) -> None:
        self.jobs.cancel(job_id)

    def cancel_all(self) -> bool:
        return self.jobs.cancel_all()

    def shutdown(self) -> None:
        self.jobs.shutdown()

    # ------------------------------------------------------------------
    # Misc
    # ------------------------------------------------------------------
    def app_summary(self) -> dict[str, Any]:
        counts = {"image": 0, "video": 0, "all": 0}
        try:
            counts = self.database.media_counts()
        except Exception:
            pass
        return {
            "version": VERSION,
            "media": counts,
            "models": len(self.models),
            "credentials": len(self.credentials),
            "provider": self.active_credential.provider if self.active_credential else "",
            "output_dir": str(self.settings.output_dir),
        }
