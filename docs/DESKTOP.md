# AetherForge Studio

Кроссплатформенная AI-фото и видео студия поверх любого OpenAI-совместимого
шлюза: OpenRouter, Fal, Replicate, Black Forest Labs, Google Gemini / Imagen /
Veo и собственных прокси. Один и тот же интерфейс, дизайн, иконки и логика
работы на **Windows 10/11**, **Linux (X11/Wayland)** и **macOS (Intel и Apple
Silicon)**.

Приложение не содержит списка моделей. При запуске оно перехватывает ключи и
Base URL из конфигураций OpenCode, `.env`-файлов и переменных окружения, затем
запрашивает каталог у провайдера и само классифицирует модели на фото, видео и
текст. Параметры генерации (aspect ratio, duration, resolution, seed, steps,
guidance, negative prompt) строятся динамически по метаданным модели.

## Поддерживаемые системы

| Система | Архитектуры | Статус |
|---|---|---|
| Windows 10 1809+ / Windows 11 | x86_64, arm64 | Полная поддержка, Mica/Acrylic на Windows 11 |
| Linux (X11 и Wayland) | x86_64, arm64 | Полная поддержка, Fluent-фон и системная тема |
| macOS 11+ | Intel x86_64, Apple Silicon arm64 | Полная поддержка, нативное меню и Dock |

Требования: Python 3.10+ и интернет для обращения к провайдеру. Видеоплеер
использует Windows Media Foundation на Windows, AVFoundation на macOS и
FFmpeg/GStreamer на Linux; при отсутствии кодеков автоматически показывается
постер и кнопка открытия файла в системном плеере.

## Быстрый старт

### Windows 10/11

```bat
installers\install_windows.bat
```

Запускается графический установщик (`setup_wizard.py`), который создаёт `venv`,
ставит зависимости, генерирует иконки и создаёт ярлык **AetherForge Studio.lnk**
на Рабочем столе. Совместимый ярлык старого вида — `install_and_run.bat`.

### Linux

```bash
bash installers/install_linux.sh
```

Скрипт при необходимости установит системные пакеты (XCB, OpenGL, GStreamer,
tkinter), создаст `venv`, поставит зависимости и добавит
`AetherForgeStudio.desktop` на Рабочий стол и в меню приложений. Поддерживаются
GNOME, KDE, XFCE и другие окружения, X11 и Wayland.

### macOS

Дважды щёлкните `installers/install_macos.command` в Finder или выполните:

```bash
bash installers/install_macos.command
```

Будет создан настоящий бандл **AetherForge Studio.app** на Рабочем столе с
иконкой `.icns`, `Info.plist` и корректным запуском без терминала. После
установки приложение доступно из Finder, Launchpad и Dock.

### Установка вручную (любая ОС)

```bash
python3 -m venv venv
# Windows: venv\Scripts\python -m pip install -r requirements.txt
# Linux/macOS: venv/bin/python -m pip install -r requirements.txt
python3 -m pip install -r requirements.txt
python main.py
```

`requirements.txt` использует маркеры платформы, поэтому `pywin32` ставится
только на Windows и не ломает установку на Linux и macOS.

### Графический установщик отдельно

```bash
python setup_wizard.py          # окно на tkinter, без внешних зависимостей
python setup_wizard.py --cli    # установка в терминале / CI
python setup_wizard.py --cli --no-launch --force
```

## Возможности

- **Фотостудия** — все image-модели каталога, prompt/negative prompt,
  референсное изображение drag & drop, динамические параметры, 1–4 варианта за
  запуск, AI-улучшение промпта текстовой LLM, сетка композиции, зум, сохранение
  в PNG/JPG/WEBP и передача кадра в видеостудию.
- **Видеостудия** — text-to-video и image-to-video, first/last frame,
  встроенный плеер с зацикливанием, перемоткой, скоростью 0.5–2×, снимком кадра
  и скачиванием MP4. При отсутствии кодеков — постер и системный плеер.
- **Медиатека** — SQLite (`history.db`), masonry-сетка, поиск по промпту и
  модели, фильтры фото/видео, предпросмотр видео при наведении, подробная
  карточка результата, копирование промпта, удаление и открытие файлов.
