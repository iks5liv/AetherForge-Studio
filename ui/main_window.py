"""Main Fluent window with custom title-bar controls and navigation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from qfluentwidgets import (
    CaptionLabel,
    ComboBox,
    FluentIcon as FIF,
    FluentWindow,
    InfoBar,
    InfoBarPosition,
    NavigationItemPosition,
    TransparentPushButton,
    TransparentToolButton,
    isDarkTheme,
)

from core import platform_utils
from core.branding import APP_NAME, APP_VERSION
from core.i18n import i18n, tr
from ui.app_state import AppState
from ui.gallery_page import GalleryPage
from ui.harvester_page import HarvesterPage
from ui.photo_studio import PhotoStudioPage
from ui.settings_page import SettingsPage
from ui.video_studio import VideoStudioPage
from ui.widgets import app_icon, ellipsize


class MainWindow(FluentWindow):
    def __init__(self, state: AppState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state = state
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(1480, 940)
        self.setMinimumSize(1120, 720)
        self._mica_applied = False

        self.navigationInterface.setExpandWidth(228)
        self.navigationInterface.setMinimumExpandWidth(1180)

        self.photo_page = PhotoStudioPage(state, self)
        self.video_page = VideoStudioPage(state, self)
        self.gallery_page = GalleryPage(state, self)
        self.harvester_page = HarvesterPage(state, self)
        self.settings_page = SettingsPage(state, self)

        self._nav_items: list[tuple[Any, str]] = []
        self._nav_items.append(
            (self.addSubInterface(self.photo_page, FIF.PHOTO, tr("Фотостудия")), "Фотостудия")
        )
        self._nav_items.append(
            (self.addSubInterface(self.video_page, FIF.VIDEO, tr("Видеостудия")), "Видеостудия")
        )
        self._nav_items.append(
            (self.addSubInterface(self.gallery_page, FIF.ALBUM, tr("Медиатека")), "Медиатека")
        )
        self._nav_items.append(
            (self.addSubInterface(self.harvester_page, FIF.CERTIFICATE, tr("Ключи")), "Ключи")
        )
        self._nav_items.append(
            (
                self.addSubInterface(
                    self.settings_page,
                    FIF.SETTING,
                    tr("Настройки"),
                    position=NavigationItemPosition.BOTTOM,
                ),
                "Настройки",
            )
        )

        self._build_titlebar_controls()
        self._setup_native_menu()

        self.photo_page.sendToVideo.connect(self.open_video_with)
        self.gallery_page.sendToVideo.connect(self.open_video_with)

        state.credentialsChanged.connect(self._refresh_profiles)
        state.activeCredentialChanged.connect(lambda _credential: self._refresh_profiles())
        state.jobsChanged.connect(self._refresh_tasks)
        state.themeChanged.connect(self._apply_appearance)
        state.appearanceChanged.connect(self._apply_appearance)
        state.statusMessage.connect(self._on_status)
        i18n.languageChanged.connect(self._retranslate_ui)

        self._refresh_profiles()
        self._refresh_tasks()
        self._install_shortcuts()
        self._restore_window_state()

    # ------------------------------------------------------------------
    # Title bar
    # ------------------------------------------------------------------
    def _build_titlebar_controls(self) -> None:
        host = QWidget(self.titleBar)
        host.setObjectName("TitleControls")
        layout = QHBoxLayout(host)
        layout.setContentsMargins(18, 0, 0, 0)
        layout.setSpacing(8)

        profile_caption = CaptionLabel(tr("Ключ"), host)
        profile_caption.setObjectName("MutedText")
        layout.addWidget(profile_caption)
        self.profile_caption = profile_caption

        self.profile_combo = ComboBox(host)
        self.profile_combo.setFixedHeight(30)
        self.profile_combo.setMinimumWidth(210)
        self.profile_combo.setMaximumWidth(300)
        self.profile_combo.setToolTip(tr("Активный ключ и Base URL"))
        self.profile_combo.activated.connect(self._profile_selected)
        layout.addWidget(self.profile_combo)

        self.task_button = TransparentPushButton(FIF.SYNC, tr("Задачи"), host)
        self.task_button.setFixedHeight(30)
        self.task_button.setToolTip(tr("Активные фоновые задачи"))
        self.task_button.clicked.connect(self._show_tasks_menu)
        layout.addWidget(self.task_button)

        self.theme_button = TransparentToolButton(FIF.PALETTE, host)
        self.theme_button.setFixedSize(30, 30)
        self.theme_button.setToolTip(tr("Тема оформления"))
        self.theme_button.clicked.connect(self._show_theme_menu)
        layout.addWidget(self.theme_button)

        self.status_label = CaptionLabel("", host)
        self.status_label.setObjectName("MutedText")
        self.status_label.setContentsMargins(8, 0, 0, 0)
        self.status_label.setMaximumWidth(260)
        self.status_label.setVisible(False)
        layout.addWidget(self.status_label)

        self.titleBar.hBoxLayout.insertWidget(2, host, 0, Qt.AlignmentFlag.AlignVCenter)

    # ------------------------------------------------------------------
    # Native menu bar (macOS)
    # ------------------------------------------------------------------
    def _setup_native_menu(self) -> None:
        """Expose a real macOS menu bar with standard application actions.

        Windows and Linux keep the custom Fluent title bar unchanged, so this
        method is intentionally a no-op outside macOS.
        """

        if not platform_utils.is_macos():
            return
        bar = self.menuBar()
        if bar is None:  # pragma: no cover - QMainWindow always has one
            return
        bar.setNativeMenuBar(True)

        application_menu = bar.addMenu(APP_NAME)
        about = QAction(tr("О программе AetherForge Studio"), self)
        about.setMenuRole(QAction.MenuRole.AboutRole)
        about.triggered.connect(self._show_about)
        application_menu.addAction(about)

        preferences = QAction(tr("Настройки…"), self)
        preferences.setMenuRole(QAction.MenuRole.PreferencesRole)
        preferences.setShortcut(QKeySequence("Ctrl+,"))
        preferences.triggered.connect(lambda: self.switchTo(self.settings_page))
        application_menu.addAction(preferences)
        application_menu.addSeparator()

        quit_action = QAction(tr("Выход"), self)
        quit_action.setMenuRole(QAction.MenuRole.QuitRole)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        application_menu.addAction(quit_action)

        view_menu = bar.addMenu(tr("Вид"))
        for index, (title, page) in enumerate(
            (
                ("Фотостудия", self.photo_page),
                ("Видеостудия", self.video_page),
                ("Медиатека", self.gallery_page),
                ("Ключи", self.harvester_page),
                ("Настройки", self.settings_page),
            ),
            start=1,
        ):
            action = QAction(tr(title), self)
            action.setShortcut(QKeySequence(f"Ctrl+{index}"))
            action.triggered.connect(lambda _checked=False, target=page: self.switchTo(target))
            view_menu.addAction(action)

        window_menu = bar.addMenu(tr("Окно"))
        minimize = QAction(tr("Свернуть"), self)
        minimize.setShortcut(QKeySequence("Ctrl+M"))
        minimize.triggered.connect(self.showMinimized)
        window_menu.addAction(minimize)
        zoom = QAction(tr("Развернуть"), self)
        zoom.setShortcut(QKeySequence("Ctrl+Shift+M"))
        zoom.triggered.connect(self._toggle_zoom)
        window_menu.addAction(zoom)

    def _toggle_zoom(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            APP_NAME,
            f"<b>{APP_NAME}</b><br>"
            f"{tr('Версия {}').format(APP_VERSION)}<br><br>"
            f"{tr('AI Фото и Видео Студия с автоматическим перехватом ключей OpenCode.')}<br>"
            f"{platform_utils.summary_line()}",
        )

    def _refresh_profiles(self) -> None:
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        if not self.state.credentials:
            self.profile_combo.addItem(tr("Ключи не найдены"), userData="")
            self.profile_combo.setEnabled(False)
            self.profile_combo.blockSignals(False)
            return
        self.profile_combo.setEnabled(True)
        active_index = 0
        for index, credential in enumerate(self.state.credentials):
            label = credential.label or credential.masked_key
            text = f"{credential.provider.upper()} · {ellipsize(label, 34)}"
            self.profile_combo.addItem(text, userData=credential.id)
            if credential.id == self.state.active_id:
                active_index = index
        self.profile_combo.setCurrentIndex(active_index)
        credential = self.state.active_credential
        self.profile_combo.setToolTip(
            (
                f"{credential.provider}\n{credential.base_url or tr('Base URL не определён')}\n"
                f"{credential.masked_key}"
            )
            if credential
            else tr("Активный ключ")
        )
        self.profile_combo.blockSignals(False)

    def _profile_selected(self, index: int) -> None:
        credential_id = self.profile_combo.itemData(index)
        if credential_id:
            self.state.set_active_credential(str(credential_id))

    def _refresh_tasks(self) -> None:
        count = self.state.jobs.active_count
        if count:
            self.task_button.setText(tr("Задачи · {}").format(count))
            jobs = self.state.jobs.jobs()
            self.task_button.setToolTip(
                "\n".join(
                    f"{job['label']} · {job['progress']}% · {job['message']}"
                    for job in jobs[:8]
                )
            )
        else:
            self.task_button.setText(tr("Задачи"))
            self.task_button.setToolTip(tr("Нет активных фоновых задач"))

    def _show_tasks_menu(self) -> None:
        menu = QMenu(self)
        jobs = self.state.jobs.jobs()
        if not jobs:
            empty = menu.addAction(tr("Нет активных задач"))
            empty.setEnabled(False)
        else:
            hint = menu.addAction(tr("Нажмите задачу, чтобы отменить"))
            hint.setEnabled(False)
            menu.addSeparator()
            for job in jobs:
                action = menu.addAction(
                    f"{ellipsize(job['label'], 52)} · {job['progress']}%"
                )
                action.setToolTip(job["message"])
                action.triggered.connect(
                    lambda _checked=False, job_id=job["id"]: self.state.cancel_job(job_id)
                )
            menu.addSeparator()
            cancel_all = menu.addAction(tr("Отменить все задачи"))
            cancel_all.triggered.connect(lambda: self.state.cancel_all())
        menu.exec(self.task_button.mapToGlobal(self.task_button.rect().bottomLeft()))

    def _show_theme_menu(self) -> None:
        menu = QMenu(self)
        actions = [
            ("Как в системе", "auto"),
            ("Светлая", "light"),
            ("Тёмная", "dark"),
            ("Полуночный OLED (Ultra Dark)", "oled"),
        ]
        current = self.state.settings.theme
        for text, value in actions:
            action = menu.addAction(("● " if value == current else "   ") + tr(text))
            action.triggered.connect(
                lambda _checked=False, target=value: self.state.apply_theme(target)
            )
        menu.exec(self.theme_button.mapToGlobal(self.theme_button.rect().bottomLeft()))

    # ------------------------------------------------------------------
    # Appearance
    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._mica_applied:
            self._mica_applied = True
            self._apply_appearance()

    @staticmethod
    def _mica_available() -> bool:
        """Mica/Acrylic availability, delegated to the cross-platform layer.

        Returns ``False`` on Windows 10, remote sessions, disabled system
        transparency and every non-Windows system, so the Fluent background is
        used instead and no DWM call can crash the window.
        """

        return platform_utils.mica_available()

    def _apply_appearance(self) -> None:
        oled = self.state.settings.theme == "oled"
        try:
            if oled:
                self.setCustomBackgroundColor("#000000", "#000000")
            else:
                self.setCustomBackgroundColor("#f0f4f9", "#202020")
        except Exception:
            pass
        try:
            enabled = (
                not oled
                and self.state.settings.mica_enabled
                and self._mica_available()
            )
            self.setMicaEffectEnabled(enabled)
        except Exception:
            # Some Qt styles (notably on Wayland and macOS) do not expose the
            # Mica hook; the opaque Fluent background remains correct.
            pass
        for page in (
            self.photo_page,
            self.video_page,
            self.gallery_page,
            self.harvester_page,
            self.settings_page,
        ):
            page.update()
            for child in page.findChildren(QWidget):
                child.update()
        self.titleBar.update()

    def _retranslate_ui(self, _code: str = "") -> None:
        """Apply the newly selected language to the shell and every page."""

        for nav_item, key in self._nav_items:
            setter = getattr(nav_item, "setText", None)
            if callable(setter):
                setter(tr(key))
        self.profile_caption.setText(tr("Ключ"))
        self.profile_combo.setToolTip(tr("Активный ключ и Base URL"))
        self.theme_button.setToolTip(tr("Тема оформления"))
        self._refresh_profiles()
        self._refresh_tasks()
        for page in (
            self.photo_page,
            self.video_page,
            self.gallery_page,
            self.harvester_page,
            self.settings_page,
        ):
            retranslate = getattr(page, "retranslate_ui", None)
            if callable(retranslate):
                retranslate()
        if platform_utils.is_macos():
            try:
                self.menuBar().clear()
                self._setup_native_menu()
            except Exception:
                pass

    def _on_status(self, message: str) -> None:
        if not message:
            return
        self.status_label.setText(ellipsize(message, 48))
        self.status_label.setToolTip(message)
        self.status_label.setVisible(True)

    # ------------------------------------------------------------------
    # Navigation helpers
    # ------------------------------------------------------------------
    def open_video_with(self, path: str) -> None:
        if not path or not Path(path).exists():
            InfoBar.error(
                title=tr("Файл недоступен"),
                content=str(path),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                duration=4200,
                position=InfoBarPosition.TOP_RIGHT,
                parent=self,
            )
            return
        self.video_page.set_first_frame(path)
        self.switchTo(self.video_page)
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _install_shortcuts(self) -> None:
        pages = [
            self.photo_page,
            self.video_page,
            self.gallery_page,
            self.harvester_page,
            self.settings_page,
        ]
        for index, page in enumerate(pages, start=1):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{index}"), self)
            shortcut.activated.connect(lambda target=page: self.switchTo(target))
        search_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        search_shortcut.activated.connect(self._focus_gallery_search)
        cancel_shortcut = QShortcut(QKeySequence("Esc"), self)
        cancel_shortcut.activated.connect(self._cancel_active)

    def _focus_gallery_search(self) -> None:
        self.switchTo(self.gallery_page)
        self.gallery_page.search.setFocus()
        self.gallery_page.search.selectAll()

    def _cancel_active(self) -> None:
        page = self.stackedWidget.currentWidget()
        if page is self.photo_page or page is self.video_page:
            cancel = getattr(page, "_cancel", None)
            if callable(cancel):
                cancel()

    # ------------------------------------------------------------------
    # Window state
    # ------------------------------------------------------------------
    def _restore_window_state(self) -> None:
        geometry = self.state.settings.window_geometry
        if geometry is not None:
            try:
                self.restoreGeometry(geometry)
            except Exception:
                pass

    def closeEvent(self, event) -> None:
        try:
            self.state.settings.window_geometry = self.saveGeometry()
        except Exception:
            pass
        try:
            self.state.shutdown()
        except Exception:
            pass
        super().closeEvent(event)
