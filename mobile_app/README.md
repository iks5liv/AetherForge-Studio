# AetherForge Mobile — iOS 15 … iOS 18+

Мобильная AI-студия фото и видео на Flet/Python: генерация изображений и
роликов, каталог моделей с ценами, 8 языков, темы (включая AMOLED), галерея в
приложении «Файлы» и нативное сохранение в «Фото».

> Проект состоит из двух Python-файлов (`main.py` + `engine.py`), поэтому его
> легко читать, переносить и собирать. Никакого Android/JNI-кода здесь нет.

---

## Содержание

- [Возможности](#возможности)
- [Структура](#структура)
- [Сборка](#сборка)
  - [Вариант A — GitHub Actions (бесплатно, без Mac)](#вариант-a--github-actions-бесплатно-без-mac)
  - [Вариант B — локально на macOS](#вариант-b--локально-на-macos)
- [Как установить AetherForge на iPhone (iOS 15 — iOS 18+)](#как-установить-aetherforge-на-iphone-ios-15--ios-18)
  - [Способ 1 — с компьютера: Sideloadly / AltStore](#способ-1--с-компьютера-sideloadly--altstore)
  - [Способ 2 — без компьютера: SideStore / Scarlet / TrollStore](#способ-2--без-компьютера-sidestore--scarlet--trollstore)
- [Первый запуск](#первый-запуск)
- [Где лежат результаты](#где-лежат-результаты)
- [Ограничения](#ограничения)
- [Решение проблем](#решение-проблем)
- [English guide](#english-guide)

---

## Возможности

| Раздел | Что умеет |
| --- | --- |
| **Фото** | 33+ модели (FLUX, SDXL, Ideogram, Recraft…), выбор соотношения сторон, до 4 изображений, референс из «Файлов», negative prompt, улучшение промпта текстовой моделью |
| **Видео** | 25+ моделей (Kling, Hailuo, Wan, Veo, Sora…), 5/10 секунд, 720p, плеер H.264 с автозапуском **без звука** и переключателем громкости |
| **Галерея** | Все результаты в `Documents/AetherForge`, зум, удаление, «В Файлы», «В Фото», Share Sheet |
| **Ключи** | 📋 вставка из буфера iPhone с автоопределением провайдера, 📂 импорт `opencode.json` / `.env` из «Файлов» или iCloud, ручное добавление, сканирование песочницы |
| **Настройки** | 8 языков, 4 темы (AMOLED `#000000` для Pro/Pro Max), 8 акцентов, очистка галереи |

Провайдеры: OpenRouter, Polza.ai, fal.ai, Black Forest Labs, Replicate,
OpenAI, Google AI, OpenCode Zen и любой OpenAI-совместимый шлюз.

## Структура

```
mobile_app/
├── main.py                 # UI: 5 вкладок, SafeArea, клавиатура, плеер, импорт ключей
├── engine.py               # сеть, каталог моделей, генерация, файлы, парсинг конфигов
├── pyproject.toml          # Flet-конфигурация iOS (bundle id, Info.plist, iOS 15)
├── assets/
│   ├── icon.png            # 1024×1024 иконка приложения
│   └── app_icon.png
└── README.md
.github/workflows/
└── build_ios.yml           # сборка unsigned .ipa на macos-latest
```

## Технические детали iOS

| Требование | Как реализовано |
| --- | --- |
| SafeArea для Dynamic Island / Home Indicator | `ft.SafeArea(avoid_intrusions_top/bottom/left/right=True)` — в Flet 1.x это и есть `top/bottom/left/right=True`; `maintain_bottom_view_padding=False`, чтобы клавиатура поднимала форму |
| Клавиатура не скрывает «Создать» | `scroll=ft.ScrollMode.ADAPTIVE` в `_screen()` + автоскролл к кнопке по `ScrollKey` при фокусе поля промпта |
| 60/120 FPS | `CADisableMinimumFrameDurationOnPhone = true` в `Info.plist` (ProMotion) + Material 3 |
| Скругления 16/20 | поля и чипы — 16, карточки — 20 |
| AMOLED `#000000` | тема `amoled` (`surface`, `scaffold_bgcolor` = `#000000`) |
| Песочница | `FLET_APP_STORAGE_DATA`, `FLET_APP_STORAGE_CACHE`, `~/Documents` — никаких `/sdcard` и `/storage/emulated/0` |
| Сохранение в «Фото»/«Файлы» | `FilePicker.save_file(src_bytes=…)` (UIDocumentPicker) + `ft.Share` / `page.share` (Save Image / Save Video) |
| Ключ из буфера | `page.get_clipboard()` (Flet 0.25) или `ft.Clipboard` (Flet 1.x) → `engine.credentials_from_clipboard()` с автоопределением провайдера |
| Импорт конфига | `FilePicker.pick_files(with_data=True)` → `engine.config_credentials_from_bytes()` (`opencode.json`, `.env`, YAML, TOML) |
| Хранение ключей | `page.client_storage` / `ft.SharedPreferences` (NSUserDefaults) + `keys.json` в контейнере |
| Видео H.264 | `flet_video.Video(autoplay=True, muted=True, volume=0)`; в Flet 1.x `ft.Video` отсутствует — плеер поставляется пакетом `flet-video` |

## Сборка

`pyproject.toml` намеренно повторяет согласованный набор зависимостей
(`flet`, `httpx`, `pillow`). Плеер живёт в расширении `flet-video`, поэтому оно
объявлено отдельно в `[tool.flet.ios].dependencies` — так `flet build`
вкладывает его в `Runner.app`, а `[project].dependencies` остаётся неизменным.

`flet build ipa` без provisioning profile сам передаёт Flutter флаг
`--no-codesign` и создаёт `.xcarchive`. Workflow упаковывает
`Runner.app` в `Payload/` и получает `.ipa`, который подписывается уже на
iPhone (Sideloadly / SideStore / TrollStore).

### Вариант A — GitHub Actions (бесплатно, без Mac)

1. Создайте репозиторий и загрузите проект:

   ```bash
   git init
   git add .
   git commit -m "AetherForge iOS"
   git branch -M main
   git remote add origin https://github.com/<ваш-логин>/aetherforge-ios.git
   git push -u origin main
   ```

2. Откройте **Actions → Build iOS IPA (unsigned, iOS 15-18) → Run workflow**.
3. Дождитесь зелёной галочки (~15–25 минут) и скачайте артефакт
   **AetherForge-iOS-unsigned** — внутри
   `AetherForge-iOS-15-to-18.ipa` и `.sha256`.
4. Чтобы получить файл ещё и в **Releases**:

   ```bash
   git tag ios-v1.0.0
   git push origin ios-v1.0.0
   ```

Секреты и Apple-сертификаты не нужны: подпись выполняется на устройстве.

### Вариант B — локально на macOS

```bash
xcode-select --install
brew install python@3.12 cocoapods

python3.12 -m venv .venv
source .venv/bin/activate
pip install "flet==1.1.4" "flet-video==1.1.4" "httpx>=0.27.0" "pillow>=10.4.0"

cd mobile_app
flet build ipa . --yes --python-version 3.12
```

Результат: `build/ipa/Runner.xcarchive`. Упакуйте его в `.ipa`:

```bash
mkdir -p Payload
cp -R build/ipa/Runner.xcarchive/Products/Applications/Runner.app Payload/
zip -qry AetherForge-iOS-15-to-18.ipa Payload
```

## Как установить AetherForge на iPhone (iOS 15 — iOS 18+)

`.ipa` из GitHub Actions **не подписан**. Это нормально: Apple разрешает
установку приложений со стороны, если их подпишет ваш Apple ID (бесплатный
подходит) или инструмент вроде TrollStore. Ниже два рабочих пути.

### Способ 1 — с компьютера: Sideloadly / AltStore

Нужны: Windows 10/11 или macOS, кабель Lightning/USB-C, iTunes (на Windows —
из Microsoft Store) или Finder (на macOS), бесплатный Apple ID.

**Sideloadly (проще всего)**

1. Скачайте Sideloadly с <https://sideloadly.io> и установите.
2. Подключите iPhone кабелем. На телефоне нажмите **«Доверять этому
   компьютеру»** и введите код-пароль.
3. Перетащите `AetherForge-iOS-15-to-18.ipa` в окно Sideloadly.
4. В поле **Apple ID** введите свой Apple ID. Пароль — обычный или
   app-specific password, если включена двухфакторная аутентификация
   (создаётся на appleid.apple.com → «Пароли приложений»).
5. Нажмите **Start**. Sideloadly подпишет приложение вашим сертификатом
   и установит его.
6. На iPhone откройте **Настройки → Основные → VPN и управление устройством →
   Подпись разработчика «ваш Apple ID» → Доверять**.
7. Запустите **AetherForge** с домашнего экрана.

**AltStore**

1. Установите AltServer на компьютер с <https://altstore.io>.
2. Подключите iPhone, в трее AltServer выберите **Install AltStore → ваш iPhone**,
   введите Apple ID.
3. На iPhone: **Настройки → Основные → VPN и управление устройством → Доверять**.
4. Откройте AltStore → **My Apps → +** → выберите `.ipa` из «Файлов».
5. Обновление подписи — по Wi-Fi через AltServer (AltStore → Refresh All).

> ⏳ Бесплатный Apple ID подписывает приложение на **7 дней**. Когда срок
> истечёт, приложение перестанет запускаться — просто повторите установку
> (ключи и галерея в «Файлах» сохранятся). Платный Apple Developer Program
> ($99/год) продлевает подпись до 1 года.

### Способ 2 — без компьютера: SideStore / Scarlet / TrollStore

**SideStore** (подпись вашим Apple ID, обновление с телефона)

1. Установите SideStore по инструкции <https://sidestore.io> (первый раз
   удобнее через AltServer или готовый pairing file).
2. В SideStore: **My Apps → + → Import** → выберите
   `AetherForge-iOS-15-to-18.ipa` из «Файлов».
3. Разрешите VPN-профиль SideStore (он нужен для локальной переподписи) и
   нажмите **Install**.
4. Доверьте профиль в **Настройки → Основные → VPN и управление устройством**.
5. Раз в 7 дней открывайте SideStore и нажимайте **Refresh All**.

**Scarlet** (установка из Safari)

1. Откройте <https://usescarlet.com> в Safari на iPhone и установите Scarlet
   (появится иконка на домашнем экране).
2. Запустите Scarlet → **+ / Import** → выберите `.ipa` из «Файлов».
3. Нажмите **Install**. Scarlet подпишет приложение и установит его.
4. При запросе доверьте сертификат в
   **Настройки → Основные → VPN и управление устройством**.

**TrollStore** (без подписи и без срока, только уязвимые версии iOS)

1. TrollStore работает на iOS **14.0–16.6.1 / 17.0** (и некоторых бетах).
   На iOS 17.1+ и iOS 18 он **недоступен** — используйте Sideloadly/SideStore.
2. Установите TrollStore по инструкции <https://ios.cfw.guide/installing-trollstore/>.
3. Откройте `.ipa` в «Файлах» → **Поделиться → TrollStore**, либо в TrollStore
   нажмите **+** и выберите файл.
4. Подпись не нужна, приложение работает, пока вы его не удалите.

> ⚠️ «Неподписанный» `.ipa` нельзя открыть двойным щелчком на iPhone —
> его обязательно нужно установить одним из способов выше.

## Первый запуск

1. Скопируйте API-ключ (например, в Telegram или Safari): `pza_…`,
   `sk-or-v1-…`, `bfl-…`, `fal-…`, `sk-proj-…`, `r8_…`.
2. Откройте вкладку **Ключи**.
3. Нажмите **«📋 Вставить ключ из буфера iPhone»** — приложение само определит
   провайдера (OpenRouter, Polza, BFL, fal, OpenAI, Replicate) и подставит
   Base URL. Для незнакомого ключа откроется окно, где нужно указать
   провайдера и Base URL.
4. Либо нажмите **«📂 Импортировать конфиг»** и выберите `opencode.json`,
   `.env`, `config.yaml` или `.toml` из «Файлов»/iCloud Drive — ключи и
   `baseURL` импортируются автоматически.
5. Ключи сохраняются в `NSUserDefaults` (`page.client_storage`) и в
   `keys.json` внутри контейнера приложения — они не покидают устройство.

## Где лежат результаты

| Действие | Куда попадает файл |
| --- | --- |
| Генерация | `Documents/AetherForge` → **Файлы → На моём iPhone → AetherForge** |
| **«В Файлы»** | системный `UIDocumentPicker` (Файлы, iCloud Drive, «На моём iPhone») |
| **«В Фото»** | Share Sheet → **Save Image / Save Video** → приложение «Фото» |
| **«Поделиться»** | любые приложения: Messages, Telegram, AirDrop, Instagram… |

Видео — MP4/H.264. Плеер запускается **без звука**, чтобы не прерывать музыку
в наушниках; кнопка с динамиком включает звук. Внизу — «В Файлы», «В Фото»,
«Поделиться».

## Ограничения

- **Срок подписи.** Бесплатный Apple ID — 7 дней, платный — 1 год.
  TrollStore — бессрочно, но только на уязвимых версиях iOS.
- **Фото.** iOS не позволяет тихо писать в медиатеку: сохранение идёт через
  системный share sheet (пункт «Save Image/Save Video»). Это поведение Apple,
  а не ограничение приложения.
- **Фоновый звук.** Плеер стартует muted; на некоторых версиях iOS системный
  видеоплеер всё равно ставит музыку на паузу, пока открыт экран результата.
- **Видео-модели** платные (обычно от $0.20 за ролик) — проверяйте цену в
  карточке модели перед генерацией.
- `deployment_target = "15.0"` в `pyproject.toml` — декларация для новых
  версий Flet; в Flet 1.1.x минимум берётся из шаблона Flutter (iOS 13+).
  Код использует только API iOS 15+, поэтому на всех актуальных iPhone
  приложение работает одинаково.

## Решение проблем

| Симптом | Что делать |
| --- | --- |
| `Runner.app was not produced` в Actions | Повторите запуск; проверьте, что в `mobile_app/` есть `pyproject.toml` и `main.py` |
| «Не удалось проверить приложение» | Профиль не подтверждён: Настройки → Основные → VPN и управление устройством → Доверять |
| Приложение «вылетает» через 7 дней | Истекла подпись: переустановите `.ipa` (данные сохраняются) |
| Ключ не определяется | Нажмите «Добавить ключ» и укажите Base URL вручную, например `https://api.example.com/v1` |
| «Импорт конфига» не видит файл | В документ-пикере выберите «На моём iPhone» / iCloud Drive; формат: `.json`, `.env`, `.yaml`, `.toml` |
| Видео без картинки | Проверьте, что в сборке есть `flet_video` (workflow устанавливает его и объявляет в `pyproject.toml`) |
| Нет звука в видео | Так задумано: нажмите кнопку динамика в плеере |

---

# English guide

AetherForge Mobile is an AI photo & video studio built with Flet/Python for
**iOS 15 through iOS 18+**. Two source files, no Android code, no jailbreak.

## Build

### Option A — GitHub Actions (free, no Mac)

1. Push the repository to GitHub.
2. **Actions → Build iOS IPA (unsigned, iOS 15-18) → Run workflow**.
3. Download the **AetherForge-iOS-unsigned** artifact — it contains
   `AetherForge-iOS-15-to-18.ipa`.
4. For a GitHub Release: `git tag ios-v1.0.0 && git push origin ios-v1.0.0`.

No Apple certificate or secret is required. `flet build ipa` runs Flutter with
`--no-codesign`, and the workflow wraps `Runner.app` into `Payload/`.

### Option B — locally on macOS

```bash
brew install python@3.12 cocoapods
python3.12 -m venv .venv && source .venv/bin/activate
pip install "flet==1.1.4" "flet-video==1.1.4" "httpx>=0.27.0" "pillow>=10.4.0"
cd mobile_app && flet build ipa . --yes --python-version 3.12
```

Then zip `build/ipa/Runner.xcarchive/Products/Applications/Runner.app` into
`Payload/Runner.app` inside `AetherForge-iOS-15-to-18.ipa`.

## How to install AetherForge on iPhone (iOS 15 — iOS 18+)

### Method 1 — with a computer: Sideloadly / AltStore

1. Install Sideloadly (<https://sideloadly.io>) or AltServer
   (<https://altstore.io>) on Windows or macOS.
2. Connect the iPhone, tap **Trust This Computer**, enter the passcode.
3. Sideloadly: drag the `.ipa` into the window, enter your Apple ID (a free one
   works; use an app-specific password if 2FA is on), press **Start**.
   AltStore: install AltStore on the phone, then **My Apps → + → pick the .ipa**.
4. On the iPhone open **Settings → General → VPN & Device Management → Developer
   App “your Apple ID” → Trust**.
5. Launch **AetherForge** from the Home Screen.

> ⏳ A free Apple ID signs the app for **7 days**. Re-install to renew; keys and
> Files gallery survive. A paid Apple Developer account extends it to 1 year.

### Method 2 — no computer: SideStore / Scarlet / TrollStore

- **SideStore** (<https://sidestore.io>): install SideStore once, then
  **My Apps → + → Import** the `.ipa`, allow its VPN profile and tap Install.
  Refresh All every 7 days.
- **Scarlet** (<https://usescarlet.com>): install from Safari, open,
  **Import → select the .ipa → Install**, then trust the certificate in
  Settings → General → VPN & Device Management.
- **TrollStore** (iOS 14.0–16.6.1 / 17.0 only): open the `.ipa` with TrollStore
  or tap **+** inside it. No signing, no expiry. Not available on iOS 17.1+.

## First run

1. Copy an API key (`pza_…`, `sk-or-v1-…`, `bfl-…`, `fal-…`, `sk-proj-…`,
   `r8_…`) to the iPhone clipboard.
2. Open **Keys → 📋 Paste key from iPhone clipboard** — the provider and base URL
   are detected automatically.
3. Or **📂 Import config** and pick `opencode.json` / `.env` / YAML / TOML from
   Files or iCloud Drive.
4. Keys are stored in NSUserDefaults (`page.client_storage`) plus a sandbox
   `keys.json`; they never leave the device.

## Where results go

- **Files → On My iPhone → AetherForge** (in-app gallery).
- **Save to Files** uses the native document picker.
- **Save to Photos** / **Share** open the iOS share sheet; choose *Save Image*
  or *Save Video* to write to Photos.

## Known limits

- Unsigned IPAs must be signed on-device; free Apple ID builds expire in 7 days.
- Photos are written via the system share sheet (iOS has no silent library write
  without a permission prompt).
- Video models are paid; the price is shown on every model card.

## License / notes

Use only API keys you own. Generated media belongs to you; model licences may
add restrictions — check the provider's terms before commercial use.
