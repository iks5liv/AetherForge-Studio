# AetherForge Mobile (Android)

Мобильная версия AetherForge Studio на **Python + Flet (Material 3)**: генерация
изображений и видео через OpenRouter, Polza.ai, fal.ai, Black Forest Labs,
Replicate, Google AI, OpenAI и любой OpenAI-совместимый шлюз.

Один универсальный APK: **arm64-v8a + armeabi-v7a**, Android **8.0+**
(`minSdk 26`, `targetSdk 35`).

---

## Что внутри

| Файл | Назначение |
| --- | --- |
| `main.py` | Весь UI: нижняя навигация, экраны «Фото», «Видео», «Галерея», «Ключи», «Настройки», выбор модели, просмотр фото/видео, сохранение и «Поделиться» |
| `engine.py` | Провайдеры, поиск ключей, каталог моделей с качеством/ценой, генерация и асинхронный polling, скачивание, сохранение в галерею телефона |
| `pyproject.toml` | Метаданные приложения, зависимости, разрешения, `minSdk`/`targetSdk`, ABI, иконка |
| `assets/icon.png` | Иконка лаунчера (1024×1024, адаптивная на Android) |
| `build_android_apk.bat` | Сборка APK в один клик на Windows |
| `build_android.py` | Драйвер сборки: обходит не-ASCII пути и отсутствие symlink-прав Windows |
| `../.github/workflows/build_android.yml` | Бесплатная сборка APK в GitHub Actions |

Зависимости: `flet==1.1.4`, `flet-video==1.1.4`, `httpx`; на Android дополнительно
`pyjnius==1.9.0` (мост к `MediaStore`). `Pillow` не требуется.

---

## Запуск на компьютере (для разработки)

```bat
cd android_app
py -3 -m pip install "flet==1.1.4" "flet-video==1.1.4" "httpx>=0.28.1"
flet run
```

На Windows `flet` может быть не в `PATH`; тогда:

```bat
py -3 -c "import sys; from flet.cli import main; sys.exit(main())" run
```

---

## Сборка APK локально (Windows)

### Вариант 1 — скрипт

Дважды щёлкните `build_android_apk.bat` (или запустите из консоли). Скрипт:

1. проверит Python 3.12 и наличие Git;
2. при необходимости установит `flet-cli==1.1.4`;
3. запустит `build_android.py`, который вызовет `flet build apk`;
4. если путь к проекту содержит не-ASCII символы (например,
   `C:\приложения для генерации`), исходники автоматически копируются в
   `C:\Users\Public\AetherForgeBuild\android_app` — Gradle не умеет собирать
   такие пути;
5. если Windows не разрешает symlink (нет режима разработчика), драйвер
   убирает неиспользуемый каталог `windows/` из сгенерированного
   Flutter-проекта и вызывает `flutter build apk` напрямую;
6. скопирует результат в `dist\AetherForge-Android-Universal.apk`.

Итог всегда лежит рядом с исходниками: `android_app\dist\AetherForge-Android-Universal.apk`.

### Вариант 2 — вручную

```bat
cd android_app
py -3.12 -m pip install --upgrade "flet-cli==1.1.4"
py -3.12 -c "import sys; from flet.cli import main; sys.exit(main())" build apk . --yes --python-version 3.12
```

Готовый файл:

```
android_app\build\apk\AetherForge-Android-Universal.apk
```

> На Windows без включённого режима разработчика и на путях с кириллицей
> штатная команда `flet build` упадёт — используйте `build_android_apk.bat`
> или `py -3.12 build_android.py`.

### Что нужно для первой сборки

* Python **3.12** (именно эта версия Python бандлится внутрь APK —
  для неё у Flet есть готовые wheel-пакеты под оба ABI).
* **Git for Windows** в `PATH` (`https://git-scm.com/download/win`). Flutter,
  который Flet скачивает сам, без Git не определяет версию движка и падает с
  `Unable to determine engine version`. Проверка: `git --version`.
* Интернет и **10–15 ГБ** свободного места: Flet скачивает Flutter 3.47.9,
  JDK 17, Android SDK и NDK (~2 ГБ), плагин `flet-video` — ещё и libmpv под
  обе ABI. Android Studio не нужна.
* Первая сборка занимает 30–90 минут (скачивание NDK и Gradle-зависимостей),
  повторные — 3–10 минут.

Пути с кириллицей и без прав на symlink обрабатываются автоматически
(`build_android.py`). Если хочется собрать вручную без драйвера — используйте
ASCII-путь, например `C:\AetherForge\android_app`.

