"""Video Studio page."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from qfluentwidgets import (
    CaptionLabel,
    ComboBox,
    FluentIcon as FIF,
    InfoBar,
    InfoBarPosition,
    PrimaryPushButton,
    ProgressBar,
    SmoothScrollArea,
    TextEdit,
    TransparentPushButton,
    TransparentToolButton,
)

from core.universal_client import GenerationResult
from core.i18n import tr
from core.workers import GenerationWorker, PromptEnhanceWorker
from ui.app_state import AppState
from ui.widgets import (
    DropArea,
    ModelPicker,
    PageTitle,
    PanelCard,
    ParameterPanel,
    ellipsize,
    make_scroll_transparent,
    VideoPlayerWidget,
)


class VideoStudioPage(QWidget):
    def __init__(self, state: AppState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("videoPage")
        self.state = state
        self._worker: GenerationWorker | None = None
        self._enhance_worker: PromptEnhanceWorker | None = None
        self._last_result: GenerationResult | None = None
        self._busy = False
        self._session_videos: list[str] = []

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
                tr("Видеостудия"),
                tr(
                    "Text-to-video и image-to-video модели шлюза, включая first/last frame."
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
        self.picker = ModelPicker("video", model_card)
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
            tr("Опишите движение, действие, камеру, свет и ритм сцены…")
        )
        self.prompt.setFixedHeight(124)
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
            tr("Нежелательные объекты, деформации, мерцание, водяные знаки…")
        )
        self.negative.setFixedHeight(60)
        prompt_card.add(self.negative)
        self.controls.addWidget(prompt_card)

        frames_card = PanelCard(tr("Опорные кадры"), container)
        frames_hint = CaptionLabel(
            tr("Первый кадр задаёт старт сцены, последний — финальную композицию."),
            frames_card,
        )
        frames_hint.setObjectName("MutedText")
        frames_hint.setWordWrap(True)
        frames_card.add(frames_hint)
        first_label = CaptionLabel(tr("Первый кадр"), frames_card)
        first_label.setObjectName("MutedText")
        frames_card.add(first_label)
        self.first_frame = DropArea(
            "Первый кадр",
            "PNG, JPG, WEBP · первый кадр видео",
            150,
            frames_card,
        )
        frames_card.add(self.first_frame)
        last_label = CaptionLabel(tr("Последний кадр"), frames_card)
        last_label.setObjectName("MutedText")
        frames_card.add(last_label)
        self.last_frame = DropArea(
            "Последний кадр",
            "Финальная композиция сцены",
            140,
            frames_card,
        )
        frames_card.add(self.last_frame)
        self.controls.addWidget(frames_card)
        self.frames_card = frames_card
        self.frames_hint = frames_hint
        self.first_label = first_label
        self.last_label = last_label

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
        self.cancel_button = TransparentPushButton(tr("Отменить"), self)
        self.cancel_button.setVisible(False)
        self.cancel_button.clicked.connect(self._cancel)
        action_row.addWidget(self.cancel_button)
        action_row.addStretch(1)
        self.generate_button = PrimaryPushButton(
            FIF.VIDEO, tr("Сгенерировать видео"), self
        )
        self.generate_button.setMinimumHeight(38)
        self.generate_button.clicked.connect(self._generate)
        action_row.addWidget(self.generate_button)
        left.addLayout(action_row)
        root.addLayout(left)

        # --------------------------------------------------------------
        # Right player
        # --------------------------------------------------------------
        right = QVBoxLayout()
        right.setSpacing(10)
        player_card = PanelCard(tr("Просмотр"), self)
        self.player_card = player_card
        self.player = VideoPlayerWidget(state.settings.output_dir, player_card)
        self.player.playerError.connect(
            lambda message: self._notify(tr("Видео"), message, error=True)
        )
        self.player.snapshotSaved.connect(
            lambda path: self._notify(tr("Кадр сохранён"), path)
        )
        self.player.downloadSaved.connect(
            lambda path: self._notify(tr("Видео скачано"), path)
        )
        player_card.add(self.player, 1)
        right.addWidget(player_card, 1)

        session_row = QHBoxLayout()
        session_row.setSpacing(8)
        session_label = CaptionLabel(tr("Результаты сессии"), self)
        session_label.setObjectName("MutedText")
        session_row.addWidget(session_label)
        self.session_label = session_label
        self.history_combo = ComboBox(self)
        self.history_combo.setMinimumWidth(300)
        self.history_combo.setVisible(False)
        self.history_combo.activated.connect(self._history_selected)
        session_row.addWidget(self.history_combo, 1)
        self.open_folder_button = TransparentToolButton(FIF.FOLDER, self)
        self.open_folder_button.setToolTip(tr("Открыть папку результатов"))
        self.open_folder_button.clicked.connect(self._open_output_folder)
        session_row.addWidget(self.open_folder_button)
        right.addLayout(session_row)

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
        self._refresh_models()

    # ------------------------------------------------------------------
    # Model handling
    # ------------------------------------------------------------------
    def _refresh_models(self) -> None:
        models = self.state.models
        self.picker.set_models(models)
        saved = self.state.settings.last_model_video
        if saved:
            self.picker.select_model(saved)
        if not self.picker.current_model():
            hint = (
                "Нет video-моделей"
                if models
                else "Каталог пуст · проверьте ключ и Base URL"
            )
            self.picker.set_empty_text(hint)
        self.enhance_button.setEnabled(self.state.best_text_model() is not None)
        self._on_model_selected(self.picker.current_model())

    def _on_model_selected(self, model: Any) -> None:
        if model is None:
            self.parameters.set_specs([])
            self.first_frame.set_supported(False, "Сначала выберите модель")
            self.last_frame.set_supported(False, "Сначала выберите модель")
            return
        self.parameters.set_specs(list(model.parameters))
        self.first_frame.set_supported(
            bool(model.supports_reference),
            "Модель не принимает опорный кадр",
        )
        self.last_frame.set_supported(
            bool(model.supports_last_frame),
            "Модель не поддерживает последний кадр",
        )
        self.state.settings.last_model_video = model.id

    def set_first_frame(self, path: str) -> None:
        model = self.picker.current_model()
        if model is not None and not model.supports_reference:
            self._notify(
                tr("Модель без опорного кадра"),
                tr("{} не принимает first frame. Выберите image-to-video модель.").format(
                    model.name
                ),
                error=True,
            )
            return
        self.first_frame.set_image(path)
        self._notify(
            tr("Кадр передан"),
            tr("First frame: {}. Опишите движение и запустите генерацию.").format(
                Path(path).name
            ),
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
                tr("В каталоге нет chat-модели для улучшения промпта."),
                error=True,
            )
            return
        if not prompt:
            self._notify(
                tr("Пустой промпт"), tr("Сначала опишите сцену."), error=True
            )
            return
        worker = PromptEnhanceWorker(
            credential,
            text_model,
            prompt,
            "video",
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
            tr("Промпт улучшен"), tr("Добавлены движение камеры и ритм сцены.")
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
                tr("Нет модели"), tr("Выберите video-модель в каталоге."), error=True
            )
            return
        prompt = self.prompt.toPlainText().strip()
        if not prompt:
            self._notify(
                tr("Пустой промпт"), tr("Опишите сцену и движение."), error=True
            )
            return
        if not credential.has_endpoint:
            self._notify(
                tr("Нет Base URL"),
                tr("У активного ключа не определён адрес шлюза."),
                error=True,
            )
            return
        first = self.first_frame.path or None
        last = self.last_frame.path or None
        if first and not model.supports_reference:
            self._notify(
                tr("Модель без first frame"),
                tr("Очистите опорный кадр."),
                error=True,
            )
            return
        if last and not model.supports_last_frame:
            self._notify(
                tr("Модель без last frame"),
                tr("Очистите последний кадр."),
                error=True,
            )
            return
        worker = GenerationWorker(
            credential=credential,
            model=model,
            prompt=prompt,
            negative_prompt=self.negative.toPlainText().strip(),
            params=self.parameters.values(),
            count=1,
            reference_path=first,
            last_frame_path=last,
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
        self.status.setText(tr("Запуск рендера…"))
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
            self._on_failed(tr("Провайдер не вернул видеофайл."))
            return
        path = paths[0]
        self.player.set_video(path, autoplay=True)
        if path not in self._session_videos:
            self._session_videos.insert(0, path)
        self._rebuild_history()
        output = result.outputs[0]
        details = [result.model_name]
        if output.width and output.height:
            details.append(f"{output.width}×{output.height}")
        if output.duration:
            details.append(f"{output.duration:.1f} " + tr("с"))
        details.append(f"{result.elapsed:.1f} " + tr("с рендера"))
        if result.seed:
            details.append(f"seed {result.seed}")
        self.meta.setText(" · ".join(details))
        self.status.setText(tr("Готово · воспроизведение зациклено"))
        self.state.mediaChanged.emit()
        self._notify(
            tr("Видео готово"),
            f"{Path(path).name} · {ellipsize(result.model_name, 40)}",
        )

    def _on_failed(self, message: str) -> None:
        if self._worker is not None and self._worker.cancelled:
            self.status.setText(tr("Отменено"))
            self.progress.setVisible(False)
            InfoBar.info(
                title=tr("Генерация отменена"),
                content=tr("Задача остановлена, файл не сохранён."),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                duration=3600,
                position=InfoBarPosition.TOP_RIGHT,
                parent=self.window(),
            )
            return
        self.status.setText(tr("Ошибка рендера"))
        self.progress.setVisible(False)
        self._notify(tr("Генерация видео не удалась"), message, error=True)

    def _on_finished(self) -> None:
        self._worker = None
        self._set_busy(False)
        self.progress.setVisible(False)

    # ------------------------------------------------------------------
    # Session history
    # ------------------------------------------------------------------
    def _rebuild_history(self) -> None:
        self.history_combo.blockSignals(True)
        self.history_combo.clear()
        for index, path in enumerate(self._session_videos):
            self.history_combo.addItem(
                f"{Path(path).name}", userData=path
            )
        if self._session_videos:
            self.history_combo.setCurrentIndex(0)
        self.history_combo.blockSignals(False)
        self.history_combo.setVisible(len(self._session_videos) > 1)

    def _history_selected(self, index: int) -> None:
        path = self.history_combo.itemData(index)
        if path:
            self.player.set_video(path, autoplay=True)

    def _open_output_folder(self) -> None:
        from core import platform_utils

        folder = self.state.settings.output_dir
        folder.mkdir(parents=True, exist_ok=True)
        platform_utils.open_path(folder)

    # ------------------------------------------------------------------
    # Localization
    # ------------------------------------------------------------------
    def retranslate_ui(self) -> None:
        self.page_title.title.setText(tr("Видеостудия"))
        self.page_title.subtitle.setText(
            tr(
                "Text-to-video и image-to-video модели шлюза, включая first/last frame."
            )
        )
        self.model_card.set_title(tr("Модель"))
        self.prompt_card.set_title(tr("Промпт"))
        self.frames_card.set_title(tr("Опорные кадры"))
        self.params_card.set_title(tr("Параметры"))
        self.player_card.set_title(tr("Просмотр"))
        self.refresh_button.setToolTip(tr("Обновить каталог моделей"))
        self.enhance_button.setText(tr("AI-улучшить"))
        self.enhance_button.setToolTip(
            tr("Переписать промпт с помощью текстовой LLM из каталога")
        )
        self.prompt.setPlaceholderText(
            tr("Опишите движение, действие, камеру, свет и ритм сцены…")
        )
        self.negative.setPlaceholderText(
            tr("Нежелательные объекты, деформации, мерцание, водяные знаки…")
        )
        self.negative_label.setText(tr("Исключить из кадра"))
        self.frames_hint.setText(
            tr("Первый кадр задаёт старт сцены, последний — финальную композицию.")
        )
        self.first_label.setText(tr("Первый кадр"))
        self.last_label.setText(tr("Последний кадр"))
        self.first_frame.placeholder = "Первый кадр"
        self.first_frame.hint = "PNG, JPG, WEBP · первый кадр видео"
        self.first_frame.update()
        self.last_frame.placeholder = "Последний кадр"
        self.last_frame.hint = "Финальная композиция сцены"
        self.last_frame.update()
        self.cancel_button.setText(tr("Отменить"))
        self.generate_button.setText(tr("Сгенерировать видео"))
        self.session_label.setText(tr("Результаты сессии"))
        self.open_folder_button.setToolTip(tr("Открыть папку результатов"))
        if not self._busy:
            self.status.setText(tr("Готово к работе"))
        self._update_prompt_count()
        self.picker.retranslate_ui()
        self.parameters.retranslate_ui()
        self.player.retranslate_ui()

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