- **Ключи** — автоматический перехват из OpenCode (`opencode.json`,
  `auth.json`, провайдерские конфиги), `.env` и переменных окружения Windows,
  Linux и macOS; маскированный показ, несколько профилей, ручное добавление,
  ping endpoint и диагностика прочитанных файлов.
- **Фоновая работа** — каждый запрос выполняется в отдельном QThread с
  собственным asyncio event loop; интерфейс не замерзает. Индикатор задач в
  заголовке окна позволяет отменить любую задачу.
- **Фирменный брендинг** — иконка рисуется программно при первом запуске
  (1024×1024 с суперсэмплингом) и конвертируется в PNG, многослойный ICO
  (16…256 px) и ICNS (16…1024 px) без внешних изображений.
- **Оформление** — Fluent Design, светлая/тёмная/системная тема, Mica/Acrylic
  на Windows 11, нативный Fluent-фон на macOS и Linux, полностью векторные
  иконки.

## Платформенные особенности

| Что | Windows | Linux | macOS |
|---|---|---|---|
| Данные приложения | `%APPDATA%\AetherForgeStudio` | `~/.local/share/AetherForgeStudio` | `~/Library/Application Support/AetherForgeStudio` |
| Кэш | `%LOCALAPPDATA%\AetherForgeStudio\cache` | `~/.cache/AetherForgeStudio` | `~/Library/Caches/AetherForgeStudio` |
| Результаты | `Изображения\AetherForge` | `~/Pictures/AetherForge` (XDG) | `~/Pictures/AetherForge` |
| Ярлык | `.lnk` на Рабочем столе | `.desktop` на Рабочем столе и в меню | `.app` на Рабочем столе |
| Эффект окна | Mica (Win 11) / Acrylic | Fluent + системная тема | Fluent + системная тема |
| Видео | Media Foundation | FFmpeg / GStreamer | AVFoundation |

Путь к Рабочему столу на Windows определяется через Shell API
(`FOLDERID_Desktop`) с резервом через реестр, поэтому OneDrive и переназначенные
папки обрабатываются корректно. На Linux учитываются `XDG_DESKTOP_DIR`,
`XDG_PICTURES_DIR`, `XDG_DATA_HOME` и `XDG_CONFIG_HOME`.

## Архитектура

```
main.py                      точка входа, тема, брендинг, логирование
core/platform_utils.py       единый слой ОС: пути, темы, Mica, файловый менеджер
core/branding.py             векторная иконка, PNG/ICO/ICNS, бренд-константы
core/desktop_shortcut.py     ярлыки Windows/Linux и .app-бандл macOS
core/settings.py             INI-настройки, папки, состояние окна
core/opencode_harvester.py   перехват ключей и Base URL на всех ОС
core/model_discovery.py      каталог моделей и динамические ParamSpec
core/universal_client.py     httpx-клиент всех провайдеров, queue polling, download
core/workers.py              QThread-обёртки и JobManager
core/database.py             SQLite медиатека, пресеты, кэш каталога
ui/app_state.py              общее состояние, сигналы, оркестрация
ui/widgets.py                Fluent-карточки, drop area, canvas, player, masonry
ui/photo_studio.py           фотостудия
ui/video_studio.py           видеостудия
ui/gallery_page.py           медиатека и preview-диалог
ui/harvester_page.py         профили ключей и диагностика
ui/settings_page.py          настройки и интеграция с рабочим столом
ui/main_window.py            FluentWindow, titlebar, навигация, shortcuts
assets/app_icon.*            фирменные иконки (генерируются автоматически)
installers/                  установщики Windows/Linux/macOS
setup_wizard.py              графический установщик на stdlib-tkinter
build_release.py             сборка standalone-релизов через PyInstaller
```

## Брендинг и интеграция с рабочим столом

Иконка не поставляется как файл, а рендерится из векторов: «сквиркл» с
градиентом обсидиан → полночный индиго, объёмная призма-объектив с неоновыми
гранями (электрический синий, фиолетовый, бирюзовый), матовым стеклом и
световой обводкой. При старте создаются:

- `assets/app_icon.png` — 1024×1024, универсальный формат;
- `assets/app_icon.ico` — 16, 24, 32, 48, 64, 128 и 256 px для Windows;
- `assets/app_icon.icns` — 16…1024 px для macOS (через `iconutil` или
  встроенный кодировщик ICNS).

