"""Media library with a masonry grid and hover video playback."""

from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTextOption,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QVBoxLayout,
    QWidget,
)

from qfluentwidgets import (
    CaptionLabel,
    FluentIcon as FIF,
    InfoBar,
    InfoBarPosition,
    MessageBox,
    PushButton,
    SearchLineEdit,
    SegmentedWidget,
    SmoothScrollArea,
    StrongBodyLabel,
    SubtitleLabel,
    TextEdit,
    TransparentToolButton,
    isDarkTheme,
)

from core import platform_utils
from core.i18n import tr
from core.branding import APP_NAME
from ui.app_state import AppState
from ui.widgets import (
    ImageCanvas,
    MasonryWidget,
    PageTitle,
    PanelCard,
    VideoPlayerWidget,
    cover_pixmap,
    ellipsize,
    format_bytes,
    format_seconds,
    make_scroll_transparent,
)


class MediaTile(QWidget):
    clicked = Signal(int)
    doubleClicked = Signal(int)
    contextRequested = Signal(int, QPoint)
    hoverStarted = Signal(object)
    hoverEnded = Signal(object)

    def __init__(self, record: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.record = record
        self.media_id = int(record.get("id", 0))
        self.kind = str(record.get("kind", "image"))
        self._width = 260
        self._height = 200
        self._thumb: QPixmap | None = None
        self._frame: QImage | None = None
        self._hover = False
        self._missing = not Path(str(record.get("file_path", ""))).exists()
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(
            f"{ellipsize(str(record.get('prompt', '')), 160)}\n"
            f"{record.get('model_name', '')}\n{record.get('file_path', '')}"
        )
        self.set_tile_width(260)

    # ------------------------------------------------------------------
    # Geometry
    # ------------------------------------------------------------------
    def set_tile_width(self, width: int) -> None:
        width = max(160, int(width))
        if width == self._width and self._thumb is not None:
            return
        self._width = width
        self._height = self._compute_height(width)
        source_w = int(self.record.get("width", 0) or 0)
        source_h = int(self.record.get("height", 0) or 0)
        if self.kind == "image" and not self._missing:
            path = str(self.record.get("file_path", ""))
            self._thumb = cover_pixmap(path, width, self._height)
        elif source_w and source_h and self.kind == "video":
            self.setMinimumHeight(self._height)
        self.setFixedSize(self._width, self._height)
        self.updateGeometry()
        self.update()

    def _compute_height(self, width: int) -> int:
        width_source = int(self.record.get("width", 0) or 0)
        height_source = int(self.record.get("height", 0) or 0)
        if width_source > 0 and height_source > 0:
            ratio = height_source / width_source
        elif self.kind == "video":
            ratio = 9 / 16
        else:
            ratio = 0.78
        return max(150, min(380, int(width * ratio)))

    def tile_height(self) -> int:
        return self._height

    def sizeHint(self) -> QSize:
        return QSize(self._width, self._height)

    # ------------------------------------------------------------------
    # Frames and painting
    # ------------------------------------------------------------------
    def set_frame(self, image: QImage) -> None:
        if image.isNull():
            return
        self._frame = image
        self.update()

    def capture_frame(self, image: QImage) -> None:
        if not image.isNull():
            self._frame = image
            self.update()

    def _paint_source(self, painter: QPainter, path: QPainterPath) -> None:
        painter.save()
        painter.setClipPath(path)
        if self.kind == "video" and self._frame is not None and not self._frame.isNull():
            scaled = self._frame.scaled(
                self._width,
                self._height,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = max(0, (scaled.width() - self._width) // 2)
            y = max(0, (scaled.height() - self._height) // 2)
            painter.drawImage(0, 0, scaled.copy(x, y, self._width, self._height))
        elif self._thumb is not None and not self._thumb.isNull():
            painter.drawPixmap(0, 0, self._thumb)
        else:
            gradient = QLinearGradient(0, 0, self._width, self._height)
            gradient.setColorAt(0.0, QColor("#2b2440" if isDarkTheme() else "#e6e1ff"))
            gradient.setColorAt(1.0, QColor("#16151d" if isDarkTheme() else "#cfe7f5"))
            painter.fillRect(self.rect(), gradient)
            if self.kind == "video":
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(255, 255, 255, 220))
                center = self.rect().center()
                circle = QRectF(center.x() - 24, center.y() - 24, 48, 48)
                painter.drawEllipse(circle)
                painter.setBrush(QColor(30, 30, 40))
                triangle = QPainterPath()
                triangle.moveTo(center.x() - 7, center.y() - 12)
                triangle.lineTo(center.x() + 13, center.y())
                triangle.lineTo(center.x() - 7, center.y() + 12)
                triangle.closeSubpath()
                painter.drawPath(triangle)
            else:
                painter.setPen(QColor(255, 255, 255, 150))
                font = painter.font()
                font.setPointSize(11)
                font.setWeight(QFont.Weight.DemiBold)
                painter.setFont(font)
                painter.drawText(
                    self.rect(), Qt.AlignmentFlag.AlignCenter, tr("Изображение")
                )
        painter.restore()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        painter.fillPath(path, QColor(255, 255, 255, 12 if isDarkTheme() else 230))
        if self._missing:
            painter.fillPath(path, QColor(255, 90, 90, 28))
            painter.setPen(QColor("#ff8a8a"))
            painter.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter, tr("Файл не найден")
            )
        else:
            self._paint_source(painter, path)

        if self.kind == "video" or self.record.get("prompt"):
            gradient = QLinearGradient(0, self._height * 0.5, 0, self._height)
            gradient.setColorAt(0.0, QColor(0, 0, 0, 0))
            gradient.setColorAt(1.0, QColor(0, 0, 0, 205))
            painter.save()
            painter.setClipPath(path)
            painter.fillRect(self.rect(), gradient)
            painter.restore()

        # kind badge
        badge_text = tr("ФОТО") if self.kind == "image" else tr("ВИДЕО")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0, 120))
        badge_rect = QRectF(10, 10, 58, 22)
        painter.drawRoundedRect(badge_rect, 11, 11)
        painter.setPen(QColor(255, 255, 255, 235))
        badge_font = painter.font()
        badge_font.setPointSize(7)
        badge_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(badge_font)
        painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)

        # duration badge
        if self.kind == "video" and float(self.record.get("duration", 0) or 0) > 0:
            duration_text = format_seconds(float(self.record.get("duration", 0) or 0))
            painter.setBrush(QColor(0, 0, 0, 130))
            duration_rect = QRectF(self._width - 56, 10, 46, 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(duration_rect, 11, 11)
            painter.setPen(QColor(255, 255, 255, 235))
            painter.drawText(duration_rect, Qt.AlignmentFlag.AlignCenter, duration_text)

        # text overlay
        text_font = painter.font()
        text_font.setPointSize(9)
        text_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(text_font)
        painter.setPen(QColor(255, 255, 255, 242))
        prompt_metrics = painter.fontMetrics()
        prompt = prompt_metrics.elidedText(
            str(self.record.get("prompt", "") or tr("Без промпта")),
            Qt.TextElideMode.ElideRight,
            self._width - 24,
        )
        prompt_rect = QRectF(12, self._height - 52, self._width - 24, 22)
        painter.drawText(
            prompt_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            prompt,
        )
        small_font = painter.font()
        small_font.setPointSize(7)
        small_font.setWeight(QFont.Weight.Normal)
        painter.setFont(small_font)
        painter.setPen(QColor(255, 255, 255, 185))
        metrics = painter.fontMetrics()
        meta_text = metrics.elidedText(
            str(self.record.get("model_name", "")),
            Qt.TextElideMode.ElideRight,
            self._width - 24,
        )
        painter.drawText(
            QRectF(12, self._height - 28, self._width - 24, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            meta_text,
        )

        border_color = (
            QColor(139, 120, 255, 235)
            if self._hover
            else QColor(255, 255, 255, 26 if isDarkTheme() else 55)
        )
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(border_color, 1.6 if self._hover else 1.0))
        painter.drawPath(path)

    # ------------------------------------------------------------------
    # Interaction
    # ------------------------------------------------------------------
    def enterEvent(self, event) -> None:
        self._hover = True
        self.hoverStarted.emit(self)
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.hoverEnded.emit(self)
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.media_id)
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit(self.media_id)
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:
        self.contextRequested.emit(self.media_id, event.globalPos())
        event.accept()


