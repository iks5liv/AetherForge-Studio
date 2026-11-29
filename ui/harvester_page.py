"""Key harvester diagnostics and credential management."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from qfluentwidgets import (
    CaptionLabel,
    ComboBox,
    FluentIcon as FIF,
    InfoBar,
    InfoBarPosition,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    SmoothScrollArea,
    StrongBodyLabel,
    TextEdit,
    TransparentPushButton,
    TransparentToolButton,
    isDarkTheme,
)

from core import platform_utils
from core.opencode_harvester import Credential, HarvestResult
from ui.app_state import AppState
from core.i18n import tr
from ui.widgets import (
    PageTitle,
    PanelCard,
    design_radius,
    ellipsize,
    format_bytes,
    make_scroll_transparent,
)


PROVIDER_DEFAULTS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "fal": "https://fal.run",
    "replicate": "https://api.replicate.com/v1",
    "bfl": "https://api.bfl.ai/v1",
    "google": "https://generativelanguage.googleapis.com/v1beta",
    "polza": "https://polza.ai/api/v1",
    "custom": "",
}

PROVIDER_LABELS = {
    "openai": "OpenAI / совместимый шлюз",
    "openrouter": "OpenRouter",
    "fal": "Fal.ai",
    "replicate": "Replicate",
    "bfl": "Black Forest Labs",
    "google": "Google Gemini / Imagen / Veo",
    "polza": "Polza.ai",
    "custom": "Другой шлюз",
}


class StatCard(QFrame):
    def __init__(self, caption: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StatCard")
        self._caption = caption
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(2)
        self.value_label = StrongBodyLabel("0", self)
        font = self.value_label.font()
        font.setPointSize(19)
        font.setWeight(QFont.Weight.DemiBold)
        self.value_label.setFont(font)
        layout.addWidget(self.value_label)
        self.caption_label = CaptionLabel(tr(caption), self)
        self.caption_label.setObjectName("MutedText")
        layout.addWidget(self.caption_label)
        self.apply_theme()

    def set_caption(self, caption: str) -> None:
        self._caption = caption
        self.caption_label.setText(tr(caption))

    def apply_theme(self) -> None:
        radius = design_radius()
        self.setStyleSheet(
            "QFrame#StatCard { background: rgba(255,255,255,0.055); "
            f"border: 1px solid rgba(255,255,255,0.07); border-radius: {radius}px; }}"
            if isDarkTheme()
            else "QFrame#StatCard { background: rgba(255,255,255,0.82); "
            f"border: 1px solid rgba(0,0,0,0.06); border-radius: {radius}px; }}"
        )

    def set_value(self, value: str) -> None:
        self.value_label.setText(value)


class HarvesterPage(QWidget):
    def __init__(self, state: AppState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("harvesterPage")
        self.state = state
        self._last_provider = "openai"
        self._default_base = PROVIDER_DEFAULTS["openai"]

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(10)
        self.page_title = PageTitle(
            tr("Ключи и диагностика"),
            tr(
                "Автоматический перехват OpenCode / .env / системного окружения на Windows, Linux и macOS. Ключи хранятся только в памяти сессии и показываются маскированно."
            ),
        )
        header.addWidget(self.page_title, 1)
        self.scan_button = PrimaryPushButton(
            FIF.SYNC, tr("Перехватить ключи"), self
        )
        self.scan_button.clicked.connect(self._rescan)
        header.addWidget(self.scan_button)
        root.addLayout(header)

        stats = QHBoxLayout()
        stats.setSpacing(12)
        self.stat_keys = StatCard("ключей найдено", self)
        self.stat_models = StatCard("моделей в каталоге", self)
        self.stat_files = StatCard("конфигов прочитано", self)
        self.stat_time = StatCard("время сканирования", self)
        for card in (self.stat_keys, self.stat_models, self.stat_files, self.stat_time):
            stats.addWidget(card, 1)
        root.addLayout(stats)

        content = QHBoxLayout()
        content.setSpacing(14)

        # ------------------------------------------------------------------
        # Credential list
        # ------------------------------------------------------------------
        list_host = PanelCard(tr("Найденные профили"), self)
        self.list_host = list_host
        self.list_scroll = SmoothScrollArea(list_host)
        self.list_scroll.setWidgetResizable(True)
        self.list_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.list_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_container = QWidget()
        self.list_container.setObjectName("PageRoot")
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 6, 0)
        self.list_layout.setSpacing(10)
        self.list_layout.addStretch(1)
        self.list_scroll.setWidget(self.list_container)
        make_scroll_transparent(self.list_scroll)
        list_host.add(self.list_scroll, 1)
        content.addWidget(list_host, 1)

        side = QVBoxLayout()
        side.setSpacing(12)
        side.setContentsMargins(0, 0, 0, 0)
        manual_card = PanelCard(tr("Добавить ключ вручную"), self)
        self.manual_card = manual_card
        manual_hint = CaptionLabel(
            tr(
                "Если ключ не найден автоматически, укажите провайдера и Base URL."
            ),
            manual_card,
        )
        manual_hint.setObjectName("MutedText")
        manual_hint.setWordWrap(True)
        manual_card.add(manual_hint)
        self.manual_hint = manual_hint
        self.provider_combo = ComboBox(manual_card)
        for key, label in PROVIDER_LABELS.items():
            self.provider_combo.addItem(tr(label), userData=key)
        self.provider_combo.currentIndexChanged.connect(self._provider_changed)
        manual_card.add(self.provider_combo)

        self.base_url_edit = LineEdit(manual_card)
        self.base_url_edit.setPlaceholderText("https://api.example.com/v1")
        self.base_url_edit.setText(self._default_base)
        manual_card.add(self.base_url_edit)

        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self.key_edit = LineEdit(manual_card)
        self.key_edit.setPlaceholderText("API key")
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        key_row.addWidget(self.key_edit, 1)
        self.reveal_button = TransparentToolButton(FIF.VIEW, manual_card)
        self.reveal_button.setCheckable(True)
        self.reveal_button.setToolTip(tr("Показать / скрыть введённый ключ"))
        self.reveal_button.toggled.connect(self._toggle_reveal)
        key_row.addWidget(self.reveal_button)
        manual_card.add_layout(key_row)

        self.label_edit = LineEdit(manual_card)
        self.label_edit.setPlaceholderText(tr("Название профиля (необязательно)"))
        manual_card.add(self.label_edit)

        self.add_button = PrimaryPushButton(
            FIF.ADD, tr("Добавить и активировать"), manual_card
        )
        self.add_button.clicked.connect(self._add_manual)
        manual_card.add(self.add_button)
        side.addWidget(manual_card)

        diagnostics_card = PanelCard(tr("Диагностика сканирования"), self)
        self.diagnostics_card = diagnostics_card
        self.diagnostics = TextEdit(diagnostics_card)
        self.diagnostics.setReadOnly(True)
        self.diagnostics.setMinimumHeight(190)
        self.diagnostics.setPlaceholderText(
            tr("Запустите сканирование, чтобы увидеть отчёт.")
        )
        diagnostics_card.add(self.diagnostics, 1)
        side.addWidget(diagnostics_card, 1)
        side_container = QWidget()
        side_container.setObjectName("PageRoot")
        side_container.setLayout(side)
        side_container.setFixedWidth(392)
        content.addWidget(side_container)
        root.addLayout(content, 1)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.status = CaptionLabel(tr("Готово"), self)
        self.status.setObjectName("MutedText")
        status_row.addWidget(self.status, 1)
        self.open_data_button = TransparentPushButton(
            FIF.FOLDER, tr("Папка данных"), self
        )
        self.open_data_button.clicked.connect(self._open_data_dir)
        status_row.addWidget(self.open_data_button)
        root.addLayout(status_row)

        state.credentialsChanged.connect(self._rebuild_credentials)
        state.modelsChanged.connect(self._update_stats)
        state.discoveryFinished.connect(lambda _cid, _result: self._update_stats())
        state.harvestFinished.connect(self._on_harvest_finished)
        state.statusMessage.connect(self._on_status)
        state.themeChanged.connect(self._apply_theme)
        state.appearanceChanged.connect(self._apply_theme)
        self._rebuild_from_state()

    def _apply_theme(self) -> None:
        for card in (self.stat_keys, self.stat_models, self.stat_files, self.stat_time):
            card.apply_theme()
        self.update()

    # ------------------------------------------------------------------
    # State -> UI
    # ------------------------------------------------------------------
    def _rebuild_from_state(self) -> None:
        self._update_stats()
        self._rebuild_credentials()
        result = self.state.harvest_result
        if result is not None:
            self._fill_diagnostics(result)

    def _update_stats(self) -> None:
        self.stat_keys.set_value(str(len(self.state.credentials)))
        self.stat_models.set_value(str(len(self.state.models)))
        result = self.state.harvest_result
        if result is not None:
            self.stat_files.set_value(str(len(result.files)))
            self.stat_time.set_value(f"{result.elapsed:.2f} " + tr("с"))
        else:
            self.stat_files.set_value("0")
            self.stat_time.set_value("—")

    def _clear_credentials(self) -> None:
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild_credentials(self) -> None:
        self._clear_credentials()
        if not self.state.credentials:
            empty = CaptionLabel(
                tr("Ключи не найдены. Запустите сканирование или добавьте ключ справа."),
                self.list_container,
            )
            empty.setObjectName("MutedText")
            empty.setWordWrap(True)
            self.list_layout.addWidget(empty)
            self.list_layout.addStretch(1)
            self._update_stats()
            return
        for credential in self.state.credentials:
            self.list_layout.addWidget(self._credential_card(credential))
        self.list_layout.addStretch(1)
        self._update_stats()

    def _credential_card(self, credential: Credential) -> QWidget:
        active = credential.id == self.state.active_id
        title = credential.provider.upper()
        if credential.label:
            title += f" · {ellipsize(credential.label, 56)}"
        card = PanelCard(title, self.list_container)
        if active:
            chip = CaptionLabel(tr("● активный"), card)
            chip.setObjectName("AccentText")
            card.add_action(chip)

        key_label = CaptionLabel(
            credential.masked_key or tr("ключ отсутствует"), card
        )
        key_font = QFont("Cascadia Mono", 9)
        key_font.setStyleHint(QFont.StyleHint.Monospace)
        key_label.setFont(key_font)
        card.add(key_label)

        base_value = credential.base_url or tr("Base URL не определён")
        base_label = CaptionLabel(ellipsize(base_value, 74), card)
        base_label.setObjectName("MutedText" if credential.base_url else "AccentText")
        base_label.setToolTip(base_value)
        base_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.add(base_label)

        source_bits = [
            tr("Источник:")
            + f" {tr(credential.source) if credential.source else tr('неизвестно')}"
        ]
        if credential.env_var:
            source_bits.append(f"ENV: {credential.env_var}")
        if credential.auth_style:
            source_bits.append(f"Auth: {credential.auth_style}")
        source_label = CaptionLabel(" · ".join(source_bits), card)
        source_label.setObjectName("MutedText")
        source_label.setWordWrap(True)
        card.add(source_label)

        models = self.state.models_for(credential.id)
        configured = len(credential.configured_models)
        if models:
            models_label = CaptionLabel(
                tr("Каталог: {} моделей (фото {}, видео {})").format(
                    len(models),
                    sum(1 for m in models if m.is_image),
                    sum(1 for m in models if m.is_video),
                ),
                card,
            )
            models_label.setObjectName("MutedText")
            card.add(models_label)
        elif configured:
            models_label = CaptionLabel(
                tr("Моделей в конфиге OpenCode: {}").format(configured), card
            )
            models_label.setObjectName("MutedText")
            models_label.setToolTip("\n".join(credential.configured_models[:40]))
            card.add(models_label)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        activate = PrimaryPushButton(
            tr("Активный") if active else tr("Активировать"), card
        )
        activate.setEnabled(not active)
        activate.clicked.connect(
            lambda _checked=False, cid=credential.id: self.state.set_active_credential(cid)
        )
        actions.addWidget(activate)
        ping = PushButton(tr("Проверить"), card)
        ping.clicked.connect(
            lambda _checked=False, cred=credential: self._ping(cred)
        )
        actions.addWidget(ping)
        if credential.base_url:
            copy = TransparentToolButton(FIF.COPY, card)
            copy.setToolTip(tr("Скопировать Base URL"))
            copy.clicked.connect(lambda: self._copy_base_url(credential.base_url))
            actions.addWidget(copy)
        actions.addStretch(1)
        card.add_layout(actions)
        return card

    def _fill_diagnostics(self, result: HarvestResult) -> None:
        lines: list[str] = []
        lines.append(tr("Сканирование: {:.2f} с").format(result.elapsed))
        lines.append(
            tr("Ключей: {} · Конфигов: {}").format(
                len(result.credentials), len(result.files)
            )
        )
        if result.provider_bases:
            lines.append("")
            lines.append(tr("Base URL провайдеров:"))
            for provider, base in result.provider_bases.items():
                lines.append(f"  {provider}: {base}")
        if result.scanned_dirs:
            lines.append("")
            lines.append(tr("Проверенные папки:"))
            for folder in result.scanned_dirs:
                lines.append(f"  {folder}")
        if result.files:
            lines.append("")
            lines.append(tr("Файлы:"))
            for report in result.files:
                suffix = (
                    " · " + tr("ключей {}").format(report.found_keys)
                    if report.found_keys
                    else ""
                )
                status = "ok" if report.parsed else tr("не распознан")
                size = f" · {format_bytes(report.size)}" if report.size else ""
                line = f"  [{status}] {report.path}{suffix}{size}"
                if report.error:
                    line += f" — {tr(report.error)}"
                lines.append(line)
        if result.errors:
            lines.append("")
            lines.append(tr("Ошибки:"))
            for error in result.errors:
                lines.append(f"  {tr(error)}")
        if not result.credentials:
            lines.append("")
            lines.append(
                tr(
                    "Ключи не найдены. Проверьте, что OpenCode авторизован, или добавьте ключ вручную справа."
                )
            )
        self.diagnostics.setPlainText("\n".join(lines))

    def _on_harvest_finished(self, result: HarvestResult) -> None:
        self.scan_button.setEnabled(True)
        self.scan_button.setText(tr("Перехватить ключи"))
        self._fill_diagnostics(result)
        self._update_stats()
        self._rebuild_credentials()
        if result.credentials:
            self._notify(
                tr("Сканирование завершено"),
                tr("Найдено {} профилей за {:.2f} с.").format(
                    len(result.credentials), result.elapsed
                ),
            )
        else:
            self._notify(
                tr("Ключи не найдены"),
                tr("Добавьте ключ вручную или авторизуйтесь в OpenCode."),
                error=True,
            )

    def _on_status(self, message: str) -> None:
        if message:
            self.status.setText(ellipsize(message, 150))

    def _rescan(self) -> None:
        self.scan_button.setEnabled(False)
        self.scan_button.setText(tr("Сканирую…"))
        self.state.refresh_credentials()
        QTimer.singleShot(8000, self._restore_scan_button)

    def _restore_scan_button(self) -> None:
        if self.scan_button.isEnabled():
            return
        self.scan_button.setEnabled(True)
        self.scan_button.setText(tr("Перехватить ключи"))

    # ------------------------------------------------------------------
    # Manual credential
    # ------------------------------------------------------------------
    def _provider_changed(self) -> None:
        provider = self.provider_combo.currentData() or "custom"
        current = self.base_url_edit.text().strip()
        if not current or current == self._default_base:
            self._default_base = PROVIDER_DEFAULTS.get(provider, "")
            self.base_url_edit.setText(self._default_base)
        self._last_provider = provider

    def _toggle_reveal(self, checked: bool) -> None:
        self.key_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
        )

    def _add_manual(self) -> None:
        key = self.key_edit.text().strip()
        base_url = self.base_url_edit.text().strip()
        provider = self.provider_combo.currentData() or "custom"
        if not key:
            self._notify(tr("Нет ключа"), tr("Введите API key."), error=True)
            return
        if not base_url:
            self._notify(
                tr("Нет Base URL"),
                tr("Укажите адрес шлюза, например https://api.openai.com/v1."),
                error=True,
            )
            return
        credential = self.state.add_manual_credential(
            key, base_url, provider, self.label_edit.text().strip()
        )
        self.key_edit.clear()
        self.label_edit.clear()
        self._notify(
            tr("Ключ добавлен"),
            tr("{} · {}. Каталог моделей загружается.").format(
                credential.provider, credential.masked_key
            ),
        )

    # ------------------------------------------------------------------
    # Ping / open
    # ------------------------------------------------------------------
    def _ping(self, credential: Credential) -> None:
        worker = self.state.ping_credential(credential)
        if worker is None:
            return
        self.status.setText(tr("Проверка {}…").format(credential.provider))

        def done(result: dict[str, Any]) -> None:
            ok = bool(result.get("ok"))
            latency = float(result.get("latency", 0.0) or 0.0)
            endpoint = str(result.get("endpoint", ""))
            message = str(result.get("message", ""))
            if ok:
                self.status.setText(
                    f"{credential.provider}: OK · {latency:.0f} " + tr("мс") + f" · {endpoint}"
                )
                self._notify(
                    tr("Подключение работает"),
                    f"HTTP {result.get('status', 0)} · {latency:.0f} " + tr("мс") + f" · {endpoint}",
                )
            else:
                self.status.setText(
                    f"{credential.provider}: " + tr("ошибка подключения")
                )
                self._notify(
                    tr("Подключение не удалось"),
                    message or tr("Проверьте ключ и Base URL."),
                    error=True,
                )

        def failed(message: str) -> None:
            self.status.setText(
                f"{credential.provider}: " + tr("ошибка подключения")
            )
            self._notify(tr("Проверка не удалась"), message, error=True)

        worker.succeeded.connect(done)
        worker.failed.connect(failed)

    def _copy_base_url(self, base_url: str) -> None:
        from PySide6.QtWidgets import QApplication

        QApplication.clipboard().setText(base_url)
        self._notify(tr("Скопировано"), base_url)

    def _open_data_dir(self) -> None:
        folder = self.state.settings.base_dir
        folder.mkdir(parents=True, exist_ok=True)
        platform_utils.open_path(folder)

    # ------------------------------------------------------------------
    # Localization
    # ------------------------------------------------------------------
    def retranslate_ui(self) -> None:
        self.page_title.title.setText(tr("Ключи и диагностика"))
        self.page_title.subtitle.setText(
            tr(
                "Автоматический перехват OpenCode / .env / системного окружения на Windows, Linux и macOS. Ключи хранятся только в памяти сессии и показываются маскированно."
            )
        )
        if self.scan_button.isEnabled():
            self.scan_button.setText(tr("Перехватить ключи"))
        for card in (self.stat_keys, self.stat_models, self.stat_files, self.stat_time):
            card.set_caption(card._caption)
        self.list_host.set_title(tr("Найденные профили"))
        self.manual_card.set_title(tr("Добавить ключ вручную"))
        self.manual_hint.setText(
            tr("Если ключ не найден автоматически, укажите провайдера и Base URL.")
        )
        for row in range(self.provider_combo.count()):
            key = self.provider_combo.itemData(row)
            self.provider_combo.setItemText(row, tr(PROVIDER_LABELS.get(str(key), str(key))))
        self.reveal_button.setToolTip(tr("Показать / скрыть введённый ключ"))
        self.label_edit.setPlaceholderText(tr("Название профиля (необязательно)"))
        self.add_button.setText(tr("Добавить и активировать"))
        self.diagnostics_card.set_title(tr("Диагностика сканирования"))
        self.diagnostics.setPlaceholderText(
            tr("Запустите сканирование, чтобы увидеть отчёт.")
        )
        self.open_data_button.setText(tr("Папка данных"))
        self._rebuild_credentials()

    # ------------------------------------------------------------------
    # Misc
    # ------------------------------------------------------------------
    def _notify(self, title: str, content: str, error: bool = False) -> None:
        factory = InfoBar.error if error else InfoBar.success
        factory(
            title=title,
            content=ellipsize(content, 220),
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            duration=4600,
            position=InfoBarPosition.TOP_RIGHT,
            parent=self.window(),
        )
