"""Photo Studio page."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from qfluentwidgets import (
    CaptionLabel,
    FluentIcon as FIF,
    InfoBar,
    InfoBarPosition,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    SmoothScrollArea,
    TextEdit,
    TransparentPushButton,
    TransparentToolButton,
)

from core.i18n import tr
from core.workers import GenerationWorker, PromptEnhanceWorker
from core.universal_client import GenerationResult
from ui.app_state import AppState
from ui.widgets import (
    DropArea,
    ImageCanvas,
    ModelPicker,
    NumberSpinBox,
    PageTitle,
    PanelCard,
    ParameterPanel,
    VariantList,
    ellipsize,
    make_scroll_transparent,
)


class PhotoStudioPage(QWidget):
    sendToVideo = Signal(str)

    def __init__(self, state: AppState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("photoPage")
        self.state = state
        self._worker: GenerationWorker | None = None
        self._enhance_worker: PromptEnhanceWorker | None = None
        self._last_result: GenerationResult | None = None
        self._busy = False

        root = QHBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 20)
        root.setSpacing(18)

        # --------------------------------------------------------------
        # Left controls
        # --------------------------------------------------------------
        left = QVBoxLayout()
        left.setSpacing(10)
        self.scroll = SmoothScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFixedWidth(432)
        container = QWidget()
        container.setObjectName("PageRoot")
        self.controls = QVBoxLayout(container)
        self.controls.setContentsMargins(0, 0, 8, 0)
        self.controls.setSpacing(12)

        self.controls.addWidget(
            PageTitle(
                tr("Фотостудия"),
                tr(
                    "Все доступные image-модели вашего шлюза. Параметры строятся автоматически."
                ),
            )
        )
        self.page_title = self.controls.itemAt(self.controls.count() - 1).widget()

        model_card = PanelCard(tr("Модель"), container)
        refresh_button = TransparentToolButton(FIF.SYNC, model_card)
        refresh_button.setToolTip(tr("Обновить каталог моделей"))
        refresh_button.clicked.connect(lambda: self.state.refresh_models(force=True))
        model_card.add_action(refresh_button)
        self.model_card = model_card
        self.refresh_button = refresh_button
        self.picker = ModelPicker("image", model_card)
        model_card.add(self.picker)
        self.controls.addWidget(model_card)

        prompt_card = PanelCard(tr("Промпт"), container)
        self.prompt_card = prompt_card
        self.enhance_button = TransparentPushButton(
            FIF.EDIT, tr("AI-улучшить"), prompt_card
        )
        self.enhance_button.setToolTip(
            tr("Переписать промпт с помощью текстовой LLM из каталога")
        )
        self.enhance_button.clicked.connect(self._enhance_prompt)
        prompt_card.add_action(self.enhance_button)
        self.prompt = TextEdit(prompt_card)
        self.prompt.setPlaceholderText(
            tr("Опишите кадр: субъект, действие, окружение, свет, объектив, настроение…")
        )
        self.prompt.setFixedHeight(118)
        self.prompt.textChanged.connect(self._update_prompt_count)
        prompt_card.add(self.prompt)
        self.prompt_count = CaptionLabel(tr("{} символов").format(0), prompt_card)
        self.prompt_count.setObjectName("MutedText")
        prompt_card.add(self.prompt_count)
        negative_label = CaptionLabel(tr("Исключить из кадра"), prompt_card)
        negative_label.setObjectName("MutedText")
        prompt_card.add(negative_label)
        self.negative_label = negative_label
        self.negative = TextEdit(prompt_card)
        self.negative.setPlaceholderText(
            tr(
                "Что не должно попасть в изображение: артефакты, лишние объекты, водяные знаки…"
            )
        )
        self.negative.setFixedHeight(62)
        prompt_card.add(self.negative)
        self.controls.addWidget(prompt_card)

        reference_card = PanelCard(tr("Референс"), container)
        std_hint = CaptionLabel(
            tr("Опорное изображение для edit / image-to-image моделей."), reference_card
        )
        std_hint.setObjectName("MutedText")
        std_hint.setWordWrap(True)
        reference_card.add(std_hint)
        self.reference = DropArea(
            "Перетащите референс",
            "Нажмите, чтобы выбрать изображение · Ctrl+V не требуется",
            154,
            reference_card,
        )
        reference_card.add(self.reference)
        self.controls.addWidget(reference_card)
        self.reference_card = reference_card
        self.reference_hint = std_hint

        params_card = PanelCard(tr("Параметры"), container)
        self.parameters = ParameterPanel(params_card)
        params_card.add(self.parameters)
        self.controls.addWidget(params_card)
        self.params_card = params_card
        self.controls.addStretch(1)

        self.scroll.setWidget(container)
        make_scroll_transparent(self.scroll)
        left.addWidget(self.scroll, 1)

        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        count_label = CaptionLabel(tr("Кадров"), self)
        count_label.setObjectName("MutedText")
        action_row.addWidget(count_label)
        self.count_label = count_label
        self.count = NumberSpinBox(self)
        self.count.setRange(1, 4)
        self.count.setValue(state.settings.default_image_count)
        self.count.setFixedWidth(100)
        action_row.addWidget(self.count)
        action_row.addStretch(1)
        self.cancel_button = TransparentPushButton(tr("Отменить"), self)
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self._cancel)
        action_row.addWidget(self.cancel_button)
        self.generate_button = PrimaryPushButton(
            FIF.PHOTO, tr("Сгенерировать фото"), self
        )
        self.generate_button.setMinimumHeight(38)
        self.generate_button.clicked.connect(self._generate)
        action_row.addWidget(self.generate_button)
        left.addLayout(action_row)
        root.addLayout(left)

        # --------------------------------------------------------------
        # Right preview
        # --------------------------------------------------------------
        right = QVBoxLayout()
        right.setSpacing(10)
        preview_card = PanelCard(tr("Результат"), self)
        self.preview_card = preview_card

        self.fit_button = TransparentToolButton(FIF.FIT_PAGE, preview_card)
        self.fit_button.setToolTip(tr("Вписать в окно"))
        self.fit_button.clicked.connect(lambda: self.canvas.fit_to_view())
        preview_card.add_action(self.fit_button)

        self.actual_button = TransparentToolButton(FIF.ZOOM, preview_card)
        self.actual_button.setToolTip(tr("Масштаб 100%"))
        self.actual_button.clicked.connect(lambda: self.canvas.reset_zoom())
        preview_card.add_action(self.actual_button)

        self.grid_button = TransparentToolButton(FIF.TILES, preview_card)
        self.grid_button.setToolTip(tr("Сетка композиции"))
        self.grid_button.setCheckable(True)
        self.grid_button.toggled.connect(self.canvas_grid)
        preview_card.add_action(self.grid_button)

        self.save_button = PushButton(FIF.SAVE_AS, tr("Сохранить как"), preview_card)
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self._save_as)
        preview_card.add_action(self.save_button)

        self.send_button = PushButton(FIF.VIDEO, tr("В видео"), preview_card)
        self.send_button.setToolTip(
            tr("Передать выбранный кадр в Видеостудию как first frame")
        )
        self.send_button.setEnabled(False)
        self.send_button.clicked.connect(self._send_to_video)
        preview_card.add_action(self.send_button)

        self.canvas = ImageCanvas(preview_card)
        preview_card.add(self.canvas, 1)

        self.variants = VariantList(preview_card)
        self.variants.setVisible(False)
        self.variants.currentRowChanged.connect(self._variant_changed)
        preview_card.add(self.variants)
        right.addWidget(preview_card, 1)

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.status = CaptionLabel(tr("Готово к работе"), self)
        self.status.setObjectName("MutedText")
        status_row.addWidget(self.status, 1)
        self.meta = CaptionLabel("", self)
        self.meta.setObjectName("MutedText")
        status_row.addWidget(self.meta)
        right.addLayout(status_row)

        self.progress = ProgressBar(self)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        right.addWidget(self.progress)
        root.addLayout(right, 1)

        shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(self._generate)

        state.modelsChanged.connect(self._refresh_models)
        state.activeCredentialChanged.connect(lambda _credential: self._refresh_models())
        self.picker.modelSelected.connect(self._on_model_selected)
        self.reference.fileSelected.connect(lambda _path: self._update_reference_support())
        self._refresh_models()

    # ------------------------------------------------------------------
    # Model handling
    # ------------------------------------------------------------------
    def _refresh_models(self) -> None:
        models = self.state.models
        self.picker.set_models(models)
        saved = self.state.settings.last_model_photo
        if saved:
            self.picker.select_model(saved)
        if not self.picker.current_model():
            hint = (
                "Нет image-моделей"
                if models
                else "Каталог пуст · проверьте ключ и Base URL"
            )
            self.picker.set_empty_text(hint)
        self.enhance_button.setEnabled(self.state.best_text_model() is not None)
        self._on_model_selected(self.picker.current_model())

    def _on_model_selected(self, model: Any) -> None:
        if model is None:
            self.parameters.set_specs([])
            self.reference.set_supported(False, "Сначала выберите модель")
            return
        self.parameters.set_specs(list(model.parameters))
        self.reference.set_supported(
            bool(model.supports_reference),
            "Модель не принимает референсное изображение"
            if not model.supports_reference
            else "",
        )
        self.state.settings.last_model_photo = model.id

    def _update_reference_support(self) -> None:
        model = self.picker.current_model()
        if model is not None:
            self.reference.set_supported(
                bool(model.supports_reference),
                "Модель не принимает референсное изображение"
                if not model.supports_reference
                else "",
            )

    # ------------------------------------------------------------------
    # Prompt helpers
    # ------------------------------------------------------------------
    def _update_prompt_count(self) -> None:
        self.prompt_count.setText(
            tr("{} символов").format(len(self.prompt.toPlainText()))
        )

    def _enhance_prompt(self) -> None:
        if self._enhance_worker is not None and self._enhance_worker.isRunning():
            return
        text_model = self.state.best_text_model()
        credential = self.state.active_credential
        prompt = self.prompt.toPlainText().strip()
        if text_model is None or credential is None:
            self._notify(
                tr("Нет текстовой модели"),
                tr(
                    "В каталоге нет chat-модели. Выберите другой ключ или добавьте модель."
                ),
                error=True,
            )
            return
        if not prompt:
            self._notify(
                tr("Пустой промпт"), tr("Сначала опишите идею кадра."), error=True
            )
            return
        worker = PromptEnhanceWorker(
            credential,
            text_model,
            prompt,
            "image",
            self.state.settings.output_dir,
            self,
        )
        worker.succeeded.connect(self._on_enhanced)
        worker.failed.connect(
            lambda message: self._notify(
                tr("AI-улучшение не удалось"), message, error=True
            )
        )
        worker.finished.connect(self._on_enhance_finished)
        self._enhance_worker = worker
        self.enhance_button.setEnabled(False)
        self.enhance_button.setText(tr("Улучшаем…"))
        self.state.jobs.submit(worker)

    def _on_enhanced(self, text: str) -> None:
        self.prompt.setPlainText(text)
        self._notify(
            tr("Промпт улучшен"), tr("Текст заменён улучшенной версией.")
        )

    def _on_enhance_finished(self) -> None:
        self._enhance_worker = None
        self.enhance_button.setText(tr("AI-улучшить"))
        self.enhance_button.setEnabled(self.state.best_text_model() is not None)

    # ------------------------------------------------------------------
    # Generation
    # ------------------------------------------------------------------
    def _generate(self) -> None:
        if self._busy:
            return
        credential = self.state.active_credential
        model = self.picker.current_model()
        if credential is None:
            self._notify(
                tr("Нет ключа"),
                tr("Добавьте API-ключ на странице «Ключи»."),
                error=True,
            )
            return
        if model is None:
            self._notify(
                tr("Нет модели"), tr("Выберите image-модель в каталоге."), error=True
            )
            return
        prompt = self.prompt.toPlainText().strip()
        if not prompt:
            self._notify(
                tr("Пустой промпт"),
                tr("Опишите, что нужно сгенерировать."),
                error=True,
            )
            return
        if not credential.has_endpoint:
            self._notify(
                tr("Нет Base URL"),
                tr(
                    "У активного ключа не определён адрес шлюза. Укажите его вручную."
                ),
                error=True,
            )
            return
        params = self.parameters.values()
        reference = self.reference.path or None
        if reference and not model.supports_reference:
            self._notify(
                tr("Модель без референса"),
                tr("Уберите референс или выберите edit-модель."),
                error=True,
            )
            return
        self.state.settings.default_image_count = self.count.value()
        worker = GenerationWorker(
            credential=credential,
            model=model,
            prompt=prompt,
            negative_prompt=self.negative.toPlainText().strip(),
            params=params,
            count=self.count.value(),
            reference_path=reference,
            last_frame_path=None,
            output_dir=self.state.settings.output_dir,
            database=self.state.database,
            parent=self,
        )
        worker.progress.connect(self._on_progress)
        worker.succeeded.connect(self._on_success)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(self._on_finished)
        self._worker = worker
        self.state.jobs.submit(worker)
        self._set_busy(True)
        self.progress.setVisible(True)
        self.progress.setValue(2)
        self.status.setText(tr("Запуск генерации…"))
        self.meta.setText(model.name)

    def _cancel(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self.status.setText(tr("Отмена…"))

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.generate_button.setEnabled(not busy)
        self.cancel_button.setVisible(busy)
        self.enhance_button.setEnabled(
            not busy and self.state.best_text_model() is not None
        )

    def _on_progress(self, message: str, value: int) -> None:
        self.status.setText(message)
        self.progress.setValue(max(0, min(100, int(value))))

    def _on_success(self, result: GenerationResult) -> None:
        self._last_result = result
        paths = result.paths
        if not paths:
            self._on_failed(tr("Провайдер не вернул файлов."))
            return
        self.variants.load_images(paths)
        self.variants.setVisible(len(paths) > 1)
        self.canvas.set_image(paths[0])
        self.save_button.setEnabled(True)
        self.send_button.setEnabled(True)
        first = result.outputs[0]
        details = [result.model_name]
        if first.width and first.height:
            details.append(f"{first.width}×{first.height}")
        if first.duration:
            details.append(f"{first.duration:.1f} " + tr("с"))
        details.append(f"{result.elapsed:.1f} " + tr("с генерации"))
        if result.seed:
            details.append(f"seed {result.seed}")
        self.meta.setText(" · ".join(details))
        self.status.setText(tr("Готово"))
        self.state.mediaChanged.emit()
        self._notify(
            tr("Фото готово"),
            tr("{} файл(ов) сохранено в медиатеке · {}").format(
                len(paths), ellipsize(result.model_name, 40)
            ),
        )

    def _on_failed(self, message: str) -> None:
        if self._worker is not None and self._worker.cancelled:
            self.status.setText(tr("Отменено"))
            self.progress.setVisible(False)
            InfoBar.info(
                title=tr("Генерация отменена"),
                content=tr("Задача остановлена, файлы не сохранены."),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                duration=3600,
                position=InfoBarPosition.TOP_RIGHT,
                parent=self.window(),
            )
            return
        self.status.setText(tr("Ошибка генерации"))
        self.progress.setVisible(False)
        self._notify(tr("Генерация не удалась"), message, error=True)

    def _on_finished(self) -> None:
        self._worker = None
        self._set_busy(False)
        self.progress.setVisible(False)

    # ------------------------------------------------------------------
    # Preview actions
    # ------------------------------------------------------------------
    def canvas_grid(self, enabled: bool) -> None:
        self.canvas.set_grid(bool(enabled))
        self.grid_button.setToolTip(
            tr("Скрыть сетку композиции")
            if enabled
            else tr("Показать сетку композиции")
        )

    def _variant_changed(self, row: int) -> None:
        path = self.variants.selected_path()
        if path:
            self.canvas.set_image(path)

    def _current_path(self) -> str:
        path = self.variants.selected_path()
        if path:
            return path
        if self._last_result and self._last_result.paths:
            return self._last_result.paths[0]
        return ""

    def _save_as(self) -> None:
        source = self._current_path()
        if not source or not Path(source).exists():
            self._notify(
                tr("Нет файла"), tr("Сначала сгенерируйте изображение."), error=True
            )
            return
        suffix = Path(source).suffix.lower() or ".png"
        default = self.state.settings.output_dir / Path(source).name
        path, _ = QFileDialog.getSaveFileName(
            self,
            tr("Сохранить изображение"),
            str(default),
            tr("PNG (*.png);;JPEG (*.jpg);;WEBP (*.webp);;Все файлы (*.*)"),
        )
        if not path:
            return
        if not Path(path).suffix:
            path += suffix
        try:
            shutil.copy2(source, path)
        except OSError as exc:
            self._notify(tr("Не удалось сохранить"), str(exc), error=True)
            return
        self._notify(tr("Сохранено"), path)

    def _send_to_video(self) -> None:
        source = self._current_path()
        if not source:
            self._notify(
                tr("Нет кадра"), tr("Сначала сгенерируйте изображение."), error=True
            )
            return
        self.sendToVideo.emit(source)

    # ------------------------------------------------------------------
    # Localization
    # ------------------------------------------------------------------
    def retranslate_ui(self) -> None:
        self.page_title.title.setText(tr("Фотостудия"))
        self.page_title.subtitle.setText(
            tr(
                "Все доступные image-модели вашего шлюза. Параметры строятся автоматически."
            )
        )
        self.model_card.set_title(tr("Модель"))
        self.prompt_card.set_title(tr("Промпт"))
        self.reference_card.set_title(tr("Референс"))
        self.params_card.set_title(tr("Параметры"))
        self.preview_card.set_title(tr("Результат"))
        self.refresh_button.setToolTip(tr("Обновить каталог моделей"))
        self.enhance_button.setText(tr("AI-улучшить"))
        self.enhance_button.setToolTip(
            tr("Переписать промпт с помощью текстовой LLM из каталога")
        )
        self.prompt.setPlaceholderText(
            tr("Опишите кадр: субъект, действие, окружение, свет, объектив, настроение…")
        )
        self.negative.setPlaceholderText(
            tr(
                "Что не должно попасть в изображение: артефакты, лишние объекты, водяные знаки…"
            )
        )
        self.negative_label.setText(tr("Исключить из кадра"))
        self.reference_hint.setText(
            tr("Опорное изображение для edit / image-to-image моделей.")
        )
        self.reference.placeholder = "Перетащите референс"
        self.reference.hint = "Нажмите, чтобы выбрать изображение · Ctrl+V не требуется"
        self.reference.update()
        self.count_label.setText(tr("Кадров"))
        self.cancel_button.setText(tr("Отменить"))
        self.generate_button.setText(tr("Сгенерировать фото"))
        self.fit_button.setToolTip(tr("Вписать в окно"))
        self.actual_button.setToolTip(tr("Масштаб 100%"))
        self.grid_button.setToolTip(
            tr("Скрыть сетку композиции")
            if self.grid_button.isChecked()
            else tr("Показать сетку композиции")
        )
        self.save_button.setText(tr("Сохранить как"))
        self.send_button.setText(tr("В видео"))
        self.send_button.setToolTip(
            tr("Передать выбранный кадр в Видеостудию как first frame")
        )
        self.status.setText(tr("Готово к работе") if not self._busy else self.status.text())
        self._update_prompt_count()
        self.picker.retranslate_ui()
        self.parameters.retranslate_ui()
        self.canvas.update()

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