class MediaPreviewDialog(QDialog):
    sendToVideo = Signal(str)
    deleted = Signal(int)

    def __init__(
        self,
        record: dict[str, Any],
        state: AppState,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.record = record
        self.state = state
        self.media_id = int(record.get("id", 0))
        self.setWindowTitle(
            f"{record.get('model_name', tr('Результат'))} · {APP_NAME}"
        )
        self.setObjectName("MediaPreviewDialog")
        self.setStyleSheet(
            "QDialog#MediaPreviewDialog { background: "
            + ("#1b1b1f" if isDarkTheme() else "#f3f3f3")
            + "; }"
        )
        self.resize(1180, 780)
        self.setMinimumSize(900, 620)

        root = QHBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(14)

        media_host = QFrame(self)
        if record.get("kind") != "video":
            media_host.setObjectName("VideoFrame")
        media_layout = QVBoxLayout(media_host)
        media_layout.setContentsMargins(0, 0, 0, 0)
        self.canvas: ImageCanvas | None = None
        self.player: VideoPlayerWidget | None = None
        path = str(record.get("file_path", ""))
        if record.get("kind") == "video":
            self.player = VideoPlayerWidget(state.settings.output_dir, media_host)
            self.player.set_video(path, autoplay=True)
            self.player.playerError.connect(
                lambda message: self._notify(tr("Видео"), message, error=True)
            )
            media_layout.addWidget(self.player)
        else:
            self.canvas = ImageCanvas(media_host)
            self.canvas.set_image(path)
            media_layout.addWidget(self.canvas)
        root.addWidget(media_host, 1)

        side = PanelCard(tr("Сведения"), self)
        side.setFixedWidth(378)
        scroll = SmoothScrollArea(side)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        info_host = QWidget()
        info_host.setObjectName("PageRoot")
        info = QVBoxLayout(info_host)
        info.setContentsMargins(0, 0, 6, 0)
        info.setSpacing(8)

        prompt_label = StrongBodyLabel(tr("Промпт"), info_host)
        info.addWidget(prompt_label)
        self.prompt_box = TextEdit(info_host)
        self.prompt_box.setPlainText(
            str(record.get("prompt", "") or tr("Без промпта"))
        )
        self.prompt_box.setReadOnly(True)
        self.prompt_box.setFixedHeight(130)
        info.addWidget(self.prompt_box)

        negative = str(record.get("negative_prompt", "") or "")
        if negative:
            negative_label = CaptionLabel(tr("Исключено"), info_host)
            negative_label.setObjectName("MutedText")
            info.addWidget(negative_label)
            self.negative_box = TextEdit(info_host)
            self.negative_box.setPlainText(negative)
            self.negative_box.setReadOnly(True)
            self.negative_box.setFixedHeight(64)
            info.addWidget(self.negative_box)

        info.addWidget(self._divider(info_host))
        details = [
            (tr("Модель"), str(record.get("model_name", ""))),
            ("Model ID", str(record.get("model_id", ""))),
            (tr("Провайдер"), str(record.get("provider", ""))),
            (tr("Тип"), tr("Видео") if record.get("kind") == "video" else tr("Изображение")),
            (tr("Создано"), str(record.get("created_at", ""))),
        ]
        width = int(record.get("width", 0) or 0)
        height = int(record.get("height", 0) or 0)
        if width and height:
            details.append((tr("Размер"), f"{width} × {height}"))
        duration = float(record.get("duration", 0) or 0)
        if duration:
            details.append((tr("Длительность"), f"{duration:.2f} " + tr("с")))
        if record.get("seed") not in (None, ""):
            details.append(("Seed", str(record.get("seed"))))
        file_path = Path(str(record.get("file_path", "")))
        try:
            details.append((tr("Файл"), f"{format_bytes(file_path.stat().st_size)}"))
        except OSError:
            details.append((tr("Файл"), tr("недоступен")))
        for key, value in details:
            row = QHBoxLayout()
            row.setSpacing(8)
            key_label = CaptionLabel(key, info_host)
            key_label.setObjectName("MutedText")
            key_label.setFixedWidth(84)
            row.addWidget(key_label)
            value_label = CaptionLabel(ellipsize(value, 56), info_host)
            value_label.setToolTip(value)
            value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            row.addWidget(value_label, 1)
            info.addLayout(row)

        info.addWidget(self._divider(info_host))
        path_label = CaptionLabel(tr("Путь"), info_host)
        path_label.setObjectName("MutedText")
        info.addWidget(path_label)
        path_box = TextEdit(info_host)
        path_box.setPlainText(str(file_path))
        path_box.setReadOnly(True)
        path_box.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        path_box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        path_box.setFixedHeight(54)
        info.addWidget(path_box)

        params = record.get("params_json") or {}
        if params:
            params_label = CaptionLabel(tr("Параметры"), info_host)
            params_label.setObjectName("MutedText")
            info.addWidget(params_label)
            params_box = TextEdit(info_host)
            try:
                params_box.setPlainText(json.dumps(params, ensure_ascii=False, indent=2))
            except (TypeError, ValueError):
                params_box.setPlainText(str(params))
            params_box.setReadOnly(True)
            params_box.setFixedHeight(112)
            info.addWidget(params_box)
        info.addStretch(1)

        scroll.setWidget(info_host)
        make_scroll_transparent(scroll)
        side.add(scroll, 1)

        # Fixed footer keeps the primary actions reachable without scrolling.
        actions = QVBoxLayout()
        actions.setSpacing(8)
        copy_button = PushButton(FIF.COPY, tr("Копировать промпт"), side)
        copy_button.clicked.connect(self._copy_prompt)
        actions.addWidget(copy_button)
        folder_button = PushButton(FIF.FOLDER, tr("Открыть папку"), side)
        folder_button.clicked.connect(lambda: self._open_folder(file_path))
        actions.addWidget(folder_button)
        save_button = PushButton(FIF.SAVE_AS, tr("Скачать копию"), side)
        save_button.clicked.connect(self._save_copy)
        actions.addWidget(save_button)
        if record.get("kind") != "video":
            to_video = PushButton(FIF.VIDEO, tr("Передать в Видеостудию"), side)
            to_video.clicked.connect(self._send_to_video)
            actions.addWidget(to_video)
        delete_button = PushButton(FIF.DELETE, tr("Удалить"), side)
        delete_button.clicked.connect(self._delete)
        actions.addWidget(delete_button)
        side.add_layout(actions)
        root.addWidget(side)

    @staticmethod
    def _divider(parent: QWidget) -> QFrame:
        line = QFrame(parent)
        line.setObjectName("Divider")
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFixedHeight(1)
        return line

    def _copy_prompt(self) -> None:
        from PySide6.QtWidgets import QApplication

        QApplication.clipboard().setText(str(self.record.get("prompt", "")))
        self._notify(tr("Скопировано"), tr("Промпт в буфере обмена."))

    def _open_folder(self, path: Path) -> None:
        folder = path.parent if path.suffix else path
        if folder.exists():
            platform_utils.open_path(folder)

    def _save_copy(self) -> None:
        source = Path(str(self.record.get("file_path", "")))
        if not source.exists():
            self._notify(tr("Файл не найден"), str(source), error=True)
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            tr("Скачать копию"),
            str(self.state.settings.output_dir / source.name),
            tr("Все файлы (*.*)"),
        )
        if not path:
            return
        try:
            shutil.copy2(source, path)
        except OSError as exc:
            self._notify(tr("Не удалось сохранить"), str(exc), error=True)
            return
        self._notify(tr("Сохранено"), path)

    def _send_to_video(self) -> None:
        self.sendToVideo.emit(str(self.record.get("file_path", "")))
        self.accept()

    def _delete(self) -> None:
        box = MessageBox(
            tr("Удалить из медиатеки?"),
            tr("Файл и запись будут удалены без возможности восстановления."),
            self,
        )
        if not box.exec():
            return
        if self.state.database.delete_media(self.media_id, delete_file=True):
            self.deleted.emit(self.media_id)
            self.accept()
        else:
            self._notify(
                tr("Не удалось удалить"), tr("Запись уже удалена."), error=True
            )

    def _notify(self, title: str, content: str, error: bool = False) -> None:
        factory = InfoBar.error if error else InfoBar.success
        factory(
            title=title,
            content=ellipsize(content, 220),
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            duration=4200,
            position=InfoBarPosition.TOP_RIGHT,
            parent=self,
        )