### Установка на телефон

```bat
adb install -r "dist\AetherForge-Android-Universal.apk"
```

Или скопируйте APK на телефон и откройте его, разрешив установку из
неизвестных источников. APK подписан debug-ключом — для Google Play нужен
свой upload-keystore (ниже).

### Подпись для Google Play

```bat
keytool -genkey -v -keystore upload-keystore.jks -storetype JKS ^
  -keyalg RSA -keysize 2048 -validity 10000 -alias upload

set FLET_ANDROID_SIGNING_KEY_STORE=C:\path\upload-keystore.jks
set FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD=********
set FLET_ANDROID_SIGNING_KEY_PASSWORD=********
set FLET_ANDROID_SIGNING_KEY_ALIAS=upload

flet build apk . --yes
```

Для магазина предпочтителен `flet build aab . --yes`.

---

## Сборка в облаке (GitHub Actions, бесплатно)

Репозиторий должен содержать папку `android_app` **и** файл
`.github/workflows/build_android.yml` в корне.

1. Создайте репозиторий на GitHub (можно приватный).
2. Загрузите проект, сохранив структуру:

```
.github/workflows/build_android.yml
android_app/main.py
android_app/engine.py
android_app/pyproject.toml
android_app/assets/icon.png
android_app/build_android_apk.bat
android_app/README.md
```

3. На GitHub откройте **Actions → Build Android APK → Run workflow**.
4. Через 20–40 минут скачайте артефакт
   **AetherForge-Android-Universal** (внутри `AetherForge-Android-Universal.apk`).

Workflow также запускается автоматически при push в `main`, если менялись
файлы в `android_app/`. JDK 17 и Android SDK на раннере уже есть; Flutter
Flet ставит сам, а кэш `~/flutter` ускоряет повторные сборки.

---

## Ключи API

Приложение умеет:

* **Искать ключи автоматически**: `/storage/emulated/0/Download`,
  `Documents`, `Android/media`, `Android/data`, `~/.config/opencode/`,
  `.env`, переменные окружения, Termux-пути, а также собственные сохранённые
  ключи. Найденные ключи проверяются по префиксу и попадают в список
  провайдеров.
* **Добавлять вручную**: экран «Ключи» → «Добавить ключ». Провайдер можно
  выбрать или оставить «Авто» — тогда он определится по префиксу ключа
  (`sk-or-…`, `pza…`, `bfl-…`, `AIza…`, `r8_…` и т.д.) либо по URL шлюза.

> **Android 11+ и доступ к файлам.** Scoped storage не даёт приложению читать
> `Download`/`Documents`/Termux, пока пользователь не включит «Доступ ко всем
> файлам». На экране «Ключи» для этого есть карточка **«Доступ к файлам»** с
> кнопкой, которая открывает системный переключатель
> `Settings → Special app access → All files access → AetherForge Mobile`.
> После включения вернитесь в приложение и нажмите «Найти ключи» ещё раз.
> На Android 8–10 автопоиск работает сразу. Если разрешение не нужно —
> ручное добавление ключа работает всегда.

Ключи, добавленные вручную, сохраняются в приватной папке приложения
(`keys.json`, base64-обфускация). Это **не шифрование**: не передавайте файл
посторонним и не делайте backup на чужое устройство.

---

## Разрешения и Google Play

В `pyproject.toml` включены:

* `INTERNET` — запросы к API;
* `READ_MEDIA_IMAGES`, `READ_MEDIA_VIDEO` — по требованию ТЗ (просмотр
  медиатеки);
* `WRITE_EXTERNAL_STORAGE` с `maxSdkVersion="28"` — только Android 8–9;
* `MANAGE_EXTERNAL_STORAGE` — «Доступ ко всем файлам» для автопоиска ключей в
  `Download`/`Documents`/Termux на Android 11+.

Сохранение результатов и выбор референса работают через `MediaStore` и
системный файловый пикер (SAF), поэтому для текущего функционала
`READ_MEDIA_*` не обязательны. Перед публикацией в Google Play удалите эти две
строки: политика **Photo and Video Permissions** отклоняет приложения,
запрашивающие широкий доступ к медиатеке, если достаточно системных пикеров.
`MANAGE_EXTERNAL_STORAGE` тоже подлежит декларации в Play Console (All files
access) и одобряется только файловым менеджерам; для APK, который
устанавливают вручную, ограничений нет.

---

