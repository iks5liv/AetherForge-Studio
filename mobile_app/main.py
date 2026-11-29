"""AetherForge Mobile - Material 3 UI for iOS 15 - iOS 18+ (Flet).

One file, five bottom tabs: Photo, Video, Gallery, Keys, Settings.

iOS specifics handled here:

* the whole shell is wrapped in ``ft.SafeArea`` so the Dynamic Island, the
  notch and the Home Indicator never cover content;
* keys arrive from the iPhone clipboard (``UIPasteboard``) or from the
  system document picker (Files / iCloud Drive), and are persisted in
  ``page.client_storage`` / ``SharedPreferences`` (NSUserDefaults);
* results are exported through the native "Save to Files" sheet with bytes
  and through the iOS share sheet (Save Image / Save Video → Photos);
* generated ``.mp4`` files play in a muted-by-default player with a sound
  toggle, so background audio from Music/Podcasts is not interrupted.

All network work lives in :mod:`engine`; nothing here references Android.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import flet as ft

try:  # The video player is a separate Flet extension.
    import flet_video as fv
except Exception:  # noqa: BLE001 - app still works without playback
    fv = None  # type: ignore[assignment]

import engine

# ---------------------------------------------------------------------------
# Localisation
# ---------------------------------------------------------------------------

LANGUAGES = [
    ("ru", "Русский"),
    ("en", "English"),
    ("es", "Español"),
    ("de", "Deutsch"),
    ("fr", "Français"),
    ("zh", "中文 (简体)"),
    ("ja", "日本語"),
    ("ko", "한국어"),
]

STRINGS: dict[str, dict[str, str]] = {}

STRINGS["ru"] = {
    "tab_photo": "Фото",
    "tab_video": "Видео",
    "tab_gallery": "Галерея",
    "tab_keys": "Ключи",
    "tab_settings": "Настройки",
    "generate": "Создать",
    "generating": "Создаю…",
    "cancel": "Отменить",
    "save_phone": "В галерею",
    "share": "Поделиться",
    "close": "Закрыть",
    "delete": "Удалить",
    "clear": "Очистить",
    "refresh": "Обновить",
    "add": "Добавить",
    "search": "Поиск",
    "all": "Все",
    "error": "Ошибка",
    "done": "Готово",
    "paste": "Вставить",
    "enhance": "AI-улучшить",
    "enhancing": "Улучшаю…",
    "copy": "Копировать",
    "prompt": "Описание",
    "prompt_hint": "Опишите, что хотите создать…",
    "reference": "Референс",
    "add_reference": "Добавить фото",
    "remove_reference": "Убрать",
    "aspect": "Формат",
    "model": "Модель",
    "quality": "Качество",
    "price": "Цена",
    "choose_model": "Выбрать модель",
    "no_models": "Модели не найдены",
    "no_keys": "Нет API-ключей",
    "go_keys": "Перейти к ключам",
    "result": "Результат",
    "saved_phone": "Сохранено в галерею телефона",
    "seconds": "Длительность",
    "count": "Количество",
    "negative": "Негатив",
    "negative_hint": "Что исключить…",
    "model_search": "Поиск моделей",
    "filter_flux": "FLUX",
    "filter_fast": "Быстрые",
    "filter_video": "Видео",
    "empty_result": "Здесь появится результат",
    "generating_hint": "Обычно 10–60 секунд",
    "keys_desc": "Ключи ищутся внутри песочницы приложения и в импортированных конфигах. Быстрее всего — вставка из буфера iPhone или импорт opencode.json.",
    "scan": "Найти ключи",
    "scanning": "Сканирую…",
    "add_key": "Добавить ключ",
    "key": "API-ключ",
    "base_url": "Base URL",
    "provider": "Провайдер",
    "label": "Название",
    "save_key": "Сохранить",
    "scan_found": "Найдено ключей:",
    "scan_none": "Ключи не найдены",
    "source": "Источник",
    "remove_key": "Удалить ключ",
    "appearance": "Оформление",
    "theme": "Тема",
    "theme_system": "Системная",
    "theme_light": "Светлая",
    "theme_dark": "Тёмная",
    "theme_amoled": "AMOLED Чёрная",
    "accent": "Акцент",
    "language": "Язык",
    "about": "О приложении",
    "version": "Версия",
    "disclaimer": "Ключи хранятся только на устройстве. Запросы идут напрямую к выбранному провайдеру.",
    "clear_gallery": "Очистить галерею",
    "gallery_cleared": "Галерея очищена",
    "settings_hint": "Настройки применяются сразу",
    "empty_gallery": "Галерея пуста",
    "empty_gallery_hint": "Создайте первое изображение или видео",
    "open": "Открыть",
    "video_badge": "ВИДЕО",
    "q_ideal": "Идеальное",
    "q_great": "Отличное",
    "q_fast": "Хорошее (Быстро)",
    "q_basic": "Базовое",
}

STRINGS["en"] = {
    "tab_photo": "Photo",
    "tab_video": "Video",
    "tab_gallery": "Gallery",
    "tab_keys": "Keys",
    "tab_settings": "Settings",
    "generate": "Generate",
    "generating": "Generating…",
    "cancel": "Cancel",
    "save_phone": "Save to gallery",
    "share": "Share",
    "close": "Close",
    "delete": "Delete",
    "clear": "Clear",
    "refresh": "Refresh",
    "add": "Add",
    "search": "Search",
    "all": "All",
    "error": "Error",
    "done": "Done",
    "paste": "Paste",
    "enhance": "AI enhance",
    "enhancing": "Enhancing…",
    "copy": "Copy",
    "prompt": "Prompt",
    "prompt_hint": "Describe what you want to create…",
    "reference": "Reference",
    "add_reference": "Add photo",
    "remove_reference": "Remove",
    "aspect": "Aspect",
    "model": "Model",
    "quality": "Quality",
    "price": "Price",
    "choose_model": "Choose model",
    "no_models": "No models found",
    "no_keys": "No API keys",
    "go_keys": "Open keys",
    "result": "Result",
    "saved_phone": "Saved to phone gallery",
    "seconds": "Duration",
    "count": "Count",
    "negative": "Negative",
    "negative_hint": "What to avoid…",
    "model_search": "Search models",
    "filter_flux": "FLUX",
    "filter_fast": "Fast",
    "filter_video": "Video",
    "empty_result": "Your result will appear here",
    "generating_hint": "Usually 10–60 seconds",
    "keys_desc": "Keys are searched inside the app sandbox and imported configs. The fastest path is the iPhone clipboard or an imported opencode.json.",
    "scan": "Find keys",
    "scanning": "Scanning…",
    "add_key": "Add key",
    "key": "API key",
    "base_url": "Base URL",
    "provider": "Provider",
    "label": "Name",
    "save_key": "Save",
    "scan_found": "Keys found:",
    "scan_none": "No keys found",
    "source": "Source",
    "remove_key": "Remove key",
    "appearance": "Appearance",
    "theme": "Theme",
    "theme_system": "System",
    "theme_light": "Light",
    "theme_dark": "Dark",
    "theme_amoled": "AMOLED Black",
    "accent": "Accent",
    "language": "Language",
    "about": "About",
    "version": "Version",
    "disclaimer": "Keys stay on this device. Requests go directly to the selected provider.",
    "clear_gallery": "Clear gallery",
    "gallery_cleared": "Gallery cleared",
    "settings_hint": "Changes apply instantly",
    "empty_gallery": "Gallery is empty",
    "empty_gallery_hint": "Create your first image or video",
    "open": "Open",
    "video_badge": "VIDEO",
    "q_ideal": "Ideal",
    "q_great": "Great",
    "q_fast": "Good (Fast)",
    "q_basic": "Basic",
}

STRINGS["es"] = {
    "tab_photo": "Foto",
    "tab_video": "Vídeo",
    "tab_gallery": "Galería",
    "tab_keys": "Claves",
    "tab_settings": "Ajustes",
    "generate": "Generar",
    "generating": "Generando…",
    "cancel": "Cancelar",
    "save_phone": "Guardar en galería",
    "share": "Compartir",
    "close": "Cerrar",
    "delete": "Eliminar",
    "clear": "Borrar",
    "refresh": "Actualizar",
    "add": "Añadir",
    "search": "Buscar",
    "all": "Todos",
    "error": "Error",
    "done": "Listo",
    "paste": "Pegar",
    "enhance": "Mejorar con IA",
    "enhancing": "Mejorando…",
    "copy": "Copiar",
    "prompt": "Descripción",
    "prompt_hint": "Describe lo que quieres crear…",
    "reference": "Referencia",
    "add_reference": "Añadir foto",
    "remove_reference": "Quitar",
    "aspect": "Formato",
    "model": "Modelo",
    "quality": "Calidad",
    "price": "Precio",
    "choose_model": "Elegir modelo",
    "no_models": "No se encontraron modelos",
    "no_keys": "Sin claves API",
    "go_keys": "Ir a claves",
    "result": "Resultado",
    "saved_phone": "Guardado en la galería del teléfono",
    "seconds": "Duración",
    "count": "Cantidad",
    "negative": "Negativo",
    "negative_hint": "Qué evitar…",
    "model_search": "Buscar modelos",
    "filter_flux": "FLUX",
    "filter_fast": "Rápidos",
    "filter_video": "Vídeo",
    "empty_result": "El resultado aparecerá aquí",
    "generating_hint": "Normalmente 10–60 segundos",
    "keys_desc": "Las claves se buscan dentro del sandbox de la app y en configuraciones importadas. Lo más rápido: el portapapeles del iPhone o importar opencode.json.",
    "scan": "Buscar claves",
    "scanning": "Buscando…",
    "add_key": "Añadir clave",
    "key": "Clave API",
    "base_url": "URL base",
    "provider": "Proveedor",
    "label": "Nombre",
    "save_key": "Guardar",
    "scan_found": "Claves encontradas:",
    "scan_none": "No se encontraron claves",
    "source": "Origen",
    "remove_key": "Eliminar clave",
    "appearance": "Apariencia",
    "theme": "Tema",
    "theme_system": "Sistema",
    "theme_light": "Claro",
    "theme_dark": "Oscuro",
    "theme_amoled": "AMOLED negro",
    "accent": "Acento",
    "language": "Idioma",
    "about": "Acerca de",
    "version": "Versión",
    "disclaimer": "Las claves se guardan solo en el dispositivo. Las solicitudes van directas al proveedor.",
    "clear_gallery": "Vaciar galería",
    "gallery_cleared": "Galería vaciada",
    "settings_hint": "Los cambios se aplican al instante",
    "empty_gallery": "La galería está vacía",
    "empty_gallery_hint": "Crea tu primera imagen o vídeo",
    "open": "Abrir",
    "video_badge": "VÍDEO",
    "q_ideal": "Ideal",
    "q_great": "Excelente",
    "q_fast": "Buena (Rápida)",
    "q_basic": "Básica",
}

STRINGS["de"] = {
    "tab_photo": "Foto",
    "tab_video": "Video",
    "tab_gallery": "Galerie",
    "tab_keys": "Schlüssel",
    "tab_settings": "Einstellungen",
    "generate": "Erzeugen",
    "generating": "Erzeuge…",
    "cancel": "Abbrechen",
    "save_phone": "In Galerie speichern",
    "share": "Teilen",
    "close": "Schließen",
    "delete": "Löschen",
    "clear": "Leeren",
    "refresh": "Aktualisieren",
    "add": "Hinzufügen",
    "search": "Suche",
    "all": "Alle",
    "error": "Fehler",
    "done": "Fertig",
    "paste": "Einfügen",
    "enhance": "KI verbessern",
    "enhancing": "Verbessere…",
    "copy": "Kopieren",
    "prompt": "Beschreibung",
    "prompt_hint": "Beschreibe, was du erstellen willst…",
    "reference": "Referenz",
    "add_reference": "Foto hinzufügen",
    "remove_reference": "Entfernen",
    "aspect": "Format",
    "model": "Modell",
    "quality": "Qualität",
    "price": "Preis",
    "choose_model": "Modell wählen",
    "no_models": "Keine Modelle gefunden",
    "no_keys": "Keine API-Schlüssel",
    "go_keys": "Zu Schlüsseln",
    "result": "Ergebnis",
    "saved_phone": "In der Handygalerie gespeichert",
    "seconds": "Dauer",
    "count": "Anzahl",
    "negative": "Negativ",
    "negative_hint": "Was vermeiden…",
    "model_search": "Modelle suchen",
    "filter_flux": "FLUX",
    "filter_fast": "Schnell",
    "filter_video": "Video",
    "empty_result": "Das Ergebnis erscheint hier",
    "generating_hint": "Meist 10–60 Sekunden",
    "keys_desc": "Schlüssel werden im App-Sandbox und in importierten Konfigurationen gesucht. Am schnellsten: iPhone-Zwischenablage oder opencode.json importieren.",
    "scan": "Schlüssel finden",
    "scanning": "Suche…",
    "add_key": "Schlüssel hinzufügen",
    "key": "API-Schlüssel",
    "base_url": "Basis-URL",
    "provider": "Anbieter",
    "label": "Name",
    "save_key": "Speichern",
    "scan_found": "Gefundene Schlüssel:",
    "scan_none": "Keine Schlüssel gefunden",
    "source": "Quelle",
    "remove_key": "Schlüssel löschen",
    "appearance": "Darstellung",
    "theme": "Design",
    "theme_system": "System",
    "theme_light": "Hell",
    "theme_dark": "Dunkel",
    "theme_amoled": "AMOLED Schwarz",
    "accent": "Akzent",
    "language": "Sprache",
    "about": "Über",
    "version": "Version",
    "disclaimer": "Schlüssel bleiben nur auf diesem Gerät. Anfragen gehen direkt an den Anbieter.",
    "clear_gallery": "Galerie leeren",
    "gallery_cleared": "Galerie geleert",
    "settings_hint": "Änderungen gelten sofort",
    "empty_gallery": "Galerie ist leer",
    "empty_gallery_hint": "Erstelle dein erstes Bild oder Video",
    "open": "Öffnen",
    "video_badge": "VIDEO",
    "q_ideal": "Ideal",
    "q_great": "Sehr gut",
    "q_fast": "Gut (Schnell)",
    "q_basic": "Basis",
}

STRINGS["fr"] = {
    "tab_photo": "Photo",
    "tab_video": "Vidéo",
    "tab_gallery": "Galerie",
    "tab_keys": "Clés",
    "tab_settings": "Réglages",
    "generate": "Générer",
    "generating": "Génération…",
    "cancel": "Annuler",
    "save_phone": "Enregistrer dans la galerie",
    "share": "Partager",
    "close": "Fermer",
    "delete": "Supprimer",
    "clear": "Effacer",
    "refresh": "Actualiser",
    "add": "Ajouter",
    "search": "Rechercher",
    "all": "Tous",
    "error": "Erreur",
    "done": "Terminé",
    "paste": "Coller",
    "enhance": "Améliorer par IA",
    "enhancing": "Amélioration…",
    "copy": "Copier",
    "prompt": "Description",
    "prompt_hint": "Décrivez ce que vous voulez créer…",
    "reference": "Référence",
    "add_reference": "Ajouter une photo",
    "remove_reference": "Retirer",
    "aspect": "Format",
    "model": "Modèle",
    "quality": "Qualité",
    "price": "Prix",
    "choose_model": "Choisir un modèle",
    "no_models": "Aucun modèle trouvé",
    "no_keys": "Aucune clé API",
    "go_keys": "Ouvrir les clés",
    "result": "Résultat",
    "saved_phone": "Enregistré dans la galerie du téléphone",
    "seconds": "Durée",
    "count": "Nombre",
    "negative": "Négatif",
    "negative_hint": "À éviter…",
    "model_search": "Rechercher des modèles",
    "filter_flux": "FLUX",
    "filter_fast": "Rapides",
    "filter_video": "Vidéo",
    "empty_result": "Le résultat apparaîtra ici",
    "generating_hint": "Généralement 10–60 secondes",
    "keys_desc": "Les clés sont recherchées dans le sandbox de l'app et les configs importées. Le plus rapide : le presse-papiers de l'iPhone ou importer opencode.json.",
    "scan": "Trouver des clés",
    "scanning": "Recherche…",
    "add_key": "Ajouter une clé",
    "key": "Clé API",
    "base_url": "URL de base",
    "provider": "Fournisseur",
    "label": "Nom",
    "save_key": "Enregistrer",
    "scan_found": "Clés trouvées :",
    "scan_none": "Aucune clé trouvée",
    "source": "Source",
    "remove_key": "Supprimer la clé",
    "appearance": "Apparence",
    "theme": "Thème",
    "theme_system": "Système",
    "theme_light": "Clair",
    "theme_dark": "Sombre",
    "theme_amoled": "AMOLED noir",
    "accent": "Accent",
    "language": "Langue",
    "about": "À propos",
    "version": "Version",
    "disclaimer": "Les clés restent sur cet appareil. Les requêtes vont directement au fournisseur.",
    "clear_gallery": "Vider la galerie",
    "gallery_cleared": "Galerie vidée",
    "settings_hint": "Les changements s'appliquent immédiatement",
    "empty_gallery": "La galerie est vide",
    "empty_gallery_hint": "Créez votre première image ou vidéo",
    "open": "Ouvrir",
    "video_badge": "VIDÉO",
    "q_ideal": "Idéale",
    "q_great": "Excellente",
    "q_fast": "Bonne (Rapide)",
    "q_basic": "Basique",
}

STRINGS["zh"] = {
    "tab_photo": "照片",
    "tab_video": "视频",
    "tab_gallery": "图库",
    "tab_keys": "密钥",
    "tab_settings": "设置",
    "generate": "生成",
    "generating": "生成中…",
    "cancel": "取消",
    "save_phone": "保存到图库",
    "share": "分享",
    "close": "关闭",
    "delete": "删除",
    "clear": "清除",
    "refresh": "刷新",
    "add": "添加",
    "search": "搜索",
    "all": "全部",
    "error": "错误",
    "done": "完成",
    "paste": "粘贴",
    "enhance": "AI 优化",
    "enhancing": "优化中…",
    "copy": "复制",
    "prompt": "描述",
    "prompt_hint": "描述你想创建的内容…",
    "reference": "参考图",
    "add_reference": "添加图片",
    "remove_reference": "移除",
    "aspect": "比例",
    "model": "模型",
    "quality": "质量",
    "price": "价格",
    "choose_model": "选择模型",
    "no_models": "未找到模型",
    "no_keys": "没有 API 密钥",
    "go_keys": "前往密钥",
    "result": "结果",
    "saved_phone": "已保存到手机图库",
    "seconds": "时长",
    "count": "数量",
    "negative": "反向",
    "negative_hint": "要避免的内容…",
    "model_search": "搜索模型",
    "filter_flux": "FLUX",
    "filter_fast": "快速",
    "filter_video": "视频",
    "empty_result": "结果将显示在这里",
    "generating_hint": "通常 10–60 秒",
    "keys_desc": "密钥会在应用沙盒和导入的配置中查找。最快的方式：从 iPhone 剪贴板粘贴或导入 opencode.json。",
    "scan": "查找密钥",
    "scanning": "扫描中…",
    "add_key": "添加密钥",
    "key": "API 密钥",
    "base_url": "基础 URL",
    "provider": "服务商",
    "label": "名称",
    "save_key": "保存",
    "scan_found": "找到密钥：",
    "scan_none": "未找到密钥",
    "source": "来源",
    "remove_key": "删除密钥",
    "appearance": "外观",
    "theme": "主题",
    "theme_system": "跟随系统",
    "theme_light": "浅色",
    "theme_dark": "深色",
    "theme_amoled": "AMOLED 纯黑",
    "accent": "强调色",
    "language": "语言",
    "about": "关于",
    "version": "版本",
    "disclaimer": "密钥仅保存在本机，请求直接发送给所选服务商。",
    "clear_gallery": "清空图库",
    "gallery_cleared": "图库已清空",
    "settings_hint": "设置立即生效",
    "empty_gallery": "图库为空",
    "empty_gallery_hint": "创建你的第一张图片或视频",
    "open": "打开",
    "video_badge": "视频",
    "q_ideal": "完美",
    "q_great": "优秀",
    "q_fast": "良好（快速）",
    "q_basic": "基础",
}

STRINGS["ja"] = {
    "tab_photo": "写真",
    "tab_video": "動画",
    "tab_gallery": "ギャラリー",
    "tab_keys": "キー",
    "tab_settings": "設定",
    "generate": "生成",
    "generating": "生成中…",
    "cancel": "キャンセル",
    "save_phone": "ギャラリーに保存",
    "share": "共有",
    "close": "閉じる",
    "delete": "削除",
    "clear": "クリア",
    "refresh": "更新",
    "add": "追加",
    "search": "検索",
    "all": "すべて",
    "error": "エラー",
    "done": "完了",
    "paste": "貼り付け",
    "enhance": "AIで改善",
    "enhancing": "改善中…",
    "copy": "コピー",
    "prompt": "説明",
    "prompt_hint": "作成したい内容を入力…",
    "reference": "参照画像",
    "add_reference": "写真を追加",
    "remove_reference": "削除",
    "aspect": "比率",
    "model": "モデル",
    "quality": "品質",
    "price": "価格",
    "choose_model": "モデルを選択",
    "no_models": "モデルが見つかりません",
    "no_keys": "APIキーがありません",
    "go_keys": "キーを開く",
    "result": "結果",
    "saved_phone": "スマホのギャラリーに保存しました",
    "seconds": "長さ",
    "count": "枚数",
    "negative": "ネガティブ",
    "negative_hint": "除外する内容…",
    "model_search": "モデルを検索",
    "filter_flux": "FLUX",
    "filter_fast": "高速",
    "filter_video": "動画",
    "empty_result": "結果はここに表示されます",
    "generating_hint": "通常10〜60秒",
    "keys_desc": "キーはアプリのサンドボックスと読み込んだ設定から検索します。最速はiPhoneのクリップボードから貼り付け、またはopencode.jsonの読み込みです。",
    "scan": "キーを検索",
    "scanning": "スキャン中…",
    "add_key": "キーを追加",
    "key": "APIキー",
    "base_url": "ベースURL",
    "provider": "プロバイダー",
    "label": "名前",
    "save_key": "保存",
    "scan_found": "見つかったキー：",
    "scan_none": "キーが見つかりません",
    "source": "ソース",
    "remove_key": "キーを削除",
    "appearance": "外観",
    "theme": "テーマ",
    "theme_system": "システム",
    "theme_light": "ライト",
    "theme_dark": "ダーク",
    "theme_amoled": "AMOLED ブラック",
    "accent": "アクセント",
    "language": "言語",
    "about": "このアプリについて",
    "version": "バージョン",
    "disclaimer": "キーは端末内のみに保存され、リクエストは選択したプロバイダーへ直接送信されます。",
    "clear_gallery": "ギャラリーを消去",
    "gallery_cleared": "ギャラリーを消去しました",
    "settings_hint": "設定はすぐに反映されます",
    "empty_gallery": "ギャラリーは空です",
    "empty_gallery_hint": "最初の画像や動画を作成しましょう",
    "open": "開く",
    "video_badge": "動画",
    "q_ideal": "最高",
    "q_great": "優秀",
    "q_fast": "良好（高速）",
    "q_basic": "基本",
}

STRINGS["ko"] = {
    "tab_photo": "사진",
    "tab_video": "동영상",
    "tab_gallery": "갤러리",
    "tab_keys": "키",
    "tab_settings": "설정",
    "generate": "생성",
    "generating": "생성 중…",
    "cancel": "취소",
    "save_phone": "갤러리에 저장",
    "share": "공유",
    "close": "닫기",
    "delete": "삭제",
    "clear": "지우기",
    "refresh": "새로고침",
    "add": "추가",
    "search": "검색",
    "all": "전체",
    "error": "오류",
    "done": "완료",
    "paste": "붙여넣기",
    "enhance": "AI 개선",
    "enhancing": "개선 중…",
    "copy": "복사",
    "prompt": "설명",
    "prompt_hint": "만들고 싶은 내용을 입력하세요…",
    "reference": "참조 이미지",
    "add_reference": "사진 추가",
    "remove_reference": "제거",
    "aspect": "비율",
    "model": "모델",
    "quality": "품질",
    "price": "가격",
    "choose_model": "모델 선택",
    "no_models": "모델을 찾을 수 없습니다",
    "no_keys": "API 키 없음",
    "go_keys": "키 열기",
    "result": "결과",
    "saved_phone": "휴대폰 갤러리에 저장됨",
    "seconds": "길이",
    "count": "개수",
    "negative": "네거티브",
    "negative_hint": "제외할 내용…",
    "model_search": "모델 검색",
    "filter_flux": "FLUX",
    "filter_fast": "빠른 모델",
    "filter_video": "동영상",
    "empty_result": "결과가 여기에 표시됩니다",
    "generating_hint": "보통 10–60초",
    "keys_desc": "키는 앱 샌드박스와 가져온 설정에서 검색합니다. 가장 빠른 방법은 iPhone 클립보드에서 붙여넣거나 opencode.json을 가져오는 것입니다.",
    "scan": "키 찾기",
    "scanning": "검색 중…",
    "add_key": "키 추가",
    "key": "API 키",
    "base_url": "기본 URL",
    "provider": "제공자",
    "label": "이름",
    "save_key": "저장",
    "scan_found": "찾은 키:",
    "scan_none": "키를 찾지 못했습니다",
    "source": "출처",
    "remove_key": "키 삭제",
    "appearance": "모양",
    "theme": "테마",
    "theme_system": "시스템",
    "theme_light": "라이트",
    "theme_dark": "다크",
    "theme_amoled": "AMOLED 블랙",
    "accent": "강조 색상",
    "language": "언어",
    "about": "정보",
    "version": "버전",
    "disclaimer": "키는 기기에만 저장되며 요청은 선택한 제공자에게 직접 전송됩니다.",
    "clear_gallery": "갤러리 비우기",
    "gallery_cleared": "갤러리를 비웠습니다",
    "settings_hint": "설정이 즉시 적용됩니다",
    "empty_gallery": "갤러리가 비어 있습니다",
    "empty_gallery_hint": "첫 이미지나 동영상을 만들어 보세요",
    "open": "열기",
    "video_badge": "동영상",
    "q_ideal": "최상",
    "q_great": "우수",
    "q_fast": "좋음 (빠름)",
    "q_basic": "기본",
}

# ---------------------------------------------------------------------------
# iOS-only strings (clipboard, document picker, Photos/Files, sandbox)
# ---------------------------------------------------------------------------

IOS_STRINGS: dict[str, dict[str, str]] = {
    "ru": {
        "paste_key_clipboard": "📋 Вставить ключ из буфера iPhone",
        "import_config": "📂 Импортировать конфиг (opencode.json / .env)",
        "import_hint": "Файл открывается через системное приложение «Файлы» или iCloud Drive. Приложение читает только выбранный вами файл.",
        "import_empty": "В выбранном файле не найдено ключей API.",
        "imported_keys": "Импортировано ключей: {n}",
        "clipboard_empty": "Буфер обмена пуст.",
        "clipboard_no_key": "Ключ не распознан — укажите провайдера и Base URL вручную.",
        "provider_detected": "Провайдер: {name}",
        "save_files": "В Файлы",
        "save_photos": "В Фото",
        "saved_files": "Сохранено",
        "sound_on": "Включить звук",
        "sound_off": "Выключить звук",
        "mute_hint": "Видео запускается без звука, чтобы не прерывать музыку в наушниках",
        "storage_title": "Хранилище на iPhone",
        "storage_hint": "Результаты: Файлы → На моём iPhone → AetherForge. Ключи и настройки: защищённый контейнер приложения.",
        "keys_secure": "Ключи не покидают устройство и хранятся в NSUserDefaults (совместимо с Keychain).",
        "ios_note": "iOS 15 – iOS 18+",
    },
    "en": {
        "paste_key_clipboard": "📋 Paste key from iPhone clipboard",
        "import_config": "📂 Import config (opencode.json / .env)",
        "import_hint": "The system Files app or iCloud Drive opens the file. Only the file you pick is read.",
        "import_empty": "No API keys were found in the selected file.",
        "imported_keys": "Imported keys: {n}",
        "clipboard_empty": "The clipboard is empty.",
        "clipboard_no_key": "Key not recognised — enter the provider and Base URL manually.",
        "provider_detected": "Provider: {name}",
        "save_files": "Save to Files",
        "save_photos": "Save to Photos",
        "saved_files": "Saved",
        "sound_on": "Unmute",
        "sound_off": "Mute",
        "mute_hint": "Video starts muted so your background music keeps playing",
        "storage_title": "iPhone storage",
        "storage_hint": "Results: Files → On My iPhone → AetherForge. Keys and settings: the app's protected container.",
        "keys_secure": "Keys never leave the device and live in NSUserDefaults (Keychain-compatible).",
        "ios_note": "iOS 15 – iOS 18+",
    },
    "es": {
        "paste_key_clipboard": "📋 Pegar clave del portapapeles del iPhone",
        "import_config": "📂 Importar configuración (opencode.json / .env)",
        "import_hint": "El archivo se abre con la app Archivos o iCloud Drive. Solo se lee el archivo que eliges.",
        "import_empty": "No se encontraron claves API en el archivo.",
        "imported_keys": "Claves importadas: {n}",
        "clipboard_empty": "El portapapeles está vacío.",
        "clipboard_no_key": "Clave no reconocida: indica el proveedor y la Base URL.",
        "provider_detected": "Proveedor: {name}",
        "save_files": "Guardar en Archivos",
        "save_photos": "Guardar en Fotos",
        "saved_files": "Guardado",
        "sound_on": "Activar sonido",
        "sound_off": "Silenciar",
        "mute_hint": "El vídeo empieza sin sonido para no cortar tu música",
        "storage_title": "Almacenamiento del iPhone",
        "storage_hint": "Resultados: Archivos → En mi iPhone → AetherForge. Claves: contenedor protegido de la app.",
        "keys_secure": "Las claves nunca salen del dispositivo (NSUserDefaults).",
        "ios_note": "iOS 15 – iOS 18+",
    },
    "de": {
        "paste_key_clipboard": "📋 Schlüssel aus der iPhone-Zwischenablage einfügen",
        "import_config": "📂 Konfiguration importieren (opencode.json / .env)",
        "import_hint": "Die Datei wird über die Dateien-App oder iCloud Drive geöffnet. Nur die gewählte Datei wird gelesen.",
        "import_empty": "In der Datei wurden keine API-Schlüssel gefunden.",
        "imported_keys": "Importierte Schlüssel: {n}",
        "clipboard_empty": "Die Zwischenablage ist leer.",
        "clipboard_no_key": "Schlüssel nicht erkannt – Anbieter und Base-URL manuell eingeben.",
        "provider_detected": "Anbieter: {name}",
        "save_files": "In Dateien sichern",
        "save_photos": "In Fotos sichern",
        "saved_files": "Gesichert",
        "sound_on": "Ton einschalten",
        "sound_off": "Stummschalten",
        "mute_hint": "Das Video startet stumm, damit deine Musik weiterläuft",
        "storage_title": "Speicher auf dem iPhone",
        "storage_hint": "Ergebnisse: Dateien → Auf meinem iPhone → AetherForge. Schlüssel: geschützter App-Container.",
        "keys_secure": "Schlüssel verlassen das Gerät nicht (NSUserDefaults).",
        "ios_note": "iOS 15 – iOS 18+",
    },
    "fr": {
        "paste_key_clipboard": "📋 Coller la clé depuis le presse-papiers de l'iPhone",
        "import_config": "📂 Importer la configuration (opencode.json / .env)",
        "import_hint": "Le fichier s'ouvre via Fichiers ou iCloud Drive. Seul le fichier choisi est lu.",
        "import_empty": "Aucune clé API trouvée dans ce fichier.",
        "imported_keys": "Clés importées : {n}",
        "clipboard_empty": "Le presse-papiers est vide.",
        "clipboard_no_key": "Clé non reconnue — indiquez le fournisseur et l'URL de base.",
        "provider_detected": "Fournisseur : {name}",
        "save_files": "Enregistrer dans Fichiers",
        "save_photos": "Enregistrer dans Photos",
        "saved_files": "Enregistré",
        "sound_on": "Activer le son",
        "sound_off": "Couper le son",
        "mute_hint": "La vidéo démarre sans son pour ne pas interrompre votre musique",
        "storage_title": "Stockage de l'iPhone",
        "storage_hint": "Résultats : Fichiers → Sur mon iPhone → AetherForge. Clés : conteneur protégé de l'app.",
        "keys_secure": "Les clés ne quittent jamais l'appareil (NSUserDefaults).",
        "ios_note": "iOS 15 – iOS 18+",
    },
    "zh": {
        "paste_key_clipboard": "📋 从 iPhone 剪贴板粘贴密钥",
        "import_config": "📂 导入配置（opencode.json / .env）",
        "import_hint": "通过系统「文件」或 iCloud Drive 选择文件，应用只读取你选择的文件。",
        "import_empty": "所选文件中没有找到 API 密钥。",
        "imported_keys": "已导入密钥：{n}",
        "clipboard_empty": "剪贴板为空。",
        "clipboard_no_key": "无法识别密钥，请手动填写服务商和 Base URL。",
        "provider_detected": "服务商：{name}",
        "save_files": "存储到「文件」",
        "save_photos": "存储到「照片」",
        "saved_files": "已保存",
        "sound_on": "开启声音",
        "sound_off": "静音",
        "mute_hint": "视频默认静音播放，避免打断你的音乐",
        "storage_title": "iPhone 存储",
        "storage_hint": "作品：文件 → 我的 iPhone → AetherForge。密钥：应用受保护容器。",
        "keys_secure": "密钥不会离开设备，保存在 NSUserDefaults（兼容 Keychain）。",
        "ios_note": "iOS 15 – iOS 18+",
    },
    "ja": {
        "paste_key_clipboard": "📋 iPhoneのクリップボードからキーを貼り付け",
        "import_config": "📂 設定を読み込む（opencode.json / .env）",
        "import_hint": "「ファイル」またはiCloud Driveから選択します。選んだファイルだけを読み取ります。",
        "import_empty": "選択したファイルにAPIキーが見つかりません。",
        "imported_keys": "読み込んだキー：{n}",
        "clipboard_empty": "クリップボードは空です。",
        "clipboard_no_key": "キーを判別できません。プロバイダーとBase URLを入力してください。",
        "provider_detected": "プロバイダー：{name}",
        "save_files": "「ファイル」に保存",
        "save_photos": "「写真」に保存",
        "saved_files": "保存しました",
        "sound_on": "音声をオン",
        "sound_off": "ミュート",
        "mute_hint": "音楽を止めないよう、動画はミュートで再生します",
        "storage_title": "iPhoneのストレージ",
        "storage_hint": "作品：「ファイル」→「このiPhone内」→ AetherForge。キー：アプリの保護領域。",
        "keys_secure": "キーは端末外に送信されません（NSUserDefaults）。",
        "ios_note": "iOS 15 – iOS 18+",
    },
    "ko": {
        "paste_key_clipboard": "📋 iPhone 클립보드에서 키 붙여넣기",
        "import_config": "📂 설정 가져오기 (opencode.json / .env)",
        "import_hint": "파일 앱 또는 iCloud Drive에서 선택합니다. 선택한 파일만 읽습니다.",
        "import_empty": "선택한 파일에서 API 키를 찾지 못했습니다.",
        "imported_keys": "가져온 키: {n}",
        "clipboard_empty": "클립보드가 비어 있습니다.",
        "clipboard_no_key": "키를 인식하지 못했습니다. 공급자와 Base URL을 입력하세요.",
        "provider_detected": "공급자: {name}",
        "save_files": "파일에 저장",
        "save_photos": "사진에 저장",
        "saved_files": "저장됨",
        "sound_on": "소리 켜기",
        "sound_off": "음소거",
        "mute_hint": "음악을 방해하지 않도록 동영상은 음소거로 시작합니다",
        "storage_title": "iPhone 저장 공간",
        "storage_hint": "결과: 파일 → 내 iPhone → AetherForge. 키: 앱 보호 영역.",
        "keys_secure": "키는 기기를 떠나지 않습니다(NSUserDefaults).",
        "ios_note": "iOS 15 – iOS 18+",
    },
}

for _code, _extra in IOS_STRINGS.items():
    STRINGS.setdefault(_code, {}).update(_extra)
del _code, _extra

# ---------------------------------------------------------------------------
# Theme + small helpers
# ---------------------------------------------------------------------------

THEMES = [
    ("system", "theme_system"),
    ("light", "theme_light"),
    ("dark", "theme_dark"),
    ("amoled", "theme_amoled"),
]

ACCENTS = [
    "#7C4DFF",
    "#2962FF",
    "#00BFA5",
    "#00C853",
    "#FF6D00",
    "#FF4081",
    "#D50000",
    "#FFC400",
]

QUALITY_KEYS = {
    engine.QUALITY_IDEAL: "q_ideal",
    engine.QUALITY_GREAT: "q_great",
    engine.QUALITY_FAST: "q_fast",
    engine.QUALITY_BASIC: "q_basic",
}

QUALITY_COLORS = {
    engine.QUALITY_IDEAL: "#FFC400",
    engine.QUALITY_GREAT: "#7C4DFF",
    engine.QUALITY_FAST: "#00BFA5",
    engine.QUALITY_BASIC: "#78909C",
}

PROVIDER_OPTIONS = [
    ("", "Авто"),
    ("openrouter", "OpenRouter"),
    ("polza", "Polza.ai"),
    ("fal", "fal.ai"),
    ("bfl", "Black Forest Labs"),
    ("replicate", "Replicate"),
    ("google", "Google AI"),
    ("openai", "OpenAI"),
    ("opencode", "OpenCode Zen"),
    ("custom", "OpenAI-compatible"),
]

PRICE_SUFFIX = {
    "ru": ("/сек", "/видео"),
    "en": ("/sec", "/video"),
    "es": ("/s", "/vídeo"),
    "de": ("/Sek.", "/Video"),
    "fr": ("/s", "/vidéo"),
    "zh": ("/秒", "/视频"),
    "ja": ("/秒", "/動画"),
    "ko": ("/초", "/동영상"),
}


def _safe_quality(value: str) -> str:
    return QUALITY_KEYS.get(value, "")


ASPECT_LABELS = {
    "ru": {"9:16": "Вертикально", "1:1": "Квадрат", "16:9": "Кино", "4:3": "4:3"},
    "en": {"9:16": "Portrait", "1:1": "Square", "16:9": "Cinema", "4:3": "4:3"},
    "es": {"9:16": "Vertical", "1:1": "Cuadrado", "16:9": "Cine", "4:3": "4:3"},
    "de": {"9:16": "Hochformat", "1:1": "Quadrat", "16:9": "Kino", "4:3": "4:3"},
    "fr": {"9:16": "Vertical", "1:1": "Carré", "16:9": "Cinéma", "4:3": "4:3"},
    "zh": {"9:16": "竖屏", "1:1": "方形", "16:9": "电影", "4:3": "4:3"},
    "ja": {"9:16": "縦長", "1:1": "正方形", "16:9": "シネマ", "4:3": "4:3"},
    "ko": {"9:16": "세로", "1:1": "정사각형", "16:9": "시네마", "4:3": "4:3"},
}


def _aspect_label(lang: str, aspect: str) -> str:
    return ASPECT_LABELS.get(lang, ASPECT_LABELS["en"]).get(aspect, aspect)


class Preferences:
    """Persistent key/value storage that works on every Flet line.

    Flet 0.25 exposed ``page.client_storage``; Flet 1.x replaced it with the
    ``SharedPreferences`` service. On iOS both are backed by NSUserDefaults
    inside the app's encrypted container, which is what the App Store expects
    for non-sensitive settings.
    """

    def __init__(self, page: ft.Page) -> None:
        self._client = getattr(page, "client_storage", None)
        self._service = None if self._client is not None else ft.SharedPreferences()

    async def get(self, key: str, default: Any = None) -> Any:
        try:
            if self._client is not None:
                value = await self._client.get(key)
            else:
                value = await self._service.get(key)
        except Exception:  # noqa: BLE001 - storage must never break the UI
            return default
        return default if value is None else value

    async def set(self, key: str, value: Any) -> None:
        try:
            if self._client is not None:
                await self._client.set(key, value)
            else:
                await self._service.set(key, value)
        except Exception:  # noqa: BLE001
            pass

    async def remove(self, key: str) -> None:
        try:
            if self._client is not None:
                await self._client.remove(key)
            else:
                await self._service.remove(key)
        except Exception:  # noqa: BLE001
            pass


class MobileApp:
    """State + UI for the whole application."""

    def __init__(self, page: ft.Page) -> None:
        self.page = page
        # Flet 1.x services self-register with the active page context.
        self.prefs = Preferences(page)
        self.files = ft.FilePicker()
        self.share = ft.Share() if hasattr(ft, "Share") else None
        self.clipboard = ft.Clipboard() if hasattr(ft, "Clipboard") else None
        self._register_services()

        # Preferences.
        self.lang = "ru"
        self.theme_style = "system"
        self.accent = "#7C4DFF"
        self.tab = 0
        self.booted = False

        # Credentials + models.
        self.credentials: list[engine.Credential] = []
        self.discoveries: dict[str, engine.DiscoveryResult] = {}
        self.models: list[engine.ModelInfo] = []
        self.provider_id = ""
        self.loading_models = False
        self.scanning = False
        self.keys_errors: list[str] = []

        # Generation form state.
        self.model_ids: dict[str, str] = {"image": "", "video": ""}
        self.prompts: dict[str, str] = {"image": "", "video": ""}
        self.aspects: dict[str, str] = {"image": "1:1", "video": "9:16"}
        self.counts: dict[str, int] = {"image": 1, "video": 1}
        self.refs: dict[str, str] = {"image": "", "video": ""}
        self.negatives: dict[str, str] = {"image": "", "video": ""}
        self.duration = 5
        self.resolution = "720p"

        # Runtime.
        self.busy = False
        self.cancel_flag = False
        self.progress = 0
        self.status = ""
        self.active_kind = "image"
        self.results: dict[str, tuple[str, str]] = {}
        self.gallery: list[dict[str, Any]] = []
        self.live: dict[str, dict[str, Any]] = {}

        self.body = ft.Container(expand=True)
        self.nav = ft.NavigationBar()
        self._build_shell()

    def _register_services(self) -> None:
        """Make sure clipboard/share/file picker are mounted with the page.

        Flet 1.x registers a service automatically when it is constructed inside
        a page context. When the app is created earlier (hot restart, tests) the
        registration is done here, exactly once.
        """
        registry = getattr(self.page, "_services", None)
        if registry is None:
            return
        tracked = getattr(registry, "_services", [])
        candidates = (
            getattr(self.prefs, "_service", None),
            self.files,
            self.share,
            self.clipboard,
        )
        for service in candidates:
            if service is None or service in tracked:
                continue
            try:
                registry.register_service(service)
            except Exception:  # noqa: BLE001 - page may not be mounted yet
                pass

    # -- localisation ---------------------------------------------------
    def _t(self, key: str) -> str:
        return STRINGS.get(self.lang, {}).get(key) or STRINGS["en"].get(key, key)

    def _quality(self, value: str) -> str:
        key = _safe_quality(value)
        return self._t(key) if key else value

    def _price(self, value: str) -> str:
        if not value:
            return ""
        suffix_second, suffix_video = PRICE_SUFFIX.get(self.lang, PRICE_SUFFIX["en"])
        return value.replace("/сек", suffix_second).replace("/видео", suffix_video)

    # -- preferences ----------------------------------------------------
    async def _load_prefs(self) -> None:
        try:
            self.lang = str(await self.prefs.get("lang") or "ru")
            if self.lang not in STRINGS:
                self.lang = "ru"
            self.theme_style = str(await self.prefs.get("theme") or "system")
            if self.theme_style not in {key for key, _ in THEMES}:
                self.theme_style = "system"
            accent = str(await self.prefs.get("accent") or "#7C4DFF")
            if accent.startswith("#") and len(accent) in {7, 9}:
                self.accent = accent
            tab = await self.prefs.get("tab")
            self.tab = int(tab) if isinstance(tab, (int, float)) else 0
            provider = str(await self.prefs.get("provider") or "")
            self.provider_id = provider
        except Exception:  # noqa: BLE001 - prefs must never break startup
            pass

    async def _save_prefs(self) -> None:
        try:
            await self.prefs.set("lang", self.lang)
            await self.prefs.set("theme", self.theme_style)
            await self.prefs.set("accent", self.accent)
            await self.prefs.set("tab", self.tab)
            await self.prefs.set("provider", self.provider_id)
        except Exception:  # noqa: BLE001
            pass

    # -- theme + shell --------------------------------------------------
    def _apply_theme(self) -> None:
        page = self.page
        if self.theme_style == "light":
            page.theme_mode = ft.ThemeMode.LIGHT
        elif self.theme_style in {"dark", "amoled"}:
            page.theme_mode = ft.ThemeMode.DARK
        else:
            page.theme_mode = ft.ThemeMode.SYSTEM

        light = ft.Theme(
            color_scheme_seed=self.accent,
            use_material3=True,
            system_overlay_style=ft.SystemOverlayStyle(
                status_bar_color="#FDF7FF",
                status_bar_icon_brightness=ft.Brightness.DARK,
                system_navigation_bar_color="#F3EDF7",
                system_navigation_bar_icon_brightness=ft.Brightness.DARK,
            ),
        )
        dark_surface = "#000000" if self.theme_style == "amoled" else "#141218"
        dark = ft.Theme(
            color_scheme_seed=self.accent,
            use_material3=True,
            system_overlay_style=ft.SystemOverlayStyle(
                status_bar_color=dark_surface,
                status_bar_icon_brightness=ft.Brightness.LIGHT,
                system_navigation_bar_color=dark_surface,
                system_navigation_bar_icon_brightness=ft.Brightness.LIGHT,
            ),
        )
        if self.theme_style == "amoled":
            dark = ft.Theme(
                color_scheme_seed=self.accent,
                color_scheme=ft.ColorScheme(
                    surface="#000000",
                    on_surface="#F2F2F2",
                    surface_container="#0A0A0A",
                    surface_container_low="#0A0A0A",
                    surface_container_high="#151515",
                ),
                scaffold_bgcolor="#000000",
                system_overlay_style=dark.system_overlay_style,
            )
        page.theme = light
        page.dark_theme = dark

    def _build_shell(self) -> None:
        self.page.title = "AetherForge"
        self.page.padding = 0
        self.page.spacing = 0
        self._apply_theme()
        self._build_nav()
        self.page.clean()
        # ft.SafeArea(top=True, bottom=True, left=True, right=True) in Flet 1.x
        # is spelled avoid_intrusions_*: it keeps the UI clear of the Dynamic
        # Island / notch / Home Indicator. ``maintain_bottom_view_padding`` is
        # left False so the iOS keyboard pushes the scrollable form up instead
        # of covering the Generate button.
        self.page.add(
            ft.SafeArea(
                expand=True,
                avoid_intrusions_top=True,
                avoid_intrusions_bottom=True,
                avoid_intrusions_left=True,
                avoid_intrusions_right=True,
                maintain_bottom_view_padding=False,
                minimum_padding=0,
                content=ft.Column(
                    controls=[self.body, self.nav],
                    spacing=0,
                    expand=True,
                    horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                ),
            )
        )
        if self.booted:
            self.show_tab(self.tab)

    def _build_nav(self) -> None:
        self.nav = ft.NavigationBar(
            selected_index=self.tab,
            label_behavior=ft.NavigationBarLabelBehavior.ALWAYS_SHOW,
            on_change=self._on_nav,
            destinations=[
                ft.NavigationBarDestination(
                    icon=ft.Icons.PHOTO_CAMERA_OUTLINED,
                    selected_icon=ft.Icons.PHOTO_CAMERA,
                    label=self._t("tab_photo"),
                ),
                ft.NavigationBarDestination(
                    icon=ft.Icons.MOVIE_OUTLINED,
                    selected_icon=ft.Icons.MOVIE,
                    label=self._t("tab_video"),
                ),
                ft.NavigationBarDestination(
                    icon=ft.Icons.IMAGE_OUTLINED,
                    selected_icon=ft.Icons.IMAGE,
                    label=self._t("tab_gallery"),
                ),
                ft.NavigationBarDestination(
                    icon=ft.Icons.KEY_OUTLINED,
                    selected_icon=ft.Icons.KEY,
                    label=self._t("tab_keys"),
                ),
                ft.NavigationBarDestination(
                    icon=ft.Icons.SETTINGS_OUTLINED,
                    selected_icon=ft.Icons.SETTINGS,
                    label=self._t("tab_settings"),
                ),
            ],
        )

    def _on_nav(self, event: ft.Event[ft.NavigationBar]) -> None:
        index = int(event.control.selected_index or 0)
        self._switch_tab(index)

    def _switch_tab(self, index: int) -> None:
        self.tab = index
        self.show_tab(index)
        self.page.run_task(self._save_prefs)

    def toast(self, message: str) -> None:
        try:
            self.page.show_dialog(
                ft.SnackBar(content=ft.Text(message), duration=4000,
                            behavior=ft.SnackBarBehavior.FLOATING)
            )
        except Exception:  # noqa: BLE001
            pass

    async def _clipboard_get(self) -> str:
        """Read UIPasteboard through whichever clipboard API Flet offers."""
        page = self.page
        try:
            if hasattr(page, "get_clipboard"):
                return str(await page.get_clipboard() or "")
            legacy = getattr(page, "clipboard", None)
            if legacy is not None and hasattr(legacy, "get"):
                return str(await legacy.get() or "")
            if self.clipboard is not None:
                return str(await self.clipboard.get() or "")
        except Exception:  # noqa: BLE001 - clipboard access can be denied
            return ""
        return ""

    # -- startup --------------------------------------------------------
    async def boot(self) -> None:
        await self._load_prefs()
        self.booted = True
        self.credentials = engine.load_credentials()
        if not self.credentials:
            # The sandbox file was removed (OS cache purge, reinstall) but
            # NSUserDefaults still holds the keys.
            self.credentials = await self._load_keys_from_storage()
            if self.credentials:
                engine.save_credentials(self.credentials)
        self.gallery = engine.gallery_files()
        if self.provider_id and not any(c.id == self.provider_id for c in self.credentials):
            self.provider_id = ""
        self._build_shell()
        if not self.provider_id and self.credentials:
            self.provider_id = self.credentials[0].id
        if not self.credentials:
            await self._scan_keys(silent=True)
        else:
            await self._ensure_models()

    # -- key persistence ------------------------------------------------
    async def _persist_keys(self) -> None:
        """Store keys in the sandbox file and in NSUserDefaults."""
        engine.save_credentials(self.credentials)
        payload = json.dumps(
            {
                "version": 1,
                "keys": [cred.to_saved_dict() for cred in self.credentials if cred.manual],
            },
            ensure_ascii=False,
        )
        await self.prefs.set("aetherforge.keys", payload)

    async def _load_keys_from_storage(self) -> list[engine.Credential]:
        raw = await self.prefs.get("aetherforge.keys", "")
        if not raw:
            return []
        try:
            data = json.loads(str(raw))
        except ValueError:
            return []
        result: list[engine.Credential] = []
        for item in data.get("keys", []):
            cred = engine.Credential.from_saved_dict(item) if isinstance(item, dict) else None
            if cred is not None:
                result.append(cred)
        return result

    # -- keys + provider ------------------------------------------------
    async def _scan_keys(self, silent: bool = False) -> None:
        if self.scanning:
            return
        self.scanning = True
        self.keys_errors = []
        if not silent:
            self.show_tab()
        try:
            found, errors = await asyncio.to_thread(engine.KeyHarvester().scan)
            self.keys_errors = errors
            self.credentials = engine.merge_credentials(list(self.credentials) + found)
            await self._persist_keys()
        except Exception as exc:  # noqa: BLE001
            self.keys_errors = [f"{type(exc).__name__}: {exc}"]
        finally:
            self.scanning = False
        if not self.provider_id and self.credentials:
            self.provider_id = self.credentials[0].id
        self.show_tab()
        if not silent:
            if self.credentials:
                self.toast(f"{self._t('scan_found')} {len(self.credentials)}")
            else:
                self.toast(self._t("scan_none"))
        await self._save_prefs()
        if self.credentials:
            await self._ensure_models()

    def _current_credential(self) -> engine.Credential | None:
        for cred in self.credentials:
            if cred.id == self.provider_id:
                return cred
        return self.credentials[0] if self.credentials else None

    def _on_provider_change(self, event: ft.Event[ft.Dropdown]) -> None:
        self.provider_id = str(event.control.value or "")
        self.models = []
        self.show_tab()
        self.page.run_task(self._ensure_models)
        self.page.run_task(self._save_prefs)

    async def _ensure_models(self) -> None:
        cred = self._current_credential()
        if cred is None:
            self.models = []
            self.show_tab()
            return
        if cred.id != self.provider_id:
            self.provider_id = cred.id
        cached = self.discoveries.get(cred.id)
        if cached is not None:
            self.models = cached.models
            self._sync_model_choices()
            self.show_tab()
            return
        if self.loading_models:
            return
        self.loading_models = True
        self.models = []
        self.show_tab()
        try:
            result = await engine.discover_models(cred)
            self.discoveries[cred.id] = result
            if cred.id == self.provider_id:
                self.models = result.models
                self._sync_model_choices()
        except Exception as exc:  # noqa: BLE001
            self.toast(f"{type(exc).__name__}: {exc}")
        finally:
            self.loading_models = False
            self.show_tab()

    def _refresh_models(self, _event: Any = None) -> None:
        cred = self._current_credential()
        if cred is None:
            self.show_tab()
            return
        self.discoveries.pop(cred.id, None)
        self.models = []
        self.show_tab()
        self.page.run_task(self._ensure_models)

    def _sync_model_choices(self) -> None:
        for kind in ("image", "video"):
            options = self._models_for(kind)
            if not options:
                self.model_ids[kind] = ""
                continue
            if not any(model.id == self.model_ids[kind] for model in options):
                self.model_ids[kind] = options[0].id

    def _models_for(self, kind: str) -> list[engine.ModelInfo]:
        return [model for model in self.models if model.category == kind]

    def _current_model(self, kind: str) -> engine.ModelInfo | None:
        options = self._models_for(kind)
        if not options:
            return None
        for model in options:
            if model.id == self.model_ids.get(kind):
                return model
        self.model_ids[kind] = options[0].id
        return options[0]

    # -- model picker ---------------------------------------------------
    def _open_model_sheet(self, kind: str) -> None:
        state = {"filter": "all"}
        search = ft.TextField(
            hint_text=self._t("model_search"),
            prefix_icon=ft.Icons.SEARCH,
            dense=True,
            border_radius=14,
            width=max(240, (self.page.width or 380) - 32),
            on_change=lambda e: render(),
        )
        chips_row = ft.Row(spacing=8, scroll=ft.ScrollMode.AUTO)
        list_col = ft.Column(spacing=2, scroll=ft.ScrollMode.AUTO, expand=True)
        height = int(min(540, max(320, (self.page.height or 720) * 0.72)))

        def chip(label: str, key: str) -> ft.Container:
            return self._chip(
                label,
                state["filter"] == key,
                lambda e, k=key: (state.__setitem__("filter", k), render()),
            )

        def matches(model: engine.ModelInfo, query: str) -> bool:
            active = state["filter"]
            if active == "flux" and model.family != "FLUX" and "flux" not in model.id.lower():
                return False
            if active == "video" and not model.is_video:
                return False
            if active == "fast" and model.quality_label != engine.QUALITY_FAST:
                return False
            if not query:
                return True
            haystack = f"{model.id} {model.name} {model.family}".lower()
            return all(part in haystack for part in query.split())

        def render(_event: Any = None) -> None:
            query = (search.value or "").strip().lower()
            chips_row.controls = [
                chip(self._t("all"), "all"),
                chip(self._t("filter_flux"), "flux"),
                chip(self._t("filter_video"), "video"),
                chip(self._t("filter_fast"), "fast"),
            ]
            models = [m for m in self._models_for(kind) if matches(m, query)]
            rows: list[ft.Control] = []
            for model in models:
                selected = model.id == self.model_ids.get(kind)
                rows.append(
                    ft.ListTile(
                        content_padding=ft.Padding.symmetric(horizontal=8, vertical=2),
                        leading=ft.Icon(
                            ft.Icons.MOVIE if model.is_video else ft.Icons.IMAGE,
                            color=ft.Colors.PRIMARY if selected else ft.Colors.ON_SURFACE_VARIANT,
                        ),
                        title=ft.Text(
                            model.label,
                            size=14,
                            weight=ft.FontWeight.W_600 if selected else ft.FontWeight.NORMAL,
                            max_lines=2,
                            overflow=ft.TextOverflow.ELLIPSIS,
                        ),
                        subtitle=ft.Text(
                            f"{model.family or model.provider} · {self._quality(model.quality_label)}",
                            size=11,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                        ),
                        trailing=ft.Text(
                            self._price(model.price_label),
                            size=12,
                            color=ft.Colors.PRIMARY,
                            weight=ft.FontWeight.W_600,
                        ),
                        selected=selected,
                        on_click=lambda e, m=model: choose(m),
                    )
                )
            if not rows:
                rows.append(
                    ft.Container(
                        padding=24,
                        content=ft.Column(
                            [
                                ft.Icon(ft.Icons.SEARCH_OFF, color=ft.Colors.ON_SURFACE_VARIANT),
                                ft.Text(self._t("no_models"), color=ft.Colors.ON_SURFACE_VARIANT),
                            ],
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                            spacing=8,
                        ),
                    )
                )
            list_col.controls = rows
            try:
                sheet.update()
            except Exception:  # noqa: BLE001
                pass

        def choose(model: engine.ModelInfo) -> None:
            self.model_ids[kind] = model.id
            try:
                self.page.pop_dialog()
            except Exception:  # noqa: BLE001
                pass
            self.show_tab()

        sheet = ft.BottomSheet(
            show_drag_handle=True,
            scrollable=False,
            content=ft.Container(
                height=height,
                padding=ft.Padding.only(left=16, right=16, top=4, bottom=12),
                content=ft.Column(
                    [
                        ft.Text(self._t("choose_model"), size=18, weight=ft.FontWeight.BOLD),
                        search,
                        chips_row,
                        ft.Divider(height=1),
                        list_col,
                    ],
                    spacing=10,
                    expand=True,
                    horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                ),
            ),
        )
        render()
        self.page.show_dialog(sheet)

    # -- tab switching --------------------------------------------------
    def show_tab(self, index: int | None = None) -> None:
        if index is None:
            index = self.tab
        self.tab = index
        try:
            self.nav.selected_index = index
        except Exception:  # noqa: BLE001
            pass
        if not self.booted:
            return
        if index == 0:
            self.body.content = self._studio("image")
        elif index == 1:
            self.body.content = self._studio("video")
        elif index == 2:
            self.gallery = engine.gallery_files()
            self.body.content = self._gallery_screen()
        elif index == 3:
            self.body.content = self._keys_screen()
        else:
            self.body.content = self._settings_screen()
        try:
            self.page.update()
        except Exception:  # noqa: BLE001
            pass

    # -- UI primitives --------------------------------------------------
    def _card(
        self,
        content: ft.Control,
        padding: int = 14,
        on_click: Any = None,
        bgcolor: Any = None,
        border: Any = None,
    ) -> ft.Container:
        return ft.Container(
            content=content,
            padding=padding,
            border_radius=20,
            bgcolor=bgcolor or ft.Colors.SURFACE_CONTAINER_LOW,
            border=border,
            on_click=on_click,
        )

    def _chip(self, label: str, selected: bool, on_click: Any, icon: Any = None) -> ft.Container:
        controls: list[ft.Control] = []
        if icon is not None:
            controls.append(ft.Icon(icon, size=16,
                                    color=ft.Colors.ON_PRIMARY_CONTAINER if selected
                                    else ft.Colors.ON_SURFACE_VARIANT))
        controls.append(
            ft.Text(
                label,
                size=13,
                weight=ft.FontWeight.W_600 if selected else ft.FontWeight.NORMAL,
                color=ft.Colors.ON_PRIMARY_CONTAINER if selected else ft.Colors.ON_SURFACE_VARIANT,
            )
        )
        return ft.Container(
            content=ft.Row(controls, spacing=5, tight=True),
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            border_radius=999,
            bgcolor=ft.Colors.PRIMARY_CONTAINER if selected else ft.Colors.SURFACE_CONTAINER_HIGH,
            border=ft.Border.all(1, ft.Colors.PRIMARY if selected else ft.Colors.OUTLINE_VARIANT),
            on_click=on_click,
        )

    def _small_action(self, label: str, icon: Any, on_click: Any) -> ft.OutlinedButton:
        return ft.OutlinedButton(
            content=ft.Text(label, size=12),
            icon=icon,
            height=40,
            on_click=on_click,
        )

    def _content_width(self, inset: int = 32) -> float:
        """Width of a form control between the screen paddings.

        Flet's Dropdown keeps its intrinsic width inside a stretched Column,
        so the mobile forms set it explicitly instead of relying on layout.
        """
        width = self.page.width or 380
        return max(220, width - inset)

    def _screen(self, controls: list[ft.Control]) -> ft.Control:
        # ScrollMode.ADAPTIVE gives the native iOS bounce and keeps the form
        # scrollable while the software keyboard is open, so the Generate
        # button is never trapped behind the keyboard.
        return ft.Container(
            expand=True,
            padding=ft.Padding.only(left=16, right=16, top=14, bottom=32),
            content=ft.Column(
                controls=controls,
                spacing=12,
                scroll=ft.ScrollMode.ADAPTIVE,
                expand=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
        )

    def _studio_header(self, kind: str) -> ft.Control:
        title = self._t("tab_photo" if kind == "image" else "tab_video")
        cred = self._current_credential()
        subtitle = cred.display_name if cred else "AetherForge Mobile"
        return ft.Row(
            controls=[
                ft.Column(
                    controls=[
                        ft.Text(title, size=26, weight=ft.FontWeight.BOLD),
                        ft.Text(subtitle, size=12, color=ft.Colors.ON_SURFACE_VARIANT,
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ],
                    spacing=2,
                    expand=True,
                ),
                ft.IconButton(
                    icon=ft.Icons.REFRESH,
                    tooltip=self._t("refresh"),
                    on_click=lambda e: self._refresh_models(),
                ),
            ],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    def _provider_picker(self) -> ft.Control:
        options = [
            ft.DropdownOption(key=cred.id, text=cred.display_name)
            for cred in self.credentials
        ]
        return ft.Dropdown(
            label=self._t("provider"),
            value=self.provider_id or None,
            options=options,
            on_select=self._on_provider_change,
            dense=True,
            border_radius=14,
            leading_icon=ft.Icons.KEY,
            width=self._content_width(32),
        )

    def _model_card(self, kind: str) -> ft.Control:
        model = self._current_model(kind)
        if model is None:
            if self.loading_models:
                content = ft.Row(
                    [
                        ft.ProgressRing(width=18, height=18, stroke_width=2),
                        ft.Text(self._t("scanning"), color=ft.Colors.ON_SURFACE_VARIANT),
                    ],
                    spacing=10,
                )
            else:
                content = ft.Row(
                    [
                        ft.Icon(ft.Icons.TUNE, color=ft.Colors.ON_SURFACE_VARIANT),
                        ft.Text(self._t("choose_model"), color=ft.Colors.ON_SURFACE_VARIANT),
                    ],
                    spacing=10,
                )
            return self._card(content, on_click=lambda e: self._open_model_sheet(kind))

        quality = model.quality_label
        accent = QUALITY_COLORS.get(quality, "#78909C")
        return self._card(
            ft.Column(
                [
                    ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text(model.label, size=15, weight=ft.FontWeight.W_600,
                                            max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                                    ft.Text(
                                        f"{model.family or model.provider}",
                                        size=11,
                                        color=ft.Colors.ON_SURFACE_VARIANT,
                                    ),
                                ],
                                spacing=2,
                                expand=True,
                            ),
                            ft.Column(
                                [
                                    ft.Text(self._price(model.price_label), size=13,
                                            weight=ft.FontWeight.W_600, color=ft.Colors.PRIMARY),
                                    ft.Text(self._t("price"), size=10,
                                            color=ft.Colors.ON_SURFACE_VARIANT),
                                ],
                                spacing=1,
                                horizontal_alignment=ft.CrossAxisAlignment.END,
                            ),
                            ft.Icon(ft.Icons.EXPAND_MORE, color=ft.Colors.ON_SURFACE_VARIANT),
                        ],
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        [
                            ft.Container(
                                padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                                border_radius=999,
                                bgcolor=ft.Colors.with_opacity(0.16, accent),
                                content=ft.Text(self._quality(quality), size=10, color=accent,
                                                weight=ft.FontWeight.W_600),
                            ),
                        ],
                        spacing=6,
                    ),
                ],
                spacing=8,
            ),
            padding=12,
            on_click=lambda e: self._open_model_sheet(kind),
        )

    # -- studio screen --------------------------------------------------
    def _section_label(self, text: str) -> ft.Text:
        return ft.Text(
            text.upper(),
            size=10,
            weight=ft.FontWeight.W_600,
            color=ft.Colors.ON_SURFACE_VARIANT,
        )

    def _no_keys_card(self) -> ft.Control:
        return self._card(
            ft.Column(
                [
                    ft.Row(
                        [
                            ft.Icon(ft.Icons.KEY, color=ft.Colors.PRIMARY),
                            ft.Text(self._t("no_keys"), size=15, weight=ft.FontWeight.W_600),
                        ],
                        spacing=8,
                    ),
                    ft.Text(self._t("keys_desc"), size=12, color=ft.Colors.ON_SURFACE_VARIANT),
                    ft.FilledButton(
                        content=ft.Text(self._t("go_keys")),
                        icon=ft.Icons.KEY,
                        height=44,
                        on_click=lambda e: self._switch_tab(3),
                    ),
                ],
                spacing=10,
            )
        )

    def _result_section(self, kind: str) -> ft.Control:
        entry = self.results.get(kind)
        if not entry:
            return self._card(
                ft.Container(
                    height=130,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Column(
                        [
                            ft.Icon(ft.Icons.AUTO_AWESOME, size=30,
                                    color=ft.Colors.ON_SURFACE_VARIANT),
                            ft.Text(self._t("empty_result"), size=12,
                                    color=ft.Colors.ON_SURFACE_VARIANT),
                        ],
                        spacing=6,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )
        path, actual_kind = entry
        if actual_kind == "video":
            preview: ft.Control = ft.Container(
                height=190,
                alignment=ft.Alignment.CENTER,
                bgcolor=ft.Colors.BLACK,
                border_radius=14,
                content=ft.Column(
                    [
                        ft.Icon(ft.Icons.PLAY_CIRCLE_OUTLINE, size=64, color=ft.Colors.WHITE),
                        ft.Text(self._t("video_badge"), size=11,
                                color=ft.Colors.with_opacity(0.7, ft.Colors.WHITE)),
                    ],
                    spacing=4,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                on_click=lambda e: self._open_viewer(path, actual_kind),
            )
        else:
            preview = ft.Container(
                height=190,
                border_radius=14,
                clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                content=ft.Image(src=path, fit=ft.BoxFit.COVER, expand=True),
                on_click=lambda e: self._open_viewer(path, actual_kind),
            )
        return self._card(
            ft.Column(
                [
                    preview,
                    ft.Row(
                        [
                            ft.TextButton(
                                content=ft.Text(self._t("save_files"), size=12),
                                icon=ft.Icons.SAVE_ALT,
                                on_click=lambda e: self.page.run_task(
                                    self._save_file, path, actual_kind
                                ),
                            ),
                            ft.TextButton(
                                content=ft.Text(self._t("save_photos"), size=12),
                                icon=ft.Icons.PHOTO_LIBRARY,
                                on_click=lambda e: self.page.run_task(
                                    self._save_to_photos, path
                                ),
                            ),
                            ft.TextButton(
                                content=ft.Text(self._t("open"), size=12),
                                icon=ft.Icons.OPEN_IN_FULL,
                                on_click=lambda e: self._open_viewer(path, actual_kind),
                            ),
                        ],
                        spacing=0,
                        run_spacing=0,
                        wrap=True,
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                ],
                spacing=6,
            ),
            padding=10,
        )

    def _studio(self, kind: str) -> ft.Control:
        controls: list[ft.Control] = [self._studio_header(kind)]
        if not self.credentials:
            controls.append(self._no_keys_card())
            controls.append(self._section_label(self._t("result")))
            controls.append(self._result_section(kind))
            return self._screen(controls)

        controls.append(self._provider_picker())
        controls.append(self._section_label(self._t("model")))
        controls.append(self._model_card(kind))

        prompt_field = ft.TextField(
            value=self.prompts.get(kind, ""),
            hint_text=self._t("prompt_hint"),
            multiline=True,
            min_lines=4,
            max_lines=7,
            filled=True,
            border_radius=16,
            text_size=14,
            on_change=lambda e, k=kind: self.prompts.__setitem__(k, e.control.value),
            # When the iOS keyboard opens we scroll the form ourselves so the
            # Generate button stays visible above the keyboard.
            on_focus=lambda e, k=kind: self.page.run_task(self._reveal_generate, k),
        )
        controls.append(prompt_field)
        controls.append(
            ft.Row(
                [
                    self._small_action(
                        self._t("paste"), ft.Icons.CONTENT_PASTE,
                        lambda e, k=kind: self.page.run_task(self._paste, k),
                    ),
                    self._small_action(
                        self._t("enhance"), ft.Icons.AUTO_AWESOME,
                        lambda e, k=kind: self.page.run_task(self._enhance, k),
                    ),
                    self._small_action(
                        self._t("add_reference"), ft.Icons.ADD_PHOTO_ALTERNATE,
                        lambda e, k=kind: self.page.run_task(self._pick_reference, k),
                    ),
                ],
                spacing=8,
                wrap=True,
            )
        )

        reference = self.refs.get(kind) or ""
        if reference and Path(reference).exists():
            controls.append(
                ft.Container(
                    padding=8,
                    border_radius=16,
                    bgcolor=ft.Colors.SURFACE_CONTAINER_HIGH,
                    content=ft.Row(
                        [
                            ft.Image(src=reference, width=54, height=54,
                                     fit=ft.BoxFit.COVER, border_radius=10),
                            ft.Column(
                                [
                                    ft.Text(self._t("reference"), size=13,
                                            weight=ft.FontWeight.W_600),
                                    ft.Text(Path(reference).name, size=10,
                                            color=ft.Colors.ON_SURFACE_VARIANT,
                                            max_lines=1,
                                            overflow=ft.TextOverflow.ELLIPSIS),
                                ],
                                spacing=2,
                                expand=True,
                            ),
                            ft.IconButton(
                                icon=ft.Icons.CLOSE,
                                tooltip=self._t("remove_reference"),
                                on_click=lambda e, k=kind: self._clear_reference(k),
                            ),
                        ],
                        spacing=8,
                    ),
                )
            )

        controls.append(self._section_label(self._t("aspect")))
        controls.append(
            ft.Row(
                [
                    self._chip(
                        f"{aspect} · {_aspect_label(self.lang, aspect)}",
                        self.aspects.get(kind) == aspect,
                        lambda e, a=aspect, k=kind: self._set_aspect(k, a),
                    )
                    for aspect in ("9:16", "1:1", "16:9", "4:3")
                ],
                spacing=8,
                scroll=ft.ScrollMode.AUTO,
            )
        )

        if kind == "image":
            controls.append(self._section_label(self._t("count")))
            controls.append(
                ft.Row(
                    [
                        self._chip(
                            str(number),
                            self.counts.get(kind, 1) == number,
                            lambda e, n=number: self._set_count(kind, n),
                        )
                        for number in (1, 2, 3, 4)
                    ],
                    spacing=8,
                )
            )
        else:
            controls.append(self._section_label(self._t("seconds")))
            controls.append(
                ft.Row(
                    [
                        self._chip(
                            f"{seconds}s",
                            self.duration == seconds,
                            lambda e, s=seconds: self._set_duration(s),
                        )
                        for seconds in (5, 10)
                    ],
                    spacing=8,
                )
            )

        negative_field = ft.TextField(
            value=self.negatives.get(kind, ""),
            hint_text=self._t("negative_hint"),
            label=self._t("negative"),
            dense=True,
            border_radius=14,
            text_size=12,
            on_change=lambda e, k=kind: self.negatives.__setitem__(k, e.control.value),
        )
        controls.append(negative_field)

        busy_here = self.busy and self.active_kind == kind
        button_label = self._t("generating") if busy_here else self._t("generate")
        generate_button = ft.FilledButton(
            content=ft.Row(
                [
                    ft.Icon(ft.Icons.BOLT, color=ft.Colors.ON_PRIMARY),
                    ft.Text(button_label, size=16, weight=ft.FontWeight.BOLD,
                            color=ft.Colors.ON_PRIMARY),
                ],
                spacing=8,
                alignment=ft.MainAxisAlignment.CENTER,
            ),
            height=56,
            disabled=self.busy,
            key=f"generate_{kind}",
            on_click=lambda e, k=kind: self._start_generation(k),
        )
        controls.append(ft.Container(content=generate_button, padding=ft.Padding.only(top=4)))

        progress_bar = ft.ProgressBar(
            value=max(0.0, min(1.0, self.progress / 100)) if busy_here else 0,
            height=6,
            border_radius=3,
            visible=busy_here,
        )
        status_text = ft.Text(
            self.status or self._t("generating_hint"),
            size=11,
            color=ft.Colors.ON_SURFACE_VARIANT,
            max_lines=3,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        controls.append(progress_bar)
        controls.append(
            ft.Row(
                [
                    ft.Container(content=status_text, expand=True),
                    ft.TextButton(
                        content=ft.Text(self._t("cancel"), size=12),
                        icon=ft.Icons.STOP_CIRCLE,
                        visible=busy_here,
                        on_click=lambda e: self._cancel_generation(),
                    ),
                ],
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        )

        controls.append(self._section_label(self._t("result")))
        controls.append(self._result_section(kind))

        self.live[kind] = {
            "bar": progress_bar,
            "status": status_text,
            "generate": generate_button,
        }
        return self._screen(controls)

    async def _reveal_generate(self, kind: str) -> None:
        """Keep the Generate button above the iOS software keyboard.

        iOS animates the keyboard for ~250-300 ms, and Flutter resizes the
        viewport during that time. Waiting a moment and then scrolling by
        ``ScrollKey`` gives the same behaviour users expect from native apps.
        """
        await asyncio.sleep(0.35)
        try:
            await self.page.scroll_to(
                scroll_key=f"generate_{kind}",
                duration=260,
                curve=ft.AnimationCurve.EASE_OUT,
            )
        except Exception:  # noqa: BLE001 - older Flet builds have no scroll keys
            pass

    # -- form setters ---------------------------------------------------
    def _set_aspect(self, kind: str, aspect: str) -> None:
        self.aspects[kind] = aspect
        self.show_tab()

    def _set_count(self, kind: str, count: int) -> None:
        self.counts[kind] = count
        self.show_tab()

    def _set_duration(self, seconds: int) -> None:
        self.duration = seconds
        self.show_tab()

    def _clear_reference(self, kind: str) -> None:
        self.refs[kind] = ""
        self.show_tab()

    # -- prompt actions -------------------------------------------------
    async def _paste(self, kind: str) -> None:
        value = await self._clipboard_get()
        if value.strip():
            self.prompts[kind] = value.strip()
            self.show_tab()
            self.toast(self._t("done"))
        else:
            self.toast(self._t("clipboard_empty"))

    async def _enhance(self, kind: str) -> None:
        if self.busy:
            return
        prompt = self.prompts.get(kind, "").strip()
        cred = self._current_credential()
        if not prompt:
            self.toast(self._t("prompt_hint"))
            return
        if cred is None:
            self._switch_tab(3)
            return
        self.busy = True
        self.active_kind = kind
        self.status = self._t("enhancing")
        self.show_tab()
        try:
            model_id = engine.text_model_for(cred, self.models) if self.models else ""
            text = await engine.Generator(cred).enhance(prompt, model_id)
            self.prompts[kind] = text
            self.status = self._t("done")
        except Exception as exc:  # noqa: BLE001
            self.status = str(exc)[:300]
            self.toast(str(exc)[:300])
        finally:
            self.busy = False
            self.show_tab()

    async def _pick_reference(self, kind: str) -> None:
        try:
            files = await self.files.pick_files(
                dialog_title=self._t("add_reference"),
                file_type=ft.FilePickerFileType.IMAGE,
                allow_multiple=False,
                with_data=True,
            )
        except Exception as exc:  # noqa: BLE001
            self.toast(f"{type(exc).__name__}: {exc}")
            return
        if not files:
            return
        item = files[0]
        path = await asyncio.to_thread(
            engine.materialize_reference,
            item.path,
            item.bytes,
            item.name or "reference.png",
        )
        if path is None:
            self.toast(self._t("error"))
            return
        self.refs[kind] = str(path)
        self.show_tab()

    # -- generation -----------------------------------------------------
    def _start_generation(self, kind: str) -> None:
        if self.busy:
            return
        cred = self._current_credential()
        model = self._current_model(kind)
        prompt = self.prompts.get(kind, "").strip()
        if cred is None:
            self.toast(self._t("no_keys"))
            self._switch_tab(3)
            return
        if model is None:
            self.toast(self._t("choose_model"))
            return
        if not prompt:
            self.toast(self._t("prompt_hint"))
            return
        self.busy = True
        self.cancel_flag = False
        self.progress = 0
        self.status = self._t("generating")
        self.active_kind = kind
        self.show_tab()
        self.page.run_task(self._generation_task, kind, cred, model, prompt)

    def _cancel_generation(self) -> None:
        self.cancel_flag = True
        self.status = self._t("cancel") + "…"
        live = self.live.get(self.active_kind, {})
        if live.get("status"):
            live["status"].value = self.status
        try:
            self.page.update()
        except Exception:  # noqa: BLE001
            pass

    def _progress_callback(self, kind: str, message: str, value: int) -> None:
        self.status = message
        self.progress = max(0, min(100, int(value)))
        live = self.live.get(kind, {})
        try:
            if live.get("bar") is not None:
                live["bar"].value = self.progress / 100
                live["bar"].visible = True
            if live.get("status") is not None:
                live["status"].value = message
            self.page.update()
        except Exception:  # noqa: BLE001
            pass

    async def _generation_task(
        self,
        kind: str,
        cred: engine.Credential,
        model: engine.ModelInfo,
        prompt: str,
    ) -> None:
        result: engine.GenerationResult | None = None
        try:
            generator = engine.Generator(
                cred,
                progress=lambda message, value: self._progress_callback(kind, message, value),
                cancel=lambda: self.cancel_flag,
            )
            text_model = engine.text_model_for(cred, self.models) if self.models else ""
            result = await generator.generate(
                model,
                prompt,
                kind=kind,
                aspect=self.aspects.get(kind, "1:1"),
                reference=self.refs.get(kind) or None,
                count=self.counts.get(kind, 1),
                negative=self.negatives.get(kind, ""),
                duration=self.duration,
                resolution=self.resolution,
                text_model=text_model,
            )
            self.results[kind] = (result.path, result.kind)
            self.gallery = engine.gallery_files()
            self.status = self._t("done")
            self.progress = 100
        except engine.GenerationCancelled:
            self.status = self._t("cancel")
        except Exception as exc:  # noqa: BLE001
            self.status = str(exc)[:400]
            self.toast(str(exc)[:300])
        finally:
            self.busy = False
            self.cancel_flag = False
            self.show_tab()
        if result and result.path:
            self._open_viewer(result.path, result.kind)

    # -- result actions -------------------------------------------------
    async def _save_file(self, path: str, kind: str) -> None:
        """Save through the native iOS document picker ("Save to Files").

        Flet passes ``src_bytes`` to ``UIDocumentPickerViewController``, so the
        file lands in Files / iCloud Drive / On My iPhone without any storage
        permission. If the picker is unavailable the file is still copied into
        Documents/AetherForge, which the Files app shows as well.
        """
        suffix = Path(path).suffix or (".mp4" if kind == "video" else ".png")
        nice_name = f"AetherForge_{time.strftime('%Y%m%d_%H%M%S')}{suffix}"
        try:
            payload = await asyncio.to_thread(engine.export_bytes, path)
            saved = await self.files.save_file(
                dialog_title=self._t("save_files"),
                file_name=nice_name,
                # CUSTOM + allowed_extensions maps to a UTType on iOS, which
                # keeps .mp4/.png/.webp intact instead of re-encoding.
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=[suffix.lstrip(".").lower()],
                src_bytes=payload,
            )
        except Exception:  # noqa: BLE001 - fall back to the Documents folder
            saved = None
        if saved:
            self.toast(f"{self._t('saved_files')}: {Path(str(saved)).name}")
            return
        try:
            location = await asyncio.to_thread(engine.save_to_gallery, path, kind)
            self.toast(f"{self._t('saved_files')}: {location}")
        except Exception as exc:  # noqa: BLE001
            self.toast(f"{self._t('error')}: {exc}")

    async def _share_file(self, path: str) -> None:
        """Open the iOS share sheet (Save Image / Save Video writes to Photos)."""
        try:
            share_file = ft.ShareFile(
                path=path,
                mime_type=engine.mime_for(path),
                name=Path(path).name,
            )
            sheet = self.share if self.share is not None else getattr(self.page, "share", None)
            if sheet is None:
                raise RuntimeError("Share sheet is unavailable")
            await sheet.share_files([share_file], title="AetherForge")
        except Exception as exc:  # noqa: BLE001
            self.toast(f"{self._t('error')}: {exc}")

    async def _save_to_photos(self, path: str) -> None:
        """Photos is written by the share sheet ('Save Image' / 'Save Video')."""
        await self._share_file(path)

    def _open_viewer(self, path: str, kind: str) -> None:
        extra_controls: list[ft.Control] = []
        hint: ft.Control | None = None
        if kind == "video":
            if fv is None:
                # No flet-video extension: still offer export without playback.
                body: ft.Control = ft.Container(
                    height=190,
                    bgcolor=ft.Colors.BLACK,
                    border_radius=16,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Column(
                        [
                            ft.Icon(ft.Icons.PLAY_CIRCLE_OUTLINE, size=64,
                                    color=ft.Colors.WHITE),
                            ft.Text(Path(path).name, size=11,
                                    color=ft.Colors.with_opacity(0.7, ft.Colors.WHITE),
                                    max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        ],
                        spacing=6,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
                self.toast(self._t("error"))
            else:
                state = {"muted": True}
                player = fv.Video(
                    playlist=[fv.VideoMedia(path)],
                    autoplay=True,
                    muted=True,       # background Music/Podcasts keeps playing
                    volume=0,
                    wakelock=True,
                    height=300,
                    expand=True,
                    fit=ft.BoxFit.CONTAIN,
                    fill_color=ft.Colors.BLACK,
                )
                sound_button = ft.IconButton(
                    icon=ft.Icons.VOLUME_OFF,
                    icon_color=ft.Colors.ON_SURFACE,
                    tooltip=self._t("sound_on"),
                )

                def toggle_sound(_event: Any = None) -> None:
                    state["muted"] = not state["muted"]
                    player.muted = state["muted"]
                    player.volume = 0 if state["muted"] else 80
                    sound_button.icon = (
                        ft.Icons.VOLUME_OFF if state["muted"] else ft.Icons.VOLUME_UP
                    )
                    sound_button.tooltip = self._t(
                        "sound_on" if state["muted"] else "sound_off"
                    )
                    try:
                        self.page.update()
                    except Exception:  # noqa: BLE001
                        pass

                sound_button.on_click = toggle_sound
                extra_controls.append(sound_button)
                body = ft.Container(
                    content=player,
                    height=310,
                    bgcolor=ft.Colors.BLACK,
                    border_radius=16,
                    clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                )
                hint = ft.Text(
                    self._t("mute_hint"),
                    size=10,
                    color=ft.Colors.ON_SURFACE_VARIANT,
                    max_lines=2,
                )
        else:
            body = ft.Container(
                height=min(440, max(260, (self.page.height or 700) * 0.52)),
                bgcolor=ft.Colors.BLACK,
                border_radius=16,
                clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                content=ft.InteractiveViewer(
                    content=ft.Image(src=path, fit=ft.BoxFit.CONTAIN, expand=True),
                    min_scale=1,
                    max_scale=5,
                    expand=True,
                ),
            )

        buttons = ft.Row(
            [
                *extra_controls,
                ft.TextButton(
                    content=ft.Text(self._t("save_files"), size=12),
                    icon=ft.Icons.SAVE_ALT,
                    on_click=lambda e: self.page.run_task(self._save_file, path, kind),
                ),
                ft.TextButton(
                    content=ft.Text(self._t("save_photos"), size=12),
                    icon=ft.Icons.PHOTO_LIBRARY,
                    on_click=lambda e: self.page.run_task(self._save_to_photos, path),
                ),
                ft.TextButton(
                    content=ft.Text(self._t("share"), size=12),
                    icon=ft.Icons.IOS_SHARE,
                    on_click=lambda e: self.page.run_task(self._share_file, path),
                ),
            ],
            spacing=2,
            run_spacing=2,
            wrap=True,
        )
        content_controls: list[ft.Control] = [body, buttons]
        if hint is not None:
            content_controls.append(hint)
        dialog = ft.AlertDialog(
            title=ft.Text(self._t("result"), size=18, weight=ft.FontWeight.BOLD),
            content=ft.Container(
                width=min(400, max(280, (self.page.width or 400) - 56)),
                content=ft.Column(content_controls, spacing=6, tight=True),
            ),
            actions=[
                ft.TextButton(
                    content=ft.Text(self._t("close")),
                    on_click=lambda e: self.page.pop_dialog(),
                ),
            ],
        )
        self.page.show_dialog(dialog)

    # -- gallery --------------------------------------------------------
    def _plain_header(self, title: str, subtitle: str = "") -> ft.Control:
        return ft.Row(
            controls=[
                ft.Column(
                    controls=[
                        ft.Text(title, size=26, weight=ft.FontWeight.BOLD),
                        ft.Text(subtitle or "AetherForge Mobile", size=12,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                    ],
                    spacing=2,
                    expand=True,
                ),
            ]
        )

    def _gallery_screen(self) -> ft.Control:
        self.gallery = engine.gallery_files()
        header = ft.Row(
            controls=[
                self._plain_header(self._t("tab_gallery")),
                ft.IconButton(
                    icon=ft.Icons.REFRESH,
                    tooltip=self._t("refresh"),
                    on_click=lambda e: self.show_tab(),
                ),
            ],
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
        if not self.gallery:
            empty = self._card(
                ft.Container(
                    height=240,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Column(
                        [
                            ft.Icon(ft.Icons.PHOTO_LIBRARY, size=54,
                                    color=ft.Colors.ON_SURFACE_VARIANT),
                            ft.Text(self._t("empty_gallery"), size=16,
                                    weight=ft.FontWeight.W_600),
                            ft.Text(self._t("empty_gallery_hint"), size=12,
                                    color=ft.Colors.ON_SURFACE_VARIANT),
                            ft.FilledButton(
                                content=ft.Text(self._t("generate")),
                                icon=ft.Icons.BOLT,
                                on_click=lambda e: self._switch_tab(0),
                            ),
                        ],
                        spacing=10,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )
            return self._screen([header, empty])

        grid = ft.GridView(
            expand=True,
            runs_count=2,
            max_extent=190,
            spacing=8,
            run_spacing=8,
            child_aspect_ratio=0.78,
            padding=ft.Padding.only(bottom=16),
        )
        for item in self.gallery:
            grid.controls.append(self._gallery_tile(item))
        return ft.Container(
            expand=True,
            padding=ft.Padding.only(left=16, right=16, top=14, bottom=4),
            content=ft.Column(
                controls=[header, grid],
                spacing=10,
                expand=True,
            ),
        )

    def _gallery_tile(self, item: dict[str, Any]) -> ft.Control:
        path = str(item["path"])
        kind = str(item.get("kind") or "image")
        name = Path(path).name
        if kind == "video":
            preview: ft.Control = ft.Container(
                expand=True,
                bgcolor=ft.Colors.BLACK,
                alignment=ft.Alignment.CENTER,
                content=ft.Stack(
                    controls=[
                        ft.Icon(ft.Icons.PLAY_CIRCLE_OUTLINE, size=46,
                                color=ft.Colors.WHITE),
                        ft.Container(
                            left=6,
                            bottom=6,
                            padding=ft.Padding.symmetric(horizontal=5, vertical=2),
                            border_radius=6,
                            bgcolor=ft.Colors.with_opacity(0.6, ft.Colors.BLACK),
                            content=ft.Text(self._t("video_badge"), size=8,
                                            color=ft.Colors.WHITE),
                        ),
                    ]
                ),
            )
        else:
            preview = ft.Image(src=path, fit=ft.BoxFit.COVER, expand=True)
        return ft.Container(
            border_radius=16,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            bgcolor=ft.Colors.SURFACE_CONTAINER_LOW,
            content=ft.Column(
                [
                    preview,
                    ft.Container(
                        padding=ft.Padding.only(left=8, right=8, top=4, bottom=4),
                        content=ft.Text(name, size=9,
                                        color=ft.Colors.ON_SURFACE_VARIANT,
                                        max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS),
                    ),
                ],
                spacing=0,
                expand=True,
            ),
            on_click=lambda e: self._open_viewer(path, kind),
            on_long_press=lambda e: self._confirm_delete(path),
        )

    def _confirm_delete(self, path: str) -> None:
        def remove(_event: Any = None) -> None:
            try:
                Path(path).unlink()
            except OSError:
                pass
            try:
                self.page.pop_dialog()
            except Exception:  # noqa: BLE001
                pass
            self.show_tab()

        dialog = ft.AlertDialog(
            title=ft.Text(self._t("delete")),
            content=ft.Text(Path(path).name),
            actions=[
                ft.TextButton(content=ft.Text(self._t("cancel")),
                              on_click=lambda e: self.page.pop_dialog()),
                ft.FilledButton(content=ft.Text(self._t("delete")), on_click=remove),
            ],
        )
        self.page.show_dialog(dialog)

    # -- keys screen ----------------------------------------------------
    def _keys_screen(self) -> ft.Control:
        header = ft.Row(
            controls=[
                self._plain_header(self._t("tab_keys")),
                ft.IconButton(
                    icon=ft.Icons.SEARCH,
                    tooltip=self._t("scan"),
                    on_click=lambda e: self.page.run_task(self._scan_keys),
                ),
            ],
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
        controls: list[ft.Control] = [header]
        controls.append(
            ft.Text(self._t("keys_desc"), size=12, color=ft.Colors.ON_SURFACE_VARIANT)
        )
        # iOS key sources: the UIPasteboard and the system document picker.
        controls.append(
            ft.FilledButton(
                content=ft.Text(self._t("paste_key_clipboard"), size=13),
                icon=ft.Icons.CONTENT_PASTE,
                height=48,
                on_click=lambda e: self.page.run_task(self._paste_key_from_clipboard),
            )
        )
        controls.append(
            ft.OutlinedButton(
                content=ft.Text(self._t("import_config"), size=13),
                icon=ft.Icons.UPLOAD_FILE,
                height=48,
                on_click=lambda e: self.page.run_task(self._import_config_file),
            )
        )
        controls.append(
            ft.Text(
                self._t("import_hint"),
                size=10,
                color=ft.Colors.ON_SURFACE_VARIANT,
            )
        )

        scan_label = self._t("scanning") if self.scanning else self._t("scan")
        controls.append(
            ft.FilledTonalButton(
                content=ft.Text(scan_label),
                icon=ft.Icons.SEARCH,
                height=44,
                disabled=self.scanning,
                on_click=lambda e: self.page.run_task(self._scan_keys),
            )
        )
        if self.scanning:
            controls.append(
                ft.Row(
                    [
                        ft.ProgressRing(width=18, height=18, stroke_width=2),
                        ft.Text(self._t("scanning"), size=12,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                    ],
                    spacing=10,
                )
            )

        controls.append(
            self._card(
                ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Icon(ft.Icons.FOLDER_SPECIAL,
                                        color=ft.Colors.PRIMARY, size=20),
                                ft.Text(self._t("storage_title"), size=13,
                                        weight=ft.FontWeight.W_600),
                            ],
                            spacing=8,
                        ),
                        ft.Text(self._t("storage_hint"), size=10,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                        ft.Text(self._t("keys_secure"), size=10,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                    ],
                    spacing=6,
                ),
                padding=12,
            )
        )

        if not self.credentials:
            controls.append(
                self._card(
                    ft.Column(
                        [
                            ft.Icon(ft.Icons.KEY_OFF, size=34,
                                    color=ft.Colors.ON_SURFACE_VARIANT),
                            ft.Text(self._t("scan_none"), size=14,
                                    weight=ft.FontWeight.W_600),
                        ],
                        spacing=8,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    padding=20,
                )
            )

        for cred in self.credentials:
            selected = cred.id == self.provider_id
            controls.append(
                ft.Container(
                    padding=12,
                    border_radius=18,
                    bgcolor=ft.Colors.PRIMARY_CONTAINER if selected
                    else ft.Colors.SURFACE_CONTAINER_LOW,
                    border=ft.Border.all(1, ft.Colors.PRIMARY if selected
                                         else ft.Colors.OUTLINE_VARIANT),
                    content=ft.Row(
                        [
                            ft.Icon(
                                ft.Icons.KEY,
                                color=ft.Colors.PRIMARY if selected
                                else ft.Colors.ON_SURFACE_VARIANT,
                            ),
                            ft.Column(
                                [
                                    ft.Text(cred.display_name, size=14,
                                            weight=ft.FontWeight.W_600, max_lines=1,
                                            overflow=ft.TextOverflow.ELLIPSIS),
                                    ft.Text(cred.base_url, size=10,
                                            color=ft.Colors.ON_SURFACE_VARIANT,
                                            max_lines=1,
                                            overflow=ft.TextOverflow.ELLIPSIS),
                                    ft.Text(
                                        f"{self._t('source')}: {cred.source}",
                                        size=9,
                                        color=ft.Colors.ON_SURFACE_VARIANT,
                                        max_lines=1,
                                        overflow=ft.TextOverflow.ELLIPSIS,
                                    ),
                                ],
                                spacing=1,
                                expand=True,
                            ),
                            ft.IconButton(
                                icon=ft.Icons.DELETE_OUTLINE,
                                tooltip=self._t("remove_key"),
                                icon_color=ft.Colors.ERROR,
                                on_click=lambda e, c=cred: self._confirm_remove_key(c),
                            ),
                        ],
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    on_click=lambda e, c=cred: self._use_credential(c),
                )
            )

        if self.keys_errors:
            controls.append(
                ft.ExpansionTile(
                    title=ft.Text(f"{self._t('error')} ({len(self.keys_errors)})", size=13),
                    leading=ft.Icon(ft.Icons.WARNING_AMBER, color=ft.Colors.ERROR),
                    controls=[
                        ft.Text(error, size=10, color=ft.Colors.ON_SURFACE_VARIANT,
                                selectable=True)
                        for error in self.keys_errors[:30]
                    ],
                )
            )

        controls.append(
            ft.OutlinedButton(
                content=ft.Text(self._t("add_key")),
                icon=ft.Icons.ADD,
                height=48,
                on_click=lambda e: self._open_add_key_dialog(),
            )
        )
        return self._screen(controls)

    # -- iOS key import -------------------------------------------------
    def _add_credentials(self, found: list[engine.Credential]) -> None:
        """Merge imported credentials, persist them and load their models."""
        if not found:
            return
        for cred in found:
            # Imported keys are not discoverable again (the picker hands over a
            # temporary copy), so they must be persisted as manual entries.
            cred.manual = True
            cred.source = cred.source or "Импорт конфигурации"
        self.credentials = engine.merge_credentials(found + list(self.credentials))
        self.provider_id = found[0].id
        for cred in found:
            self.discoveries.pop(cred.id, None)
        self.models = []
        self.page.run_task(self._persist_keys)
        self.page.run_task(self._save_prefs)
        self.show_tab()
        self.page.run_task(self._ensure_models)

    async def _paste_key_from_clipboard(self) -> None:
        """Read UIPasteboard and auto-detect the provider from the key prefix."""
        text = await self._clipboard_get()
        if not text.strip():
            self.toast(self._t("clipboard_empty"))
            return
        found = await asyncio.to_thread(engine.credentials_from_clipboard, text)
        if found:
            self._add_credentials(found)
            name = engine.provider_title(found[0].provider)
            self.toast(self._t("provider_detected").format(name=name))
            return
        cleaned = text.strip()
        prefill = (
            cleaned
            if 12 <= len(cleaned) <= 400 and " " not in cleaned and "\n" not in cleaned
            else ""
        )
        self.toast(self._t("clipboard_no_key"))
        self._open_add_key_dialog(key_value=prefill)

    async def _import_config_file(self) -> None:
        """Import opencode.json / .env / YAML through the iOS document picker."""
        try:
            files = await self.files.pick_files(
                dialog_title=self._t("import_config"),
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=[
                    "json", "jsonc", "env", "txt",
                    "yaml", "yml", "toml", "conf", "ini",
                ],
                allow_multiple=False,
                with_data=True,
            )
        except Exception as exc:  # noqa: BLE001
            self.toast(f"{type(exc).__name__}: {exc}")
            return
        if not files:
            return
        item = files[0]
        data = item.bytes
        if not data and item.path:
            try:
                data = await asyncio.to_thread(Path(item.path).read_bytes)
            except OSError:
                data = None
        if not data:
            self.toast(self._t("import_empty"))
            return
        found = await asyncio.to_thread(
            engine.config_credentials_from_bytes,
            data,
            item.name or "opencode.json",
        )
        if not found:
            self.toast(self._t("import_empty"))
            return
        self._add_credentials(found)
        self.toast(self._t("imported_keys").format(n=len(found)))

    def _use_credential(self, cred: engine.Credential) -> None:
        self.provider_id = cred.id
        self.models = []
        self._switch_tab(0)
        self.page.run_task(self._ensure_models)
        self.page.run_task(self._save_prefs)

    def _confirm_remove_key(self, cred: engine.Credential) -> None:
        def remove(_event: Any = None) -> None:
            self.credentials = [item for item in self.credentials if item.id != cred.id]
            self.page.run_task(self._persist_keys)
            self.discoveries.pop(cred.id, None)
            if self.provider_id == cred.id:
                self.provider_id = self.credentials[0].id if self.credentials else ""
                self.models = []
            try:
                self.page.pop_dialog()
            except Exception:  # noqa: BLE001
                pass
            self.show_tab()
            self.page.run_task(self._save_prefs)
            if self.credentials:
                self.page.run_task(self._ensure_models)

        self.page.show_dialog(
            ft.AlertDialog(
                title=ft.Text(self._t("remove_key")),
                content=ft.Text(cred.display_name),
                actions=[
                    ft.TextButton(content=ft.Text(self._t("cancel")),
                                  on_click=lambda e: self.page.pop_dialog()),
                    ft.FilledButton(content=ft.Text(self._t("delete")), on_click=remove),
                ],
            )
        )

    def _open_add_key_dialog(
        self,
        key_value: str = "",
        provider_value: str = "",
        base_value: str = "",
    ) -> None:
        detected = provider_value or engine.provider_from_key(key_value)
        base_value = base_value or engine.default_base_for(detected)
        provider = ft.Dropdown(
            label=self._t("provider"),
            value=detected or None,
            options=[ft.DropdownOption(key=key, text=text) for key, text in PROVIDER_OPTIONS],
            dense=True,
            border_radius=14,
        )
        key = ft.TextField(
            label=self._t("key"),
            hint_text="sk-… / bfl-… / pza… / AIza…",
            value=key_value,
            password=True,
            can_reveal_password=True,
            dense=True,
            border_radius=14,
            text_size=13,
        )
        base = ft.TextField(
            label=self._t("base_url"),
            value=base_value,
            hint_text="https://api.example.com/v1",
            dense=True,
            border_radius=14,
            text_size=13,
        )
        label = ft.TextField(
            label=self._t("label"),
            dense=True,
            border_radius=14,
            text_size=13,
        )
        dialog = ft.AlertDialog(
            title=ft.Text(self._t("add_key"), size=18),
            content=ft.Container(
                width=min(400, max(280, (self.page.width or 400) - 56)),
                content=ft.Column([provider, key, base, label], spacing=10, tight=True),
            ),
            actions=[
                ft.TextButton(content=ft.Text(self._t("cancel")),
                              on_click=lambda e: self.page.pop_dialog()),
                ft.FilledButton(
                    content=ft.Text(self._t("save_key")),
                    on_click=lambda e: self.page.run_task(
                        self._add_manual_key, provider, key, base, label, dialog
                    ),
                ),
            ],
        )
        self.page.show_dialog(dialog)

    async def _add_manual_key(
        self,
        provider: ft.Dropdown,
        key: ft.TextField,
        base: ft.TextField,
        label: ft.TextField,
        dialog: ft.AlertDialog,
    ) -> None:
        try:
            cred = engine.make_manual_credential(
                key.value or "",
                base.value or "",
                provider.value or "",
                label.value or "",
            )
        except ValueError as exc:
            self.toast(str(exc))
            return
        self.credentials = engine.merge_credentials([cred] + self.credentials)
        await self._persist_keys()
        self.provider_id = cred.id
        self.discoveries.pop(cred.id, None)
        self.models = []
        try:
            self.page.pop_dialog()
        except Exception:  # noqa: BLE001
            pass
        self.toast(self._t("done"))
        self._switch_tab(0)
        await self._save_prefs()
        await self._ensure_models()

    # -- settings -------------------------------------------------------
    def _settings_screen(self) -> ft.Control:
        controls: list[ft.Control] = [self._plain_header(self._t("tab_settings"))]

        theme_chips: list[ft.Control] = []
        for key, label_key in THEMES:
            theme_chips.append(
                self._chip(
                    self._t(label_key),
                    self.theme_style == key,
                    lambda e, k=key: self._set_theme(k),
                )
            )
        accent_dots: list[ft.Control] = []
        for color in ACCENTS:
            selected = color.lower() == self.accent.lower()
            accent_dots.append(
                ft.Container(
                    width=36,
                    height=36,
                    border_radius=18,
                    bgcolor=color,
                    border=ft.Border.all(3, ft.Colors.ON_SURFACE) if selected else None,
                    alignment=ft.Alignment.CENTER,
                    content=ft.Icon(ft.Icons.CHECK, size=16,
                                    color=ft.Colors.WHITE) if selected else None,
                    on_click=lambda e, c=color: self._set_accent(c),
                )
            )

        language = ft.Dropdown(
            label=self._t("language"),
            value=self.lang,
            options=[ft.DropdownOption(key=code, text=name) for code, name in LANGUAGES],
            dense=True,
            border_radius=14,
            on_select=self._on_language_change,
            width=self._content_width(60),
        )

        controls.append(
            self._card(
                ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Icon(ft.Icons.PALETTE, color=ft.Colors.PRIMARY),
                                ft.Text(self._t("appearance"), size=15,
                                        weight=ft.FontWeight.W_600),
                            ],
                            spacing=8,
                        ),
                        ft.Text(self._t("theme"), size=11,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                        ft.Row(theme_chips, spacing=8, wrap=True, run_spacing=8),
                        ft.Text(self._t("accent"), size=11,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                        ft.Row(accent_dots, spacing=10, wrap=True, run_spacing=10),
                        language,
                        ft.Text(self._t("settings_hint"), size=10,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                    ],
                    spacing=10,
                )
            )
        )

        gallery_count = len(self.gallery or engine.gallery_files())
        controls.append(
            self._card(
                ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Icon(ft.Icons.CLEANING_SERVICES,
                                        color=ft.Colors.PRIMARY),
                                ft.Text(self._t("tab_gallery"), size=15,
                                        weight=ft.FontWeight.W_600),
                                ft.Container(expand=True),
                                ft.Text(str(gallery_count), size=13,
                                        color=ft.Colors.ON_SURFACE_VARIANT),
                            ],
                            spacing=8,
                        ),
                        ft.OutlinedButton(
                            content=ft.Text(self._t("clear_gallery")),
                            icon=ft.Icons.DELETE_OUTLINE,
                            height=44,
                            on_click=lambda e: self.page.run_task(self._clear_gallery),
                        ),
                    ],
                    spacing=10,
                )
            )
        )

        controls.append(
            self._card(
                ft.Column(
                    [
                        ft.Row(
                            [
                                ft.Icon(ft.Icons.INFO_OUTLINE, color=ft.Colors.PRIMARY),
                                ft.Text("AetherForge Mobile", size=15,
                                        weight=ft.FontWeight.W_600),
                            ],
                            spacing=8,
                        ),
                        ft.Text(f"{self._t('version')} {engine.APP_VERSION} · "
                                f"{self._t('ios_note')}", size=12,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                        ft.Text(self._t("disclaimer"), size=11,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                        ft.Text(self._t("storage_hint"), size=10,
                                color=ft.Colors.ON_SURFACE_VARIANT),
                    ],
                    spacing=6,
                )
            )
        )
        return self._screen(controls)

    def _set_theme(self, key: str) -> None:
        self.theme_style = key
        self._apply_theme()
        self.show_tab()
        self.page.run_task(self._save_prefs)

    def _set_accent(self, color: str) -> None:
        self.accent = color
        self._apply_theme()
        self.show_tab()
        self.page.run_task(self._save_prefs)

    def _on_language_change(self, event: ft.Event[ft.Dropdown]) -> None:
        code = str(event.control.value or "en")
        if code not in STRINGS:
            code = "en"
        self.lang = code
        self._build_shell()
        self.page.run_task(self._save_prefs)

    async def _clear_gallery(self) -> None:
        removed = await asyncio.to_thread(engine.clear_gallery)
        self.results.clear()
        self.gallery = []
        self.show_tab()
        self.toast(f"{self._t('gallery_cleared')} ({removed})")

    # -- video playback fallback ---------------------------------------


def main(page: ft.Page) -> None:
    """Flet entry point used by desktop preview and the iOS build."""
    page.title = "AetherForge"
    app = MobileApp(page)
    page.run_task(app.boot)


if __name__ == "__main__":
    ft.run(main)