class GalleryPage(QWidget):
    sendToVideo = Signal(str)

    def __init__(self, state: AppState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("galleryPage")
        self.state = state
        self._records: list[dict[str, Any]] = []
        self._tiles: list[MediaTile] = []
        self._hovered_tile: MediaTile | None = None
        self._limit = 200
        self._current_record: dict[str, Any] | None = None
        self._preview: MediaPreviewDialog | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(10)
        self.page_title = PageTitle(
            tr("Медиатека"),
            tr(
                "Все сгенерированные фото и видео. Наведите курсор на видео для предпросмотра."
            ),
        )
        header.addWidget(self.page_title, 1)
        self.open_folder_button = PushButton(FIF.FOLDER, tr("Папка"), self)
        self.open_folder_button.clicked.connect(self._open_folder)
        header.addWidget(self.open_folder_button)
        self.refresh_button = TransparentToolButton(FIF.SYNC, self)
        self.refresh_button.setToolTip(tr("Обновить медиатеку"))
        self.refresh_button.clicked.connect(self.reload)
        header.addWidget(self.refresh_button)
        root.addLayout(header)

        filters = QHBoxLayout()
        filters.setSpacing(10)
        self.segmented = SegmentedWidget(self)
        self.segmented.addItem("all", tr("Все"))
        self.segmented.addItem("image", tr("Фото"))
        self.segmented.addItem("video", tr("Видео"))
        self.segmented.setCurrentItem("all")
        self.segmented.currentItemChanged.connect(lambda _key: self._filters_changed())
        filters.addWidget(self.segmented)
        self.search = SearchLineEdit(self)
        self.search.setPlaceholderText(tr("Поиск по промпту, модели, провайдеру…"))
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(280)
        self.search.textChanged.connect(self._search_changed)
        filters.addWidget(self.search, 1)
        self.count_label = CaptionLabel(tr("{} файлов").format(0), self)
        self.count_label.setObjectName("MutedText")
        self.count_label.setMinimumWidth(232)
        self.count_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        filters.addWidget(self.count_label)
        root.addLayout(filters)

        self.empty_label = SubtitleLabel(tr("Медиатека пуста"), self)
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setVisible(False)
        root.addWidget(self.empty_label, 1)

        self.scroll = SmoothScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.masonry = MasonryWidget(236, 14, self)
        self.scroll.setWidget(self.masonry)
        make_scroll_transparent(self.scroll)
        root.addWidget(self.scroll, 1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.footer_label = CaptionLabel("", self)
        self.footer_label.setObjectName("MutedText")
        footer.addWidget(self.footer_label, 1)
        self.more_button = PushButton(tr("Показать ещё"), self)
        self.more_button.clicked.connect(self._load_more)
        self.more_button.setVisible(False)
        footer.addWidget(self.more_button)
        root.addLayout(footer)

        # Shared, muted hover player for tiles.
        self._hover_player = QMediaPlayer(self)
        self._hover_audio = QAudioOutput(self)
        self._hover_audio.setMuted(True)
        self._hover_player.setAudioOutput(self._hover_audio)
        self._hover_sink = QVideoSink(self)
        self._hover_player.setVideoSink(self._hover_sink)
        self._hover_sink.videoFrameChanged.connect(self._on_hover_frame)
        self._hover_player.errorOccurred.connect(self._on_hover_error)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(280)
        self._search_timer.timeout.connect(self.reload)

        state.mediaChanged.connect(self._on_media_changed)
        self.reload()

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.reload()

    def hideEvent(self, event) -> None:
        self._stop_hover()
        super().hideEvent(event)

    def _on_media_changed(self) -> None:
        if self.isVisible():
            self.reload()
        else:
            self._limit = 200

    def _filters_changed(self) -> None:
        self._limit = 200
        self.reload()

    def _search_changed(self) -> None:
        self._search_timer.start()

    def reload(self) -> None:
        self._stop_hover()
        route = self.segmented.currentRouteKey() or "all"
        kind = None if route == "all" else route
        counts = {"image": 0, "video": 0, "all": 0}
        try:
            counts = self.state.database.media_counts()
        except Exception:
            pass
        try:
            records = self.state.database.list_media(
                kind=kind,
                search=self.search.text().strip(),
                limit=self._limit,
            )
        except Exception as exc:
            records = []
            self._notify(tr("Медиатека недоступна"), str(exc), error=True)
        self._records = records
        self._tiles = []
        for record in records:
            tile = MediaTile(record, self.masonry)
            tile.clicked.connect(self._tile_clicked)
            tile.doubleClicked.connect(self._open_external)
            tile.contextRequested.connect(self._tile_menu)
            tile.hoverStarted.connect(self._hover_enter)
            tile.hoverEnded.connect(self._hover_leave)
            self._tiles.append(tile)
        self.masonry.set_tiles(self._tiles)
        visible = len(records)
        self.count_label.setText(
            tr("{} из {} файлов · фото {} · видео {}").format(
                visible,
                counts.get("all", 0),
                counts.get("image", 0),
                counts.get("video", 0),
            )
        )
        self.empty_label.setVisible(visible == 0)
        self.scroll.setVisible(visible > 0)
        if visible == 0:
            has_filter = bool(self.search.text().strip()) or route != "all"
            self.empty_label.setText(
                tr("Ничего не найдено по фильтрам")
                if has_filter
                else tr("Здесь появятся фото и видео после генерации")
            )
        self.more_button.setVisible(visible >= self._limit)
        if visible >= self._limit:
            self.footer_label.setText(
                tr("Показано последних 200 записей. Уточните поиск или загрузите ещё.")
            )
        else:
            self.footer_label.setText(
                tr("Двойной щелчок открывает файл в системном просмотрщике.")
            )

    def _load_more(self) -> None:
        self._limit += 200
        self.reload()

    # ------------------------------------------------------------------
    # Localization
    # ------------------------------------------------------------------
    def retranslate_ui(self) -> None:
        self.page_title.title.setText(tr("Медиатека"))
        self.page_title.subtitle.setText(
            tr(
                "Все сгенерированные фото и видео. Наведите курсор на видео для предпросмотра."
            )
        )
        self.open_folder_button.setText(tr("Папка"))
        self.refresh_button.setToolTip(tr("Обновить медиатеку"))
        for key in ("all", "image", "video"):
            item = self.segmented.items.get(key)
            if item is not None:
                item.setText(tr({"all": "Все", "image": "Фото", "video": "Видео"}[key]))
        self.search.setPlaceholderText(tr("Поиск по промпту, модели, провайдеру…"))
        self.empty_label.setText(tr("Медиатека пуста"))
        self.more_button.setText(tr("Показать ещё"))
        self.reload()

    # ------------------------------------------------------------------
    # Tile hover
    # ------------------------------------------------------------------
    def _hover_enter(self, tile: MediaTile) -> None:
        if tile.kind != "video" or tile._missing:
            return
        self._hovered_tile = tile
        path = str(tile.record.get("file_path", ""))
        if not path:
            return
        self._hover_player.stop()
        self._hover_player.setSource(QUrl.fromLocalFile(path))
        self._hover_player.play()

    def _hover_leave(self, tile: MediaTile) -> None:
        if self._hovered_tile is tile:
            self._stop_hover()

    def _stop_hover(self) -> None:
        if self._hovered_tile is not None:
            self._hover_player.stop()
        self._hovered_tile = None

    def _on_hover_frame(self, frame: Any) -> None:
        tile = self._hovered_tile
        if tile is None or not frame.isValid():
            return
        image = frame.toImage()
        if not image.isNull():
            tile.set_frame(image)

    def _on_hover_error(self, *_args) -> None:
        # Missing codecs on Linux must not interrupt the masonry grid; the
        # static tile preview stays visible and the preview dialog offers the
        # poster + external-player fallback.
        self._stop_hover()

    # ------------------------------------------------------------------
    # Tile actions
    # ------------------------------------------------------------------
    def _record_for(self, media_id: int) -> dict[str, Any] | None:
        return next(
            (record for record in self._records if int(record.get("id", 0)) == media_id),
            None,
        )

    def _tile_clicked(self, media_id: int) -> None:
        record = self._record_for(media_id)
        if record is None:
            return
        self._current_record = record
        dialog = MediaPreviewDialog(record, self.state, self)
        dialog.sendToVideo.connect(self.sendToVideo)
        dialog.deleted.connect(lambda _id: self.reload())
        self._preview = dialog
        dialog.exec()
        self._preview = None
        self.reload()

    def _tile_menu(self, media_id: int, position: QPoint) -> None:
        record = self._record_for(media_id)
        if record is None:
            return
        menu = QMenu(self)
        open_action = menu.addAction(tr("Открыть в системе"))
        preview_action = menu.addAction(tr("Подробнее"))
        folder_action = menu.addAction(
            tr("Показать в {}").format(platform_utils.file_manager_name())
        )
        send_action = None
        if record.get("kind") != "video":
            send_action = menu.addAction(tr("Передать в Видеостудию"))
        menu.addSeparator()
        delete_action = menu.addAction(tr("Удалить…"))
        chosen = menu.exec(position)
        if chosen == open_action:
            self._open_external(media_id)
        elif chosen == preview_action:
            self._tile_clicked(media_id)
        elif chosen == folder_action:
            path = Path(str(record.get("file_path", "")))
            if path.exists():
                platform_utils.reveal_in_file_manager(path)
        elif send_action is not None and chosen == send_action:
            self.sendToVideo.emit(str(record.get("file_path", "")))
        elif chosen == delete_action:
            box = MessageBox(
                tr("Удалить файл?"),
                ellipsize(str(record.get("prompt", "")), 120),
                self,
            )
            if not box.exec():
                return
            if self.state.database.delete_media(media_id, delete_file=True):
                self.reload()
            else:
                self._notify(
                    tr("Не удалось удалить"), tr("Запись не найдена."), error=True
                )

    def _open_external(self, media_id: int) -> None:
        record = self._record_for(media_id)
        if record is None:
            return
        path = Path(str(record.get("file_path", "")))
        if path.exists():
            platform_utils.open_path(path)
        else:
            self._notify(tr("Файл не найден"), str(path), error=True)

    def _open_folder(self) -> None:
        folder = self.state.settings.output_dir
        folder.mkdir(parents=True, exist_ok=True)
        platform_utils.open_path(folder)

    def _notify(self, title: str, content: str, error: bool = False) -> None:
        factory = InfoBar.error if error else InfoBar.success
        factory(
            title=title,
            content=ellipsize(content, 220),
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            duration=4200,
            position=InfoBarPosition.TOP_RIGHT,
            parent=self.window(),
        )
