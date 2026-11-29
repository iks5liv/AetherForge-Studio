<p align="center">
  <img src="assets/app_icon.png" width="150" alt="AetherForge Studio">
</p>

<h1 align="center">AetherForge Studio</h1>

<p align="center">
  <b>All-in-one AI Photo &amp; Video Generation Studio</b><br>
  Windows · macOS · Linux · Android · iOS
</p>

<p align="center">
  <img alt="Windows 10/11" src="https://img.shields.io/badge/Windows-10%20%2F%2011-0078D6?logo=windows&logoColor=white">
  <img alt="macOS" src="https://img.shields.io/badge/macOS-11%2B-000000?logo=apple&logoColor=white">
  <img alt="Linux" src="https://img.shields.io/badge/Linux-X11%20%2F%20Wayland-FCC624?logo=linux&logoColor=black">
  <img alt="Android 8.0–16" src="https://img.shields.io/badge/Android-8.0%E2%80%9316-3DDC84?logo=android&logoColor=white">
  <img alt="iOS 15–18+" src="https://img.shields.io/badge/iOS-15%E2%80%9318%2B-000000?logo=apple&logoColor=white">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white">
  <img alt="MIT License" src="https://img.shields.io/badge/License-MIT-yellow?logo=opensourceinitiative&logoColor=white">
</p>

<p align="center">
  <a href="#-english-overview">English</a> &nbsp;|&nbsp;
  <a href="#-описание-на-русском-языке">Русский</a> &nbsp;|&nbsp;
  <a href="../../releases/latest">Download</a>
</p>

---

## 🌍 English Overview

**AetherForge Studio** is a single, self-contained AI creation suite that runs
on desktop and mobile with the same design language, the same model catalog and
the same behaviour everywhere.

It ships **no hardcoded model list**. On launch it looks for API credentials in
your existing OpenCode configuration, `.env` files and environment variables,
then asks the provider for its live catalog and classifies every entry into
**photo**, **video** or **text**. New models released by the provider appear in
the app without an update.

Anything that speaks the OpenAI-compatible API works out of the box:

| Provider | Photo | Video | Notes |
| --- | --- | --- | --- |
| **OpenRouter** | ✅ | ✅ | one key, hundreds of models |
| **Polza.ai** | ✅ | ✅ | FLUX 2.0 Pro, Kling, Veo, Sora |
| **Fal.ai** | ✅ | ✅ | fast serverless endpoints |
| **Black Forest Labs** | ✅ | — | FLUX family |
| **OpenAI** | ✅ | ✅ | GPT-Image, Sora |
| **Anthropic** | — | — | prompt enhancement (text) |
| **Google AI** | ✅ | ✅ | Imagen, Veo |
| **Replicate** | ✅ | ✅ | community models |
| **Custom gateway** | ✅ | ✅ | any `baseURL` + key |

### ✨ Key features

| | Feature | What it actually does |
| --- | --- | --- |
| 🔑 | **Zero-Config OpenCode Key Harvesting** | Reads `opencode.json`, `auth.json`, `.env`, `~/.config/opencode` and OS environment variables, extracts every `apiKey`/`baseURL` pair and validates it — no manual setup, no copy-paste of endpoints. |
| 🧠 | **Dynamic Model Discovery** | Live `/models` request on startup and on refresh; models are tagged with quality and price badges such as `Ideal` or `~$0.05` so you always see what a generation will cost. |
| 🖼️ | **Photo Studio** | Text-to-image, image-to-image with a reference upload, aspect-ratio presets, batch count, seed, negative prompt and a one-click **AI Prompt Enhancer** powered by a text model. |
| 🎬 | **Video Studio** | Text-to-video, duration/resolution presets, **first/last keyframe** conditioning, job polling with progress, built-in player and one-tap save to the gallery. |
| 🗂️ | **Unified Gallery** | Every result is stored locally with its prompt and parameters; preview, zoom, re-open, export and delete. |
| 🎨 | **Live Visual Customisation** | Light, dark and **AMOLED** themes, any accent colour, acrylic/Mica "glass" surfaces, adjustable corner radius — applied instantly, no restart. |
| 🌐 | **8 native languages** | English, Русский, Español, Deutsch, Français, 中文, 日本語, 한국어 — full UI translation, not machine placeholders. |
| 🔒 | **Local-first privacy** | Keys stay on your device (OS config dir / sandbox), requests go straight to the provider, no telemetry, no proxy server, no account. |

