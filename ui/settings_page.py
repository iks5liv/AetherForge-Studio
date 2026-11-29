"""Fluent settings page: language, design tokens and workspace options.

Every control applies its value immediately and persists it through
:class:`core.settings.AppSettings`; the page never asks the user to restart.
The visual language is identical to the studio pages: the same ``PanelCard``
groups, the same 150 px caption column and the same Fluent controls, so the
new tab cannot disturb the existing layout.
"""

from __future__ import annotations

import platform
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QToolButton,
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
    PushButton,
    Slider,
    SmoothScrollArea,
    StrongBodyLabel,
    SwitchButton,
    TransparentPushButton,
    TransparentToolButton,
)

from core import platform_utils
from core.branding import APP_NAME, ensure_icon_assets, qicon
from core.desktop_shortcut import (
    create_shortcut_async,
    shortcut_display_name,
    shortcut_path,
)
from core.i18n import LANGUAGES, tr
from core.settings import VERSION
from ui.app_state import AppState
from ui.widgets import (
    NumberSpinBox,
    PageTitle,
    PanelCard,
    ellipsize,
    format_bytes,
    make_scroll_transparent,
)


#: Accent presets: ``(label, hex)``.  System accent is resolved at runtime.
ACCENT_PRESETS: tuple[tuple[str, str], ...] = (
    ("Windows Blue", "#0078D4"),
    ("Cyber Violet", "#6C5CE7"),
    ("Emerald Mint", "#00B894"),
    ("Sunset Coral", "#FF6B6B"),
    ("Golden Amber", "#F5A623"),
)

THEMES = (
    ("Системная", "auto"),
    ("Светлая (Light)", "light"),
    ("Тёмная (Dark)", "dark"),
    ("Полуночный OLED (Ultra Dark)", "oled"),
)

RADII = (
    ("Острые (4px)", 4),
    ("Стандарт Windows 11 (8px)", 8),
    ("Мягкие (16px)", 16),
)

DENSITIES = (
    ("Компактный", "compact"),
    ("Комфортный (По умолчанию)", "comfortable"),
)


def _version(module_name: str) -> str:
    try:
        module = __import__(module_name)
        return str(getattr(module, "__version__", "—"))
    except Exception:
        return "—"


def _system_accent() -> str:
    app = QApplication.instance()
    if isinstance(app, QApplication):
        color = app.palette().color(QPalette.ColorRole.Highlight)
        if color.isValid() and color.saturation() > 30:
            return color.name()
    return "#0078D4"