## Возможности UI

* Нижняя навигация: 🎨 Фото · 🎬 Видео · 🖼️ Галерея · 🔑 Ключи · ⚙️ Настройки.
* Компактный выбор модели в BottomSheet: поиск, фильтры «Все / FLUX / Видео /
  Быстрые», строки «Модель · Качество · Цена».
* Промпт: вставка из буфера, AI-улучшение, референс из галереи.
* Форматы: `9:16`, `1:1`, `16:9`, `4:3`; для фото — 1–4 изображения, для
  видео — 5 или 10 секунд.
* Прогресс генерации с отменой; результат открывается в зумируемом просмотрщике
  (фото) или встроенном плеере (видео).
* «Сохранить в Галерею телефона» (MediaStore) и «Поделиться».
* Темы: Системная, Светлая, Тёмная, AMOLED Чёрная; 8 акцентных цветов.
* Языки: Русский, English, Español, Deutsch, Français, 中文 (简体), 日本語,
  한국어.

---

## Проверено на Android

Приложение прогнано на эмуляторе **BlueStacks 5, Android 11 (API 30), x86_64**
(для этого собиралась тестовая сборка с `target_arch = ["x86_64"]` — в
универсальном APK только ARM, на x86-эмуляторе он не запустится):

| Сценарий | Результат |
| --- | --- |
| Установка и запуск | ✅ `adb install`, Activity стартует, Python-часть загружается |
| Добавление ключа Polza.ai вручную | ✅ ключ сохраняется, каталог моделей подгружается live |
| Автопоиск ключей на Android 11 | ✅ «Доступ ко всем файлам» → ключ найден в `/storage/emulated/0/Download/opencode.json` |
| Каталог моделей | ✅ 33 фото + 25 видео, цены и качество, поиск и фильтры |
| Генерация фото | ✅ `Flux-2 Pro` (~$0.062), результат 1:1 за ~20 с |
| Сохранение в галерею телефона | ✅ `/sdcard/Pictures/AetherForge/AetherForge_20261128_205820.jpg` |
| «Поделиться» | ✅ системный share sheet с превью |
| Галерея и просмотрщик | ✅ миниатюра, полноэкранный просмотр |
| Темы и языки | ✅ AMOLED Чёрная и переключение на английский на устройстве; все 8 локалей заполнены (проверено по ключам) |
| Статус-бар / safe area | ✅ заголовки не заезжают под часы и вырез |

Не проверялись на устройстве: воспроизведение видео (генерация видео у Polza
стоит от ~$0.21 — не тратили бюджет) и установка на реальный ARM-телефон.
Логика видео использует тот же движок, что и фото, а плеер — `flet-video`
(libmpv для `arm64-v8a` и `armeabi-v7a` уже упакован в APK).

---

## Известные ограничения

* Сохраняется один последний результат на вкладку (история — в «Галерее»).
* Цены в каталоге приводятся к USD по ориентировочным курсам и могут
  отличаться от биллинга провайдера; для видео цена делится на длительность,
  если провайдер её указывает.
* Видео воспроизводится через `flet-video`; на очень старых прошивках
  аппаратный декодер может не открыть редкий кодек — файл всё равно можно
  сохранить и открыть системным плеером.
* Часть провайдеров (например, BFL) ограничивает размер входного изображения —
  ошибка API показывается в статусе генерации.
* Провайдеры без публичного каталога моделей показывают встроенный список
  fallback-моделей.

---

## Диагностика

| Симптом | Решение |
| --- | --- |
| `flet` не найден | `py -3 -m pip install "flet-cli==1.1.4"` и запуск через `py -3 -c "..."` |
| `Unable to determine engine version` | установить Git for Windows и перезапустить консоль |
| `Building with plugins requires symlink support` | включить режим разработчика: `start ms-settings:developers` → «Режим разработчика» (нужны права администратора), либо собрать в облаке |
| Ошибка Flutter/Android SDK | повторить с `--yes`, проверить диск и сеть; можно задать `ANDROID_HOME` |
| Gradle: нехватка памяти | закрыть лишнее, повторить; при необходимости `--flutter-build-args=--no-daemon` |
| APK не устанавливается | удалить старую версию (`adb uninstall com.aetherforge.mobile`) |
| Нет моделей | проверить ключ, нажать ↻ на экране студии; посмотреть ошибку внизу списка |
| Не сохраняется в галерею | на Android 8–9 разрешить доступ к памяти; на 10+ проверить свободное место |