Пересоздать иконки вручную:

```bash
python -m core.branding --force
```

Создать ярлык вручную:

```bash
python -m core.desktop_shortcut --force
```

- **Windows** — `.lnk` запускает `venv\Scripts\pythonw.exe main.py`, поэтому
  консоль не появляется.
- **Linux** — `.desktop` с `Terminal=false`, `chmod +x` и флагом
  `metadata::trusted` для GNOME.
- **macOS** — бандл `AetherForge Studio.app` с `Contents/MacOS/launcher`,
  `Contents/Info.plist` и `Contents/Resources/app_icon.icns`, ad-hoc подпись
  через `codesign`, если доступна.

## Сборка релизов

```bash
python -m pip install -r requirements-build.txt
python build_release.py
```

Результаты складываются в `release/`:

- **Windows** — `AetherForge-Windows.exe` (PyInstaller one-file) и
  `AetherForge-Windows-Setup.exe`, если установлен Inno Setup 6.
- **macOS** — `AetherForge Studio.app` и `AetherForge-macOS.dmg`.
- **Linux** — `AetherForge-Linux-<arch>.AppImage` (если установлен
  `appimagetool`) и портативный zip.

Полезные флаги: `--onefile`, `--onedir`, `--target-arch universal2`,
`--no-dmg`, `--no-appimage`, `--no-installer`, `--install-build-deps`.

Готовый GitHub Actions workflow `.github/workflows/build-release.yml` собирает
Windows, Linux и обе архитектуры macOS по тегу `v*` и прикладывает артефакты к
релизу. Секреты для подписи не обязательны: сборки создаются ad-hoc.

## Безопасность

Ключи не записываются приложением на диск: они живут в памяти процесса и
показываются только в маскированном виде. Кэш каталога и история генераций
хранятся в папке данных ОС (см. таблицу выше). Файлы результатов по умолчанию
сохраняются в `Pictures/AetherForge`; если папка недоступна для записи,
приложение переключается на локальную `Pictures/AetherForge`, затем на домашнюю
папку и пишет об этом в лог.

## Горячие клавиши

`Ctrl+1…5` — разделы, `Ctrl+Enter` — генерация в активной студии,
`Ctrl+F` — поиск в медиатеке, `Esc` — отмена текущей задачи.
На macOS используются стандартные `Cmd`-эквиваленты Qt.

## Диагностика

Лог приложения:

- Windows: `%APPDATA%\AetherForgeStudio\logs\app.log`
- Linux: `~/.local/share/AetherForgeStudio/logs/app.log`
- macOS: `~/Library/Application Support/AetherForgeStudio/logs/app.log`

Если каталог моделей пуст, проверьте Base URL и ключ на странице «Ключи»,
затем нажмите «Обновить каталог». Провайдеры без `/models` (например,
отдельные Fal/Replicate ключи) используют модели, найденные в конфигурации
OpenCode, и стандартные endpoint-адаптеры.

Проверить окружение можно командой:

```bash
python -m core.platform_utils
```

Она печатает ОС, архитектуру, сессию, тему, медиа-бэкенд, папки данных и
наличие FFmpeg/GStreamer.

## Решение проблем

**Linux: окно не открывается или падает платформенный плагин.** Установите
`libxcb-cursor0` и `libxkbcommon-x11-0`; при необходимости задайте
`QT_QPA_PLATFORM=xcb` или `QT_QPA_PLATFORM=wayland`.

**Linux: видео не воспроизводится.** Установите `gstreamer1.0-plugins-good`,
`gstreamer1.0-libav` и `ffmpeg` (Debian/Ubuntu) или аналоги для вашего
дистрибутива. Плеер также предложит открыть файл во внешнем приложении.

**macOS: «приложение повреждено».** Снимите карантин:
`xattr -dr com.apple.quarantine "AetherForge Studio.app"` или соберите бандл
заново через `install_macos.command`.

**Windows: ярлык не появился.** Проверьте, что политика PowerShell не блокирует
`WScript.Shell`; приложение также умеет создавать ярлык через `pywin32` (он
входит в `requirements.txt` для Windows).