### Model catalog, explained

Every model card shows its family, modality and two tags:

```
FLUX 2.0 Pro        photo   Ideal · ~$0.05
Kling 2.5           video   Fast  · ~$0.21
```

* **Fast** — prioritises latency.
* **Ideal** — best quality for the price.
* **~$0.05** — estimated cost of one generation, taken from provider pricing
  metadata; shown before you spend anything.

### 🚀 Install

All installers are attached to every release:
**[Download the latest release](../../releases/latest)**

#### Windows 10 / 11

1. Download `AetherForge-Windows.zip`.
2. Unpack it anywhere (no administrator rights required).
3. Run `AetherForge-Windows-Setup.exe` for a normal install, or start the
   portable build from `AetherForgeStudio\AetherForgeStudio.exe`.

Prefer a guided setup? Clone the repo and run `installers\install_windows.bat` —
it creates a virtual environment, installs dependencies, generates the icons and
puts **AetherForge Studio** on your desktop and Start menu.

#### macOS 11+ (Intel & Apple Silicon)

1. Download `AetherForge-macOS-arm64.dmg` (M-series) or
   `AetherForge-macOS-x86_64.dmg` (Intel).
2. Open the DMG and drag **AetherForge Studio** into *Applications*.
3. First launch: right-click → **Open**, or clear the quarantine flag:

   ```bash
   xattr -dr com.apple.quarantine "/Applications/AetherForge Studio.app"
   ```

Source install: `bash installers/install_macos.command` builds a native
`AetherForge Studio.app` with an `.icns` icon.

#### Linux (X11 & Wayland)

1. Download `AetherForge-Linux-x86_64.zip` and unpack it.
2. Run the launcher from the unpacked folder:

   ```bash
   chmod +x AetherForgeStudio/AetherForgeStudio   # only if it is not executable yet
   ./AetherForgeStudio/AetherForgeStudio
   ```

   An `.AppImage` is published next to the zip whenever `appimagetool` is
   available on the build runner.

Source install: `bash installers/install_linux.sh` — installs system codecs,
creates a virtual environment and adds a desktop entry for GNOME, KDE and XFCE.

#### Android 8.0 – 16

1. Download `AetherForge-Android-Universal.apk` (one file for
   `arm64-v8a` **and** `armeabi-v7a`).
2. Open it on the phone and allow *Install unknown apps* when prompted.
3. Launch **AetherForge** and paste your key with **📋 Paste key from clipboard**
   or import `opencode.json` / `.env` through the system file picker.

#### iPhone / iPad (iOS 15 – 18+)

The IPA is unsigned — install it with your own Apple ID:

* **Sideloadly** (<https://sideloadly.io>): connect the iPhone, drag
  `AetherForge-iOS-15-to-18.ipa`, enter your Apple ID, press **Start**, then
  trust the developer profile in
  *Settings → General → VPN & Device Management*.
* **AltStore** (<https://altstore.io>): install AltStore via AltServer, then
  **My Apps → +** and pick the `.ipa`.
* **SideStore** (<https://sidestore.io>): computer-free installation with a
  weekly *Refresh All*.
* **TrollStore** (iOS 14.0–16.6.1 / 17.0 only): no signing, no expiry.

> ⏳ A free Apple ID signs the app for **7 days**; re-install to renew. Keys and
> the Files gallery survive, a paid developer account extends the signature to
> one year.

### 🏗️ Build from source

```bash
git clone https://github.com/iks5liv/AetherForge-Studio.git
cd AetherForge-Studio
```

**Desktop (Windows / macOS / Linux)**

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate     Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python main.py                      # run
python build_release.py             # native installer in ./release
```

**Android**

```bash
cd android_app
pip install "flet-cli==1.1.4"
flet build apk . --yes
# build/apk/*.apk  →  universal APK (arm64-v8a + armeabi-v7a)
```

**iOS**

```bash
cd mobile_app
pip install "flet==1.1.4" "flet-video==1.1.4"
flet build ipa . --yes
# build/ipa/Runner.xcarchive  →  wrap Runner.app into Payload/ to get the .ipa
```

### ☁️ Cloud builds (GitHub Actions)

| Workflow | Runners | Output |
| --- | --- | --- |
| `build-desktop.yml` | `windows-latest`, `ubuntu-22.04`, `macos-15-intel`, `macos-15` | `AetherForge-Windows.zip`, macOS `.app` + `.dmg` (Intel & arm64), `AetherForge-Linux-x86_64.zip` (+ `.AppImage` when available) |
| `build_android.yml` | `ubuntu-latest` | `AetherForge-Android-Universal.apk` |
| `build_ios.yml` | `macos-latest` | `AetherForge-iOS-15-to-18.ipa` |

Every workflow runs on `push` to `main`, on `workflow_dispatch`, and on any
`v*` tag. Pushing a tag creates a **GitHub Release** and uploads all installers
there automatically.

```bash
git tag v1.0.0
git push origin v1.0.0
```

### 🔐 Security & privacy

* No API key, token, `.env` file, database or local config is ever committed —
  see [`.gitignore`](.gitignore).
* Keys are read from your machine, stored in the OS-specific config directory
  (`%APPDATA%\AetherForge`, `~/Library/Application Support/AetherForge`,
  `~/.config/AetherForge`) or the iOS/Android app sandbox.
* Generation requests go **directly** from your device to the provider you
  configured. There is no intermediate server.
* The app never phones home: no analytics, no crash reporting, no accounts.

### 📁 Repository layout

```
AetherForge-Studio/
├── assets/                  # app_icon.png / .ico / .icns
├── core/                    # desktop engine: providers, discovery, harvester, i18n
├── ui/                      # desktop Qt UI (photo, video, gallery, settings)
├── installers/              # Windows / macOS / Linux one-click installers
├── main.py                  # desktop entry point
├── build_release.py         # PyInstaller + DMG/AppImage/EXE packaging
├── requirements.txt         # desktop runtime dependencies
├── android_app/             # Flet Android app (main.py, engine.py, pyproject.toml)
├── mobile_app/              # Flet iOS app (main.py, engine.py, pyproject.toml)
├── docs/                    # detailed desktop documentation
└── .github/workflows/       # desktop, Android and iOS build pipelines
```

**Tech stack:** Python 3.11+ · PySide6 + PySide6-Fluent-Widgets (desktop) ·
Flet 1.1.4 (Android / iOS) · httpx · Pillow · PyInstaller.

### 🩺 Troubleshooting

| Symptom | Fix |
| --- | --- |
| No models found | Press **Refresh**; verify the key in **Settings → Providers**, or paste the key again. |
| Provider returns 401/403 | The key is expired or lacks image/video permissions — create a new one. |
| Video shows a poster only | Install codecs: `gstreamer1.0-libav` + `ffmpeg` on Linux; macOS/Windows bundle their own. |
| "Unidentified developer" on macOS | Right-click → **Open**, or run the `xattr` command above. |
| iPhone app stops after a week | Free-Apple-ID signature expired — re-install the IPA. |

### 🤝 Contributing

Issues and pull requests are welcome. Please keep API keys, tokens and personal
config files out of commits, and describe which OS and provider you tested on.

### 📄 License

Released under the **MIT License** — see [LICENSE](LICENSE).
© 2026 AetherForge Studio.

---

## 🇷🇺 Описание на русском языке

**AetherForge Studio** — это единая студия для генерации фото и видео с помощью
нейросетей. Один и тот же дизайн, один и тот же каталог моделей и одинаковое
поведение на **Windows 10/11**, **macOS**, **Linux**, **Android** и **iPhone**.

Программа не содержит «зашитого» списка моделей. При запуске она находит ваши
ключи в конфигурации OpenCode, файлах `.env` и переменных окружения, запрашивает
у провайдера актуальный каталог и сама делит модели на **фото**, **видео** и
**текст**. Если провайдер выпустил новинку — она появится в приложении без
обновления программы.

### 🔑 Автоматический перехват ключей

Никакой ручной настройки:

* читаются `opencode.json`, `auth.json`, `.env`, папка `~/.config/opencode` и
  переменные окружения системы;
* из каждого файла извлекается пара `apiKey` + `baseURL`;
* ключ сразу проверяется запросом к провайдеру, и в интерфейсе появляется
  готовый к работе провайдер.

Если ключа нигде нет — его можно вставить из буфера (на iPhone и Android) или
импортировать конфиг через системный проводник.

### 🧠 Поддержка любых нейросетей

Работает со всем, что совместимо с OpenAI API: **OpenRouter**, **Polza.ai**,
**Fal**, **Replicate**, **Black Forest Labs** (FLUX 2.0 Pro), **OpenAI**
(GPT-Image, Sora), **Google AI** (Imagen, Veo), **Anthropic** (улучшение
промптов), **Kling**, **Runway**, **Luma** и собственные шлюзы.

Прямо в списке моделей видны две метки:

```
FLUX 2.0 Pro        фото    Ideal · ~$0.05
Kling 2.5           видео   Fast  · ~$0.21
```

* **Fast** — модель с минимальной задержкой.
* **Ideal** — лучшее качество за свои деньги.
* **~$0.05** — примерная стоимость одной генерации, чтобы не тратить деньги
  вслепую.

### 🖼️ Фотостудия

* Генерация по тексту (text-to-image).
* Генерация по референсу (image-to-image) с загрузкой исходного изображения.
* Соотношения сторон (9:16, 1:1, 16:9, 4:3), количество вариантов, seed,
  negative prompt, шаги и guidance — параметры строятся по метаданным модели.
* **Улучшение промпта** текстовой моделью одним нажатием: короткая идея
  превращается в подробное задание для картинки.

### 🎬 Видеостудия

* Создание ролика по текстовому описанию.
* Режим **первого и последнего кадра**: загрузите начальное и конечное
  изображение — модель построит движение между ними.
* Длительность, разрешение и формат выбираются в карточке модели.
* Задача ставится в очередь, прогресс виден в реальном времени.
* Встроенный плеер (H.264/MP4), сохранение в галерею и выгрузка в «Файлы» /
  «Фото» / любые приложения через системный share sheet.

### 🎨 Внешний вид и языки

* Темы: светлая, тёмная и **AMOLED** (чистый `#000000` — экономит батарею на
  OLED-экранах).
* Любой цвет акцента, «стеклянные» поверхности (Mica/Acrylic на Windows 11,
  blur на macOS), настраиваемые скругления — всё применяется сразу, без
  перезапуска.
* **8 языков интерфейса**: English, Русский, Español, Deutsch, Français, 中文,
  日本語, 한국어. Переводы полные, включая подсказки и сообщения об ошибках.

### 🗂️ Галерея

Все результаты складываются локально вместе с промптом и параметрами
генерации. Их можно открыть, увеличить, отправить повторно, экспортировать или
удалить. На телефонах галерея доступна ещё и через «Файлы» (папка
`Documents/AetherForge`).

### 📥 Установка

Все установщики лежат в разделе
**[Releases](../../releases/latest)**.

**Windows 10/11.** Скачайте `AetherForge-Windows.zip`, распакуйте и запустите
`AetherForge-Windows-Setup.exe` (обычная установка) либо переносную сборку
`AetherForgeStudio\AetherForgeStudio.exe`. Прав администратора не нужно. Либо клонируйте
репозиторий и запустите `installers\install_windows.bat` — установщик создаст
виртуальное окружение, поставит зависимости и добавит ярлык на Рабочий стол.

**macOS 11+.** Скачайте `AetherForge-macOS-arm64.dmg` (Apple Silicon) или
`AetherForge-macOS-x86_64.dmg` (Intel), перетащите приложение в *Applications*.
При первом запуске: правый клик → **Открыть** либо команда

```bash
xattr -dr com.apple.quarantine "/Applications/AetherForge Studio.app"
```

**Linux.** Скачайте `AetherForge-Linux-x86_64.zip`, распакуйте и запустите
`./AetherForgeStudio/AetherForgeStudio` (при необходимости сначала
`chmod +x AetherForgeStudio/AetherForgeStudio`). Если на раннере был доступен
`appimagetool`, рядом с zip публикуется готовый `.AppImage`. Или
`bash installers/install_linux.sh` — скрипт поставит кодеки, создаст окружение и
добавит ярлык в меню приложений (GNOME, KDE, XFCE; X11 и Wayland).

**Android 8.0–16.** Скачайте `AetherForge-Android-Universal.apk` — один файл для
всех процессоров (`arm64-v8a` и `armeabi-v7a`). Разрешите установку из
неизвестных источников, откройте приложение и нажмите
**«📋 Вставить ключ из буфера»** либо **«📂 Импортировать конфиг»**.

**iPhone / iPad (iOS 15–18+).** Файл `.ipa` не подписан — установите его своим
Apple ID:

* **Sideloadly** — подключите iPhone, перетащите `.ipa`, введите Apple ID,
  нажмите **Start**, затем доверьте профиль в
  *Настройки → Основные → VPN и управление устройством*;
* **AltStore** — установите AltStore через AltServer, затем
  **My Apps → +** и выберите `.ipa`;
* **SideStore** — установка без компьютера и еженедельное **Refresh All**;
* **TrollStore** — без подписи и без срока, но только на iOS 14.0–16.6.1 / 17.0.

> ⏳ Бесплатный Apple ID подписывает приложение на **7 дней**. По истечении срока
> просто установите `.ipa` заново — ключи и галерея сохранятся. Платный
> аккаунт разработчика продлевает подпись до года.

### 🔐 Безопасность

* Ключи, токены, `.env`, базы данных и локальные настройки **никогда** не
  попадают в репозиторий — они перечислены в `.gitignore`.
* Ключи хранятся только на вашем устройстве: в системной папке настроек или в
  песочнице приложения.
* Запросы идут напрямую от устройства к выбранному провайдеру, без
  промежуточного сервера.
* Телеметрии, аналитики и обязательной регистрации нет.

### 🛠️ Сборка из исходников

```bash
git clone https://github.com/iks5liv/AetherForge-Studio.git
cd AetherForge-Studio

# ПК
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py
python build_release.py        # установщик в ./release

# Android
cd android_app && pip install "flet-cli==1.1.4" && flet build apk . --yes

# iOS
cd mobile_app && pip install "flet==1.1.4" "flet-video==1.1.4" && flet build ipa . --yes
```

### ☁️ Сборка в облаке

Три workflow собирают всё автоматически при пуше в `main`, вручную из вкладки
**Actions** и по любому тегу `v*`:

| Workflow | Что собирает |
| --- | --- |
| `build-desktop.yml` | Windows `.zip`, macOS `.app`/`.dmg` (Intel и Apple Silicon), `AetherForge-Linux-x86_64.zip` (+ `.AppImage`, если доступен) |
| `build_android.yml` | `AetherForge-Android-Universal.apk` |
| `build_ios.yml` | `AetherForge-iOS-15-to-18.ipa` |

По тегу создаётся **GitHub Release**, куда автоматически прикрепляются все
установщики:

```bash
git tag v1.0.0
git push origin v1.0.0
```

### 🩺 Если что-то не работает

| Симптом | Что делать |
| --- | --- |
| Модели не появились | Нажмите **Обновить**, проверьте ключ в настройках провайдера. |
| Ошибка 401/403 | Ключ истёк или не имеет доступа к изображениям/видео — создайте новый. |
| Видео показывает только постер | Установите кодеки: `gstreamer1.0-libav` и `ffmpeg` в Linux. |
| macOS: «Неизвестный разработчик» | Правый клик → **Открыть** или команда `xattr` выше. |
| iPhone: приложение перестало запускаться | Истекла подпись (7 дней) — установите `.ipa` заново. |

### 📄 Лицензия

Проект распространяется по лицензии **MIT** — см. [LICENSE](LICENSE).
© 2026 AetherForge Studio.

<p align="center">
  <sub>Made with Python, PySide6 and Flet · AetherForge Studio</sub>
</p>