class SettingsPage(QWidget):
    def __init__(self, state: AppState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsPage")
        self.state = state
        self._shortcut_signals = None
        self._texts: list[tuple[QLabel, str]] = []
        self._buttons: list[tuple[PushButton | TransparentPushButton, str]] = []
        self._tooltips: list[tuple[QWidget, str]] = []
        self._card_titles: list[tuple[PanelCard, str]] = []
        self._swatch_buttons: dict[str, QToolButton] = {}
        self._switches: list[SwitchButton] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.scroll = SmoothScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        host.setObjectName("PageRoot")
        outer = QHBoxLayout(host)
        outer.setContentsMargins(24, 18, 24, 20)
        outer.setSpacing(18)
        column = QVBoxLayout()
        column.setSpacing(12)
        column.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(column, 1)

        self.page_title = PageTitle(
            tr("Настройки"),
            tr("Внешний вид, папки, каталог моделей и состояние приложения."),
        )
        column.addWidget(self.page_title)

        self._build_language_card(host, column)
        self._build_appearance_card(host, column)
        self._build_workspace_card(host, column)
        self._build_system_card(host, column)
        self._build_catalog_card(host, column)
        self._build_studio_card(host, column)
        self._build_storage_card(host, column)
        self._build_about_card(host, column)
        column.addStretch(1)

        self.scroll.setWidget(host)
        make_scroll_transparent(self.scroll)
        root.addWidget(self.scroll, 1)

        state.modelsChanged.connect(self._update_stats)
        state.credentialsChanged.connect(self._update_stats)
        state.mediaChanged.connect(self._update_storage)
        state.discoveryFinished.connect(lambda _cid, _result: self._update_stats())
        state.themeChanged.connect(self._sync_theme)
        state.appearanceChanged.connect(self._sync_appearance)
        self._update_stats()
        self._update_storage()
        self._update_shortcut_state()
        self._sync_theme()
        self._sync_appearance()

    # ------------------------------------------------------------------
    # Small builders
    # ------------------------------------------------------------------
    def _label(
        self,
        parent: QWidget,
        key: str,
        *,
        muted: bool = False,
        width: int = 190,
    ) -> CaptionLabel:
        label = CaptionLabel(tr(key), parent)
        if muted:
            label.setObjectName("MutedText")
        if width:
            label.setFixedWidth(width)
        elif muted:
            label.setWordWrap(True)
        self._texts.append((label, key))
        return label

    def _button(self, widget, key: str):
        widget.setText(tr(key))
        self._buttons.append((widget, key))
        return widget

    def _switch(self, parent: QWidget) -> SwitchButton:
        switch = SwitchButton(parent)
        switch.setOnText(tr("Вкл"))
        switch.setOffText(tr("Выкл"))
        self._switches.append(switch)
        return switch

    def _card(self, parent: QWidget, key: str) -> PanelCard:
        card = PanelCard(tr(key), parent)
        self._card_titles.append((card, key))
        return card

    def _tooltip(self, widget: QWidget, key: str) -> None:
        widget.setToolTip(tr(key))
        self._tooltips.append((widget, key))

    def _row(self, card: PanelCard, label_key: str, control: QWidget, hint_key: str = ""):
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._label(card, label_key))
        row.addWidget(control, 1 if hint_key == "" else 0)
        if hint_key:
            hint = self._label(card, hint_key, muted=True, width=0)
            hint.setWordWrap(True)
            row.addWidget(hint, 1)
        row.addStretch(0) if hint_key == "" else None
        card.add_layout(row)
        return row

    # ------------------------------------------------------------------
    # Language
    # ------------------------------------------------------------------
    def _build_language_card(self, host: QWidget, column: QVBoxLayout) -> None:
        card = self._card(host, "Язык интерфейса")
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._label(card, "Язык интерфейса"))
        self.language_combo = ComboBox(card)
        for code, native in LANGUAGES:
            self.language_combo.addItem(native, userData=code)
        index = self.language_combo.findData(self.state.settings.language)
        self.language_combo.setCurrentIndex(index if index >= 0 else 0)
        self.language_combo.currentIndexChanged.connect(self._language_changed)
        row.addWidget(self.language_combo, 1)
        card.add_layout(row)
        hint = self._label(
            card,
            "Язык применяется сразу — перезапуск не требуется.",
            muted=True,
            width=0,
        )
        card.add(hint)
        column.addWidget(card)

    def _language_changed(self) -> None:
        code = str(self.language_combo.currentData() or "ru")
        self.state.set_language(code)

    # ------------------------------------------------------------------
    # Appearance
    # ------------------------------------------------------------------
    def _build_appearance_card(self, host: QWidget, column: QVBoxLayout) -> None:
        card = self._card(host, "Оформление")

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._label(card, "Тема"))
        self.theme_combo = ComboBox(card)
        for key, value in THEMES:
            self.theme_combo.addItem(tr(key), userData=value)
        index = self.theme_combo.findData(self.state.settings.theme)
        self.theme_combo.setCurrentIndex(index if index >= 0 else 0)
        self.theme_combo.currentIndexChanged.connect(self._theme_changed)
        row.addWidget(self.theme_combo, 1)
        card.add_layout(row)

        # Accent swatches ------------------------------------------------
        accent_row = QHBoxLayout()
        accent_row.setSpacing(8)
        accent_row.addWidget(self._label(card, "Акцентный цвет"))
        swatch_host = QWidget(card)
        swatches = QHBoxLayout(swatch_host)
        swatches.setContentsMargins(0, 0, 0, 0)
        swatches.setSpacing(7)
        for label, color in ACCENT_PRESETS:
            swatches.addWidget(self._make_swatch(swatch_host, label, color))
        swatches.addWidget(
            self._make_swatch(swatch_host, "Системный акцент ОС", _system_accent(), system=True)
        )
        self.custom_color_button = TransparentPushButton(FIF.PALETTE, "", swatch_host)
        self._button(self.custom_color_button, "Свой цвет…")
        self.custom_color_button.clicked.connect(self._pick_custom_color)
        swatches.addWidget(self.custom_color_button)
        swatches.addStretch(1)
        accent_row.addWidget(swatch_host, 1)
        card.add_layout(accent_row)

        # Glass / Mica ---------------------------------------------------
        glass_row = QHBoxLayout()
        glass_row.setSpacing(10)
        glass_row.addWidget(self._label(card, "Прозрачность (Mica)"))
        self.glass_slider = Slider(card)
        self.glass_slider.setOrientation(Qt.Orientation.Horizontal)
        self.glass_slider.setRange(0, 100)
        self.glass_slider.setValue(self.state.settings.glass_strength)
        self.glass_slider.valueChanged.connect(self._glass_changed)
        glass_row.addWidget(self.glass_slider, 1)
        self.glass_value = CaptionLabel(f"{self.state.settings.glass_strength}%", card)
        self.glass_value.setObjectName("MutedText")
        self.glass_value.setFixedWidth(46)
        glass_row.addWidget(self.glass_value)
        card.add_layout(glass_row)
        ends = QHBoxLayout()
        ends.setContentsMargins(200, 0, 0, 0)
        ends.setSpacing(10)
        ends.addWidget(self._label(card, "Плотный матовый", muted=True, width=0))
        ends.addStretch(1)
        ends.addWidget(self._label(card, "Лёгкая полупрозрачность", muted=True, width=0))
        card.add_layout(ends)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._label(card, "Скругление углов"))
        self.radius_combo = ComboBox(card)
        for key, value in RADII:
            self.radius_combo.addItem(tr(key), userData=value)
        index = self.radius_combo.findData(self.state.settings.corner_radius)
        self.radius_combo.setCurrentIndex(index if index >= 0 else 1)
        self.radius_combo.currentIndexChanged.connect(self._radius_changed)
        row.addWidget(self.radius_combo, 1)
        card.add_layout(row)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._label(card, "Плотность интерфейса"))
        self.density_combo = ComboBox(card)
        for key, value in DENSITIES:
            self.density_combo.addItem(tr(key), userData=value)
        index = self.density_combo.findData(self.state.settings.density)
        self.density_combo.setCurrentIndex(index if index >= 0 else 1)
        self.density_combo.currentIndexChanged.connect(self._density_changed)
        row.addWidget(self.density_combo, 1)
        card.add_layout(row)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._label(card, "Анимации интерфейса"))
        self.animations_switch = self._switch(card)
        self.animations_switch.setChecked(self.state.settings.animations_enabled)
        self.animations_switch.checkedChanged.connect(self.state.apply_animations)
        row.addWidget(self.animations_switch)
        hint = self._label(
            card,
            "Включить плавные переходы и подсветку.",
            muted=True,
            width=0,
        )
        row.addWidget(hint, 1)
        card.add_layout(row)

        self._glass_timer = QTimer(self)
        self._glass_timer.setSingleShot(True)
        self._glass_timer.setInterval(90)
        self._glass_timer.timeout.connect(self._apply_glass)
        self._pending_glass = self.state.settings.glass_strength
        column.addWidget(card)

    def _make_swatch(self, parent: QWidget, label: str, color: str, system: bool = False) -> QToolButton:
        button = QToolButton(parent)
        button.setFixedSize(24, 24)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip(tr(label))
        button.setStyleSheet(
            "QToolButton { border: 2px solid rgba(255,255,255,0.35);"
            f" border-radius: 12px; background: {color}; }}"
            "QToolButton:hover { border: 2px solid #ffffff; }"
        )
        value = "system" if system else color.lower()
        button.clicked.connect(
            lambda _checked=False, target=value: self._choose_accent(target)
        )
        self._swatch_buttons[value] = button
        self._tooltips.append((button, label))
        return button

    def _choose_accent(self, value: str) -> None:
        color = _system_accent() if value == "system" else value
        self.state.apply_accent(color)
        self._sync_swatches()

    def _pick_custom_color(self) -> None:
        current = QColor(self.state.settings.accent_color or "#6C5CE7")
        color = QColorDialog.getColor(current, self, tr("Акцентный цвет"))
        if color.isValid():
            self.state.apply_accent(color.name())
            self._sync_swatches()

    def _sync_swatches(self) -> None:
        current = self.state.settings.accent_color.lower()
        for value, button in self._swatch_buttons.items():
            active = (value == current) or (
                value == "system" and current == _system_accent().lower()
            )
            width = 3 if active else 2
            border = "#ffffff" if active else "rgba(255,255,255,0.35)"
            base = button.styleSheet().split("QToolButton {", 1)[-1]
            background = base.split("background:", 1)[-1].split(";", 1)[0].strip()
            button.setStyleSheet(
                f"QToolButton {{ border: {width}px solid {border};"
                f" border-radius: 12px; background: {background}; }}"
                "QToolButton:hover { border: 2px solid #ffffff; }"
            )

    def _glass_changed(self, value: int) -> None:
        self.glass_value.setText(f"{int(value)}%")
        self._pending_glass = int(value)
        self._glass_timer.start()

    def _apply_glass(self) -> None:
        self.state.apply_glass(self._pending_glass)

    # ------------------------------------------------------------------
    # Workspace
    # ------------------------------------------------------------------
    def _build_workspace_card(self, host: QWidget, column: QVBoxLayout) -> None:
        card = self._card(host, "Генерация и рабочее пространство")
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self._label(card, "Папка результатов"))
        self.output_edit = LineEdit(card)
        self.output_edit.setReadOnly(True)
        self.output_edit.setText(str(self.state.settings.output_dir))
        row.addWidget(self.output_edit, 1)
        self.change_folder_button = PushButton(FIF.FOLDER, "", card)
        self._button(self.change_folder_button, "Изменить папку…")
        self.change_folder_button.clicked.connect(self._browse_output)
        row.addWidget(self.change_folder_button)
        self.open_folder_button = TransparentPushButton("", card)
        self._button(self.open_folder_button, "Открыть в проводнике")
        self.open_folder_button.clicked.connect(
            lambda: self._open_folder(self.state.settings.output_dir)
        )
        row.addWidget(self.open_folder_button)
        card.add_layout(row)
        hint = self._label(
            card,
            "Сюда сохраняются все сгенерированные фото и видео.",
            muted=True,
            width=0,
        )
        card.add(hint)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._label(card, "Автосохранение в медиатеку"))
        self.autosave_switch = self._switch(card)
        self.autosave_switch.setChecked(self.state.settings.autosave_results)
        self.autosave_switch.checkedChanged.connect(self._autosave_changed)
        row.addWidget(self.autosave_switch)
        row.addStretch(1)
        card.add_layout(row)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._label(card, "Показывать качество и цену в списке моделей"))
        self.meta_switch = self._switch(card)
        self.meta_switch.setChecked(self.state.settings.show_model_meta)
        self.meta_switch.checkedChanged.connect(self.state.apply_model_meta)
        row.addWidget(self.meta_switch)
        row.addStretch(1)
        card.add_layout(row)
        column.addWidget(card)

    def _browse_output(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, tr("Папка результатов"), str(self.state.settings.output_dir)
        )
        if not folder:
            return
        self.state.settings.output_dir = folder
        self.state.settings.ensure_directories()
        self.output_edit.setText(str(self.state.settings.output_dir))
        self._notify(tr("Папка результатов"), str(self.state.settings.output_dir))
        self._update_storage()

    def _autosave_changed(self, checked: bool) -> None:
        self.state.settings.autosave_results = bool(checked)
        message = (
            tr("Автосохранение включено")
            if checked
            else tr("Автосохранение выключено")
        )
        self.state.statusMessage.emit(message)

    # ------------------------------------------------------------------
    # System
    # ------------------------------------------------------------------
    def _build_system_card(self, host: QWidget, column: QVBoxLayout) -> None:
        card = self._card(host, "Система")
        self.shortcut_label = CaptionLabel("", card)
        self.shortcut_label.setObjectName("MutedText")
        self.shortcut_label.setWordWrap(True)
        self.shortcut_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        card.add(self.shortcut_label)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.shortcut_button = PushButton("", card)
        self._button(
            self.shortcut_button,
            "📌 Создать / Обновить ярлык с иконкой на Рабочем столе",
        )
        self._tooltip(
            self.shortcut_button,
            "Создаёт нативный ярлык с фирменной иконкой для текущей системы.",
        )
        self.shortcut_button.clicked.connect(self._create_shortcut)
        row.addWidget(self.shortcut_button)
        self.icon_button = PushButton(FIF.SYNC, "", card)
        self._button(self.icon_button, "Пересоздать иконки")
        self._tooltip(
            self.icon_button,
            "Заново отрисовать иконки приложения и обновить окно и панель задач.",
        )
        self.icon_button.clicked.connect(self._regenerate_icon)
        row.addWidget(self.icon_button)
        row.addStretch(1)
        card.add_layout(row)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.reset_design_button = TransparentPushButton("", card)
        self._button(self.reset_design_button, "Сбросить дизайн по умолчанию")
        self.reset_design_button.clicked.connect(self._reset_design)
        row.addWidget(self.reset_design_button)
        self.reset_ui_button = TransparentPushButton("", card)
        self._button(self.reset_ui_button, "Сбросить настройки интерфейса")
        self.reset_ui_button.clicked.connect(self._reset_ui)
        row.addWidget(self.reset_ui_button)
        row.addStretch(1)
        card.add_layout(row)
        column.addWidget(card)

    # ------------------------------------------------------------------
    # Catalog
    # ------------------------------------------------------------------
    def _build_catalog_card(self, host: QWidget, column: QVBoxLayout) -> None:
        card = self._card(host, "Каталог моделей")
        self.catalog_label = CaptionLabel("", card)
        self.catalog_label.setObjectName("MutedText")
        self.catalog_label.setWordWrap(True)
        card.add(self.catalog_label)
        self.endpoint_label = CaptionLabel("", card)
        self.endpoint_label.setObjectName("MutedText")
        self.endpoint_label.setWordWrap(True)
        self.endpoint_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        card.add(self.endpoint_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.refresh_catalog_button = PushButton(FIF.SYNC, "", card)
        self._button(self.refresh_catalog_button, "Обновить каталог")
        self.refresh_catalog_button.clicked.connect(
            lambda: self.state.refresh_models(force=True)
        )
        buttons.addWidget(self.refresh_catalog_button)
        self.clear_cache_button = PushButton(FIF.DELETE, "", card)
        self._button(self.clear_cache_button, "Очистить кэш моделей")
        self.clear_cache_button.clicked.connect(self._clear_model_cache)
        buttons.addWidget(self.clear_cache_button)
        self.ping_button = PushButton("", card)
        self._button(self.ping_button, "Проверить подключение")
        self.ping_button.clicked.connect(self._ping)
        buttons.addWidget(self.ping_button)
        buttons.addStretch(1)
        card.add_layout(buttons)
        column.addWidget(card)

    # ------------------------------------------------------------------
    # Studio defaults
    # ------------------------------------------------------------------
    def _build_studio_card(self, host: QWidget, column: QVBoxLayout) -> None:
        card = self._card(host, "Параметры студии")
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._label(card, "Кадров по умолчанию"))
        self.count_spin = NumberSpinBox(card)
        self.count_spin.setRange(1, 4)
        self.count_spin.setValue(self.state.settings.default_image_count)
        self.count_spin.setFixedWidth(100)
        self.count_spin.valueChanged.connect(self._count_changed)
        row.addWidget(self.count_spin)
        row.addStretch(1)
        card.add_layout(row)

        row = QHBoxLayout()
        row.setSpacing(10)
        row.addWidget(self._label(card, "История промптов"))
        self.prompt_switch = self._switch(card)
        self.prompt_switch.setChecked(self.state.settings.save_prompt_history)
        self.prompt_switch.checkedChanged.connect(self._prompt_history_changed)
        row.addWidget(self.prompt_switch)
        hint = self._label(
            card,
            "Промпт сохраняется вместе с каждым результатом в медиатеке.",
            muted=True,
            width=0,
        )
        row.addWidget(hint, 1)
        card.add_layout(row)
        column.addWidget(card)

    # ------------------------------------------------------------------
    # Storage
    # ------------------------------------------------------------------
    def _build_storage_card(self, host: QWidget, column: QVBoxLayout) -> None:
        card = self._card(host, "Хранилище")
        self.storage_label = CaptionLabel("", card)
        self.storage_label.setObjectName("MutedText")
        self.storage_label.setWordWrap(True)
        card.add(self.storage_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.open_gallery_button = PushButton(FIF.ALBUM, "", card)
        self._button(self.open_gallery_button, "Открыть папку медиатеки")
        self.open_gallery_button.clicked.connect(
            lambda: self._open_folder(self.state.settings.output_dir)
        )
        buttons.addWidget(self.open_gallery_button)
        self.refresh_storage_button = PushButton("", card)
        self._button(self.refresh_storage_button, "Обновить статистику")
        self.refresh_storage_button.clicked.connect(self._update_storage)
        buttons.addWidget(self.refresh_storage_button)
        buttons.addStretch(1)
        card.add_layout(buttons)
        column.addWidget(card)

    # ------------------------------------------------------------------
    # About
    # ------------------------------------------------------------------
    def _build_about_card(self, host: QWidget, column: QVBoxLayout) -> None:
        card = self._card(host, "О приложении")
        self.about_label = CaptionLabel("", card)
        self.about_label.setObjectName("MutedText")
        self.about_label.setWordWrap(True)
        self.about_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        card.add(self.about_label)
        self.shortcuts_label = self._label(
            card,
            "Горячие клавиши: Ctrl+1…5 — разделы · Ctrl+Enter — генерация · Ctrl+F — поиск в медиатеке · Esc — отмена.",
            muted=True,
            width=0,
        )
        card.add(self.shortcuts_label)
        column.addWidget(card)

    # ------------------------------------------------------------------
    # Appearance handlers
    # ------------------------------------------------------------------
    def _sync_theme(self) -> None:
        self.theme_combo.blockSignals(True)
        index = self.theme_combo.findData(self.state.settings.theme)
        self.theme_combo.setCurrentIndex(index if index >= 0 else 0)
        self.theme_combo.blockSignals(False)

    def _sync_appearance(self) -> None:
        self.glass_slider.blockSignals(True)
        self.glass_slider.setValue(self.state.settings.glass_strength)
        self.glass_value.setText(f"{self.state.settings.glass_strength}%")
        self.glass_slider.blockSignals(False)
        self._sync_swatches()
        self.animations_switch.blockSignals(True)
        self.animations_switch.setChecked(self.state.settings.animations_enabled)
        self.animations_switch.blockSignals(False)
        self.meta_switch.blockSignals(True)
        self.meta_switch.setChecked(self.state.settings.show_model_meta)
        self.meta_switch.blockSignals(False)
        self.autosave_switch.blockSignals(True)
        self.autosave_switch.setChecked(self.state.settings.autosave_results)
        self.autosave_switch.blockSignals(False)

    def _theme_changed(self) -> None:
        value = str(self.theme_combo.currentData() or "auto")
        self.state.apply_theme(value)

    def _radius_changed(self) -> None:
        value = int(self.radius_combo.currentData() or 8)
        self.state.apply_corner_radius(value)

    def _density_changed(self) -> None:
        value = str(self.density_combo.currentData() or "comfortable")
        self.state.apply_density(value)

    # ------------------------------------------------------------------
    # Defaults
    # ------------------------------------------------------------------
    def _count_changed(self, value: int) -> None:
        self.state.settings.default_image_count = int(value)

    def _prompt_history_changed(self, checked: bool) -> None:
        self.state.settings.save_prompt_history = bool(checked)

    # ------------------------------------------------------------------
    # Catalog actions
    # ------------------------------------------------------------------
    def _update_stats(self) -> None:
        credential = self.state.active_credential
        models = self.state.models
        images = sum(1 for model in models if model.is_image)
        videos = sum(1 for model in models if model.is_video)
        texts = sum(1 for model in models if model.is_text)
        if credential is None:
            self.catalog_label.setText(
                tr("Ключ не выбран. Добавьте его на странице «Ключи».")
            )
            self.endpoint_label.setText("")
        else:
            meta = self.state.cached_meta(credential.id)
            updated = str(meta.get("fetched_at", "") or "")
            self.catalog_label.setText(
                tr("Каталог: {} моделей (фото {}, видео {})").format(
                    len(models), images, videos
                )
                + f" · {tr('текст')} {texts}"
                + (f" · {updated[:19].replace('T', ' ')}" if updated else "")
            )
            self.endpoint_label.setText(
                f"Base URL: {credential.base_url or tr('Base URL не определён')} · "
                f"{credential.masked_key}"
            )
        self.about_label.setText(
            f"{APP_NAME} · {tr('Версия {}').format(VERSION)}\n"
            f"Python {platform.python_version()} · PySide6 {_version('PySide6')} · "
            f"QFluentWidgets {_version('qfluentwidgets')}\n"
            f"{platform_utils.platform_label()} · "
            f"{platform_utils.architecture()} · {platform_utils.session_type()}\n"
            f"{tr('Хранилище')}: {platform_utils.media_backend_name()}"
        )

    def _clear_model_cache(self) -> None:
        removed = self.state.clear_model_cache()
        self._notify(
            tr("Кэш очищен"),
            f"{removed}",
        )
        self._update_stats()

    def _ping(self) -> None:
        worker = self.state.ping_credential()
        if worker is None:
            self._notify(tr("Нет ключа"), "", error=True)
            return
        worker.succeeded.connect(
            lambda result: self._notify(
                tr("Подключение работает")
                if result.get("ok")
                else tr("Подключение не удалось"),
                f"{result.get('endpoint', '')} · "
                f"{float(result.get('latency', 0) or 0):.0f} ms · "
                f"{result.get('message', '')}",
                error=not bool(result.get("ok")),
            )
        )
        worker.failed.connect(
            lambda message: self._notify(tr("Проверка не удалась"), message, error=True)
        )

    # ------------------------------------------------------------------
    # Storage
    # ------------------------------------------------------------------
    def _update_storage(self) -> None:
        try:
            counts = self.state.database.media_counts()
        except Exception:
            counts = {"image": 0, "video": 0, "all": 0}
        try:
            db_size = self.state.settings.database_path.stat().st_size
        except OSError:
            db_size = 0
        self.storage_label.setText(
            f"{tr('{} файлов').format(counts.get('all', 0))} · "
            f"{tr('Фото')} {counts.get('image', 0)} · "
            f"{tr('Видео')} {counts.get('video', 0)} · history.db: {format_bytes(db_size)}"
        )

    # ------------------------------------------------------------------
    # Reset / open
    # ------------------------------------------------------------------
    def _reset_design(self) -> None:
        self.state.reset_design()
        self._sync_theme()
        self._sync_appearance()
        self._notify(tr("Сбросить дизайн по умолчанию"), tr("Готово"))

    def _reset_ui(self) -> None:
        self.state.settings.reset_ui_settings()
        self.state.settings.mica_enabled = True
        self.state.apply_theme("auto")
        self.state.apply_accent("")
        self.state.apply_density("comfortable")
        self.state.apply_corner_radius(8)
        self.state.apply_animations(True)
        self.state.apply_model_meta(True)
        self._sync_theme()
        self._sync_appearance()
        self.count_spin.setValue(self.state.settings.default_image_count)
        self._notify(tr("Настройки"), tr("Готово"))

    # ------------------------------------------------------------------
    # Native desktop integration
    # ------------------------------------------------------------------
    def _update_shortcut_state(self) -> None:
        try:
            path = shortcut_path()
            found = tr("найден") if path.exists() else tr("не найден")
            self.shortcut_label.setText(
                f"«{shortcut_display_name()}»: {found}\n{path}"
            )
        except Exception as exc:
            self.shortcut_label.setText(str(exc))

    def _create_shortcut(self) -> None:
        try:
            self._shortcut_signals = create_shortcut_async(
                self._on_shortcut_finished, force=True
            )
        except Exception as exc:
            self._notify(tr("Не удалось создать ярлык"), str(exc), error=True)

    def _on_shortcut_finished(self, result) -> None:
        if result.ok:
            title = tr("Ярлык создан") if result.created else tr("Ярлык уже готов")
            self._notify(title, str(result.path))
        else:
            self._notify(tr("Не удалось создать ярлык"), result.error, error=True)
        self._update_shortcut_state()

    def _regenerate_icon(self) -> None:
        try:
            ensure_icon_assets(force=True)
            icon = qicon(refresh=True)
            window = self.window()
            if window is not None:
                window.setWindowIcon(icon)
            application = QApplication.instance()
            if isinstance(application, QApplication):
                application.setWindowIcon(icon)
            self._notify(tr("Иконки обновлены"), "")
        except Exception as exc:
            self._notify(tr("Не удалось обновить иконку"), str(exc), error=True)

    # ------------------------------------------------------------------
    # Localization
    # ------------------------------------------------------------------
    def retranslate_ui(self) -> None:
        self.page_title.title.setText(tr("Настройки"))
        self.page_title.subtitle.setText(
            tr("Внешний вид, папки, каталог моделей и состояние приложения.")
        )
        for label, key in self._texts:
            label.setText(tr(key))
        for button, key in self._buttons:
            button.setText(tr(key))
        for widget, key in self._tooltips:
            widget.setToolTip(tr(key))
        for card, key in self._card_titles:
            card.set_title(tr(key))

        for index, (key, _value) in enumerate(THEMES):
            self.theme_combo.setItemText(index, tr(key))
        for index, (key, _value) in enumerate(RADII):
            self.radius_combo.setItemText(index, tr(key))
        for index, (key, _value) in enumerate(DENSITIES):
            self.density_combo.setItemText(index, tr(key))
        index = self.language_combo.findData(self.state.settings.language)
        if index >= 0 and index != self.language_combo.currentIndex():
            self.language_combo.blockSignals(True)
            self.language_combo.setCurrentIndex(index)
            self.language_combo.blockSignals(False)
        for switch in self._switches:
            switch.setOnText(tr("Вкл"))
            switch.setOffText(tr("Выкл"))
        self._update_stats()
        self._update_storage()
        self._update_shortcut_state()

    # ------------------------------------------------------------------
    # Notifications and helpers
    # ------------------------------------------------------------------
    def _open_folder(self, path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        platform_utils.open_path(path)

    def _notify(self, title: str, content: str, error: bool = False) -> None:
        factory = InfoBar.error if error else InfoBar.success
        factory(
            title=title,
            content=ellipsize(content, 220),
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            duration=4400,
            position=InfoBarPosition.TOP_RIGHT,
            parent=self.window(),
        )
