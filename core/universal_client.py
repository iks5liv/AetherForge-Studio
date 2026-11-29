"""Universal asynchronous media client for AetherForge Studio.

One client speaks to OpenAI-compatible gateways, OpenRouter, Fal, Replicate,
Black Forest Labs, Google Gemini / Imagen / Veo and generic asynchronous
video APIs.  It normalises authentication, payloads, async task polling and
response parsing so every provider ends up as a :class:`GenerationResult`.

Design goals
------------
* **Smart protocol routing** - the transport is chosen from the credential
  provider, the Base URL host, the API-key prefix and the model category,
  independently of the model catalogue metadata.
* **Universal response extraction** - direct URLs in any field, ``b64_json``,
  ``data[0].url``, ``output``, ``video.url``, ``images[0].url``,
  ``result.sample``, ``generations[0].url`` and media links embedded in text
  or Markdown are all understood.
* **Async task polling** - ``task_id`` / ``request_id`` / ``prediction_id``
  or a pending/processing/queued status automatically switches to polling
  for up to ten minutes while reporting progress to the existing UI bar.
* **Defensive payloads** - a rejected extra parameter (HTTP 400/422) is
  transparently retried with the minimal ``model`` + ``prompt`` body.
* **Exact diagnostics** - HTTP 401/402/403/429 and moderation failures keep
  the server's own message so it can be shown in the existing InfoBar and
  written to the application log.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import mimetypes
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import httpx
from PIL import Image

from .i18n import tr
from .model_discovery import ModelInfo, auth_headers, normalize_provider_name
from .opencode_harvester import (
    Credential,
    provider_from_key,
    provider_from_url,
)


ProgressCallback = Callable[[str, int], None]
CancelCheck = Callable[[], bool]

LOGGER = logging.getLogger("aetherforge.universal")

POLL_INTERVAL = 1.8
BFL_POLL_INTERVAL = 1.5
FAL_POLL_INTERVAL = 1.8
GENERIC_POLL_INTERVAL = 2.0
MAX_POLL_SECONDS = 600
REQUEST_TIMEOUT = 180.0
DOWNLOAD_TIMEOUT = 600.0

DIRECT_ENGINES = {"fal", "replicate", "bfl", "google", "openrouter", "openai", "polza"}
IMAGE_ENGINES = {"fal", "replicate", "bfl", "google", "openrouter", "openai"}


class GenerationError(RuntimeError):
    pass


class GenerationCancelled(RuntimeError):
    pass


class HttpAPIError(GenerationError):
    def __init__(self, status_code: int, message: str, url: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.url = url


@dataclass
class MediaCandidate:
    value: str | bytes
    kind: str
    mime: str = ""
    source: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProviderResult:
    candidates: list[MediaCandidate]
    raw: Any
    endpoint: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class GenerationOutput:
    path: str
    kind: str
    mime: str = ""
    width: int = 0
    height: int = 0
    duration: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)
    db_id: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "kind": self.kind,
            "mime": self.mime,
            "width": self.width,
            "height": self.height,
            "duration": self.duration,
            "meta": self.meta,
            "db_id": self.db_id,
        }


@dataclass
class GenerationResult:
    outputs: list[GenerationOutput]
    model_id: str
    model_name: str
    provider: str
    prompt: str
    negative_prompt: str
    params: dict[str, Any]
    seed: int | None
    elapsed: float
    raw: Any
    endpoint: str = ""
    category: str = "image"

    @property
    def paths(self) -> list[str]:
        return [output.path for output in self.outputs]

    def to_dict(self) -> dict[str, Any]:
        return {
            "outputs": [item.to_dict() for item in self.outputs],
            "model_id": self.model_id,
            "model_name": self.model_name,
            "provider": self.provider,
            "prompt": self.prompt,
            "negative_prompt": self.negative_prompt,
            "params": self.params,
            "seed": self.seed,
            "elapsed": self.elapsed,
            "raw": self.raw,
            "endpoint": self.endpoint,
            "category": self.category,
        }


# ----------------------------------------------------------------------
# Geometry / format tables
# ----------------------------------------------------------------------

ASPECT_DIMENSIONS = {
    "1:1": (1024, 1024),
    "16:9": (1344, 768),
    "9:16": (768, 1344),
    "4:3": (1152, 864),
    "3:4": (864, 1152),
    "3:2": (1216, 832),
    "2:3": (832, 1216),
    "21:9": (1536, 656),
}

VIDEO_SIZE_MAP = {
    "16:9": "1280x720",
    "9:16": "720x1280",
    "1:1": "1024x1024",
    "21:9": "1280x544",
    "4:3": "1024x768",
    "3:4": "768x1024",
}

FAL_IMAGE_SIZE = {
    "1:1": "square_hd",
    "16:9": "landscape_16_9",
    "9:16": "portrait_16_9",
    "4:3": "landscape_4_3",
    "3:4": "portrait_4_3",
}

MIME_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "video/x-matroska": ".mkv",
    "video/x-msvideo": ".avi",
    "application/octet-stream": "",
}

SKIP_MEDIA_KEYS = {
    "polling_url",
    "pollingurl",
    "status_url",
    "statusurl",
    "poll_url",
    "pollurl",
    "cancel_url",
    "cancelurl",
    "webhook_url",
    "webhookurl",
    "request_url",
    "requesturl",
    "response_url",
    "responseurl",
    "documentation_url",
    "documentationurl",
    "billing_url",
    "billingurl",
    "auth_url",
    "authurl",
    "callback_url",
    "callbackurl",
    "notify_url",
    "notifyurl",
}

BAD_URL_PARTS = (
    "poll",
    "status",
    "cancel",
    "webhook",
    "documentation",
    "docs",
    "request",
    "billing",
    "callback",
    "notify",
)

TEXT_MEDIA_KEYS = {
    "content",
    "text",
    "message",
    "answer",
    "response",
    "markdown",
    "caption",
    "output_text",
    "result_text",
    "html",
}

MARKDOWN_MEDIA_RE = re.compile(
    r"!\[[^\]]*\]\(\s*(https?://[^)\s]+|data:[^)\s]+)\s*\)", re.IGNORECASE
)
HTML_MEDIA_RE = re.compile(
    r"<(?:img|video|source)[^>]+src=[\"'](https?://[^\"']+|data:[^\"']+)[\"']",
    re.IGNORECASE,
)
PLAIN_URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+", re.IGNORECASE)
BASE64_RE = re.compile(r"^[A-Za-z0-9+/=\r\n]+$")


# ----------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------


def _clean_prompt(prompt: str, negative: str, supports_negative: bool) -> str:
    text = (prompt or "").strip()
    if negative and not supports_negative:
        text = f"{text}\n\nAvoid: {negative.strip()}"
    return text


def _augment_aspect_prompt(prompt: str, aspect: str) -> str:
    if not aspect or aspect == "1:1":
        return prompt
    return f"{prompt}\n\nComposition: {aspect} aspect ratio."


def _safe_number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int_param(params: dict[str, Any], name: str, default: int = 0) -> int:
    try:
        return int(params.get(name, default))
    except (TypeError, ValueError):
        return default


def _float_param(params: dict[str, Any], name: str, default: float = 0.0) -> float:
    try:
        return float(params.get(name, default))
    except (TypeError, ValueError):
        return default


def _bool_param(params: dict[str, Any], name: str, default: bool = False) -> bool:
    value = params.get(name, default)
    if isinstance(value, bool):
        return value
    return str(value).lower() in {"1", "true", "yes", "on"}


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return json.loads(json.dumps(value, default=str))


def _sanitize_raw(value: Any, depth: int = 0) -> Any:
    if depth > 20:
        return "<…>"
    if isinstance(value, dict):
        return {str(key): _sanitize_raw(item, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_sanitize_raw(item, depth + 1) for item in value]
    if isinstance(value, str):
        if len(value) > 1200 and BASE64_RE.match(value.strip()):
            return f"<binary payload omitted: {len(value)} chars>"
        if value.startswith("data:") and ";base64," in value:
            return value.split(";base64,", 1)[0] + ";base64,<omitted>"
        return value
    return value


def _short(text: Any, limit: int = 900) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    return value[:limit]


def _message_from_payload(payload: Any, depth: int = 0) -> str:
    """Dig the most useful human message out of any error payload."""

    if depth > 8:
        return ""
    if isinstance(payload, str):
        return payload.strip()
    if isinstance(payload, list):
        parts = []
        for item in payload:
            message = _message_from_payload(item, depth + 1)
            if message:
                parts.append(message)
        return "; ".join(dict.fromkeys(parts))
    if isinstance(payload, dict):
        for key in (
            "message",
            "detail",
            "error",
            "failure",
            "reason",
            "error_message",
            "errmsg",
            "msg",
            "description",
        ):
            if key in payload:
                message = _message_from_payload(payload[key], depth + 1)
                if message:
                    return message
        return ""
    return ""


def _error_text_from_bytes(data: bytes | None, limit: int = 900) -> str:
    if not data:
        return ""
    try:
        text = data.decode("utf-8", "replace")
    except Exception:
        return ""
    stripped = text.strip()
    if stripped.startswith(("{", "[")):
        try:
            message = _message_from_payload(json.loads(stripped))
            if message:
                return _short(message, limit)
        except (json.JSONDecodeError, ValueError):
            pass
    return _short(stripped, limit)


def _extract_error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
        message = _message_from_payload(payload)
        if message:
            return _short(message, 900)
    except Exception:
        pass
    text = (response.text or "").strip()
    return _short(text, 900) or response.reason_phrase


def _status_of(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in (
        "status",
        "state",
        "task_status",
        "job_status",
        "generation_status",
        "prediction_status",
    ):
        value = payload.get(key)
        if isinstance(value, str):
            return value.strip().lower()
        if isinstance(value, dict):
            nested = value.get("status") or value.get("state")
            if isinstance(nested, str):
                return nested.strip().lower()
    if isinstance(payload.get("done"), bool):
        return "completed" if payload["done"] else "processing"
    if isinstance(payload.get("completed"), bool):
        return "completed" if payload["completed"] else "processing"
    for nested_key in ("data", "result", "output"):
        nested = payload.get(nested_key)
        if isinstance(nested, dict):
            status = _status_of(nested)
            if status:
                return status
    return ""


def _is_success_status(status: str) -> bool:
    return status in {
        "completed",
        "complete",
        "succeeded",
        "success",
        "ready",
        "done",
        "finished",
        "uploaded",
        "processed",
        "redacted",
    }


def _is_failure_status(status: str) -> bool:
    return status in {
        "failed",
        "failure",
        "error",
        "canceled",
        "cancelled",
        "timeout",
        "timed_out",
        "moderated",
        "rejected",
        "blocked",
        "denied",
        "nsfw",
    }


def _find_nested_value(payload: Any, names: set[str], depth: int = 0) -> Any:
    if depth > 12:
        return None
    if isinstance(payload, dict):
        for key, value in payload.items():
            if str(key).lower() in names and value not in (None, "", [], {}):
                return value
        for value in payload.values():
            found = _find_nested_value(value, names, depth + 1)
            if found is not None:
                return found
    elif isinstance(payload, list):
        for value in payload:
            found = _find_nested_value(value, names, depth + 1)
            if found is not None:
                return found
    return None


def _decode_base64(value: str) -> bytes:
    text = value.strip()
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1]
    text = re.sub(r"\s+", "", text)
    padding = (-len(text)) % 4
    if padding:
        text += "=" * padding
    try:
        return base64.b64decode(text, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise GenerationError("Провайдер вернул повреждённые Base64-данные.") from exc


def _looks_like_base64(text: str) -> bool:
    if len(text) < 64:
        return False
    if re.search(r"[^\S\r\n]", text):
        return False
    return bool(BASE64_RE.match(text))


def _magic_kind(data: bytes) -> tuple[str, str, str] | None:
    """Return (kind, mime, extension) for known media signatures."""

    if not data:
        return None
    head = data[:64]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image", "image/png", ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image", "image/jpeg", ".jpg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image", "image/gif", ".gif"
    if head.startswith(b"BM"):
        return "image", "image/bmp", ".bmp"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image", "image/webp", ".webp"
    if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return "video", "video/x-msvideo", ".avi"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "video", "video/mp4", ".mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        if b"webm" in head.lower():
            return "video", "video/webm", ".webm"
        return "video", "video/x-matroska", ".mkv"
    if head.startswith(b"OggS"):
        return "video", "video/ogg", ".ogv"
    return None


def _suffix_from_url(url: str) -> str:
    try:
        path = url.split("?", 1)[0].split("#", 1)[0]
        suffix = Path(path).suffix.lower()
    except Exception:
        return ""
    if suffix in {
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".bmp",
        ".mp4",
        ".webm",
        ".mov",
        ".mkv",
        ".avi",
        ".ogv",
    }:
        return ".jpg" if suffix == ".jpeg" else suffix
    return ""


def _is_video_url(url: str) -> bool:
    return _suffix_from_url(url) in {".mp4", ".webm", ".mov", ".mkv", ".avi", ".ogv"}


def _is_image_url(url: str) -> bool:
    return _suffix_from_url(url) in {".png", ".jpg", ".webp", ".gif", ".bmp"}


def _mime_from_data_uri(value: str) -> str:
    match = re.match(r"data:([^;,]+)[;,]", value)
    return match.group(1) if match else ""


def _nearest_media_key(key: str) -> str:
    lower = key.lower()
    if any(token in lower for token in ("video", "mp4", "movie", "clip")):
        return "video"
    if any(token in lower for token in ("image", "photo", "picture", "png", "jpg")):
        return "image"
    return ""


def _text_media_urls(text: str) -> list[str]:
    found: list[str] = []
    for regex in (MARKDOWN_MEDIA_RE, HTML_MEDIA_RE):
        for match in regex.finditer(text):
            found.append(match.group(1).strip())
    for match in PLAIN_URL_RE.finditer(text):
        url = match.group(0).rstrip(".,;:")
        if _is_video_url(url) or _is_image_url(url):
            found.append(url)
    return list(dict.fromkeys(found))


def _error_hint(status: int) -> str:
    if status == 401:
        return " (неверный или просроченный API-ключ)"
    if status == 402:
        return " (требуется оплата: закончился баланс ключа)"
    if status == 403:
        return " (доступ запрещён или контент отклонён модерацией)"
    if status == 404:
        return " (эндпоинт не найден)"
    if status == 413:
        return " (файл слишком большой)"
    if status == 415:
        return " (неподдерживаемый формат файла)"
    if status == 422:
        return " (параметры отклонены валидацией)"
    if status == 429:
        return " (превышен лимит запросов, попробуйте позже)"
    if status >= 500:
        return " (внутренняя ошибка провайдера)"
    return ""


def _minimal_body(body: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "model",
        "prompt",
        "n",
        "size",
        "aspect_ratio",
        "duration",
        "image",
        "image_url",
        "input_image",
        "init_image",
        "reference_image",
        "first_frame",
        "last_frame",
        "start_image",
        "end_image",
    }
    minimal = {key: value for key, value in body.items() if key in allowed}
    if "prompt" not in minimal and "messages" in body:
        minimal["messages"] = body["messages"]
    if "size" in minimal and "aspect_ratio" in minimal:
        minimal.pop("aspect_ratio", None)
    return minimal or body


def _mentions_extra_param(message: str, body: dict[str, Any]) -> bool:
    lower = (message or "").lower()
    tokens = (
        "unexpected",
        "unknown",
        "unsupported",
        "not supported",
        "not recognized",
        "unrecognized",
        "extra",
        "additional propert",
        "invalid parameter",
        "invalid field",
        "not allowed",
        "no such",
        "cannot be",
        "does not accept",
        "неизвест",
        "неподдерж",
        "лишн",
        "недопустим",
    )
    if any(token in lower for token in tokens):
        return True
    field_words = ("parameter", "field", "property", "argument", "param")
    for key in body:
        if key.lower() in lower and any(word in lower for word in field_words):
            return True
    return False


def _error_priority(exc: BaseException) -> int:
    if not isinstance(exc, HttpAPIError):
        return 4
    order = {402: 0, 403: 1, 401: 2, 429: 3, 400: 4, 422: 5, 413: 6, 415: 6}
    return order.get(exc.status_code, 6 if exc.status_code >= 500 else 7)


# ----------------------------------------------------------------------
# Universal client
# ----------------------------------------------------------------------


class UniversalClient:
    def __init__(
        self,
        credential: Credential,
        output_dir: str | Path,
        progress: ProgressCallback | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> None:
        self.credential = credential
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.progress_callback = progress
        self.cancel_check = cancel_check or (lambda: False)
        self.provider = self._detect_provider()

    # ------------------------------------------------------------------
    # Plumbing
    # ------------------------------------------------------------------
    def _emit(self, message: str, value: int) -> None:
        if self.progress_callback:
            try:
                self.progress_callback(message, max(0, min(100, int(value))))
            except Exception:
                pass

    def _check_cancel(self) -> None:
        if self.cancel_check():
            raise GenerationCancelled("Генерация отменена пользователем.")

    async def _sleep(self, seconds: float) -> None:
        slept = 0.0
        while slept < seconds:
            self._check_cancel()
            chunk = min(0.25, seconds - slept)
            await asyncio.sleep(chunk)
            slept += chunk

    def _detect_provider(self) -> str:
        declared = normalize_provider_name(self.credential.provider)
        detected = ""
        try:
            detected = provider_from_url(self.credential.base_url)
        except Exception:
            detected = ""
        if detected in DIRECT_ENGINES:
            return detected
        if declared in DIRECT_ENGINES:
            return declared
        if not declared and not detected:
            try:
                from_key = provider_from_key(self.credential.key)
            except Exception:
                from_key = ""
            if from_key in DIRECT_ENGINES:
                return from_key
        return declared or detected

    def _effective_engine(self, model: ModelInfo) -> str:
        category = (model.category or "image").lower()
        provider = self.provider
        if category == "text":
            return (model.engine or "openai_compatible").lower() or "openai_compatible"
        if (provider == "polza" or urlparse_host(self.credential.base_url).endswith("polza.ai")) and category in {
            "image",
            "video",
        }:
            return "polza_media"
        if provider == "fal":
            return "fal"
        if provider == "replicate":
            return "replicate"
        if provider == "bfl":
            return "bfl" if category == "image" else "generic_video"
        if provider == "google":
            return "google"
        if provider == "openrouter":
            return "openrouter" if category == "image" else "generic_video"
        if provider == "openai":
            return "openai"
        engine = (model.engine or "").lower()
        if engine in {"fal", "replicate", "google"}:
            return engine
        if engine == "bfl":
            return "bfl" if category == "image" else "generic_video"
        if engine == "openrouter":
            return "openrouter" if category == "image" else "generic_video"
        if engine == "openai":
            return "openai"
        return "openai_compatible" if category == "image" else "generic_video"

    def _headers(self) -> dict[str, str]:
        provider = self.provider
        if provider == "bfl":
            auth = {"x-key": self.credential.key}
        elif provider == "fal":
            auth = {"Authorization": f"Key {self.credential.key}"}
        elif provider == "google":
            auth = {"x-goog-api-key": self.credential.key}
        elif provider == "replicate":
            auth = {"Authorization": f"Bearer {self.credential.key}"}
        else:
            auth = auth_headers(self.credential)
        headers = {
            "Accept": "application/json",
            "User-Agent": "AetherForgeStudio/1.2 (cross-platform)",
            **auth,
        }
        if normalize_provider_name(self.credential.provider) == "openrouter" or provider == "openrouter":
            headers["HTTP-Referer"] = "https://aetherforge.app"
            headers["X-Title"] = "AetherForge Studio"
        return headers

    @staticmethod
    def _join(base: str, path: str) -> str:
        if path.startswith(("http://", "https://")):
            return path
        return f"{base.rstrip('/')}/{path.lstrip('/')}"

    def _format_api_error(self, exc: HttpAPIError) -> str:
        text = _short(exc, 1200) or "пустой ответ сервера"
        return f"HTTP {exc.status_code}: {text}{_error_hint(exc.status_code)}"

    def _best_error(self, errors: list[BaseException], fallback: str) -> BaseException:
        api_errors = [item for item in errors if isinstance(item, HttpAPIError)]
        meaningful = [
            item
            for item in errors
            if isinstance(item, GenerationError) and not isinstance(item, HttpAPIError)
        ]
        if meaningful and (
            not api_errors
            or all(item.status_code in {404, 405} for item in api_errors)
        ):
            return meaningful[-1]
        if api_errors:
            return min(api_errors, key=_error_priority)
        for item in reversed(errors):
            if isinstance(item, GenerationError):
                return item
            if isinstance(item, (TimeoutError, asyncio.TimeoutError)):
                return GenerationError("Истекло время ожидания ответа провайдера.")
        return GenerationError(fallback)

    async def _request_json(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        json_body: Any = None,
        data: Any = None,
        files: Any = None,
        headers_extra: dict[str, str] | None = None,
    ) -> Any:
        self._check_cancel()
        headers = self._headers()
        if files is not None:
            headers.pop("Content-Type", None)
        if headers_extra:
            headers.update(headers_extra)
        LOGGER.debug("%s %s", method, url)
        try:
            response = await client.request(
                method,
                url,
                json=json_body,
                data=data,
                files=files,
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise GenerationError(f"Сетевая ошибка: {type(exc).__name__}: {exc}") from exc

        if response.status_code >= 400:
            message = _extract_error_message(response)
            LOGGER.warning(
                "HTTP %s %s %s · %s · body=%s",
                response.status_code,
                method,
                url,
                message,
                _short(response.text, 2500),
            )
            raise HttpAPIError(response.status_code, message, str(response.url))

        if not response.content:
            return {}
        content_type = response.headers.get("content-type", "").lower()
        if "json" in content_type or response.content.lstrip().startswith((b"{", b"[")):
            try:
                return response.json()
            except (json.JSONDecodeError, ValueError):
                pass
        elif "text/plain" in content_type:
            text = response.text.strip()
            if text.startswith(("http://", "https://", "data:")):
                return text
        return {
            "_binary_content": response.content,
            "_content_type": content_type,
            "_url": str(response.url),
        }

    async def _post_json_with_param_fallback(
        self,
        client: httpx.AsyncClient,
        url: str,
        body: dict[str, Any],
        *,
        minimal: dict[str, Any] | None = None,
    ) -> Any:
        fallback = minimal if minimal is not None else _minimal_body(body)
        sequence: list[dict[str, Any]] = [body, fallback]
        if "size" in body and "aspect_ratio" in body:
            swapped = dict(fallback)
            swapped.pop("size", None)
            swapped["aspect_ratio"] = body["aspect_ratio"]
            sequence.append(swapped)
        if "model" in fallback:
            lean = {key: value for key, value in fallback.items() if key != "model"}
            if lean:
                sequence.append(lean)
        seen: list[dict[str, Any]] = []
        last_error: HttpAPIError | None = None
        for candidate in sequence:
            if candidate in seen:
                continue
            seen.append(candidate)
            try:
                return await self._request_json(client, "POST", url, json_body=candidate)
            except HttpAPIError as exc:
                last_error = exc
                if exc.status_code not in {400, 422}:
                    raise
                if not _mentions_extra_param(str(exc), candidate):
                    raise
                LOGGER.info(
                    "Повтор %s с упрощённым набором параметров (%s) после: %s",
                    url,
                    ", ".join(candidate.keys()),
                    _short(exc, 300),
                )
        if last_error is not None:
            raise last_error
        raise GenerationError(f"Не удалось отправить запрос на {url}.")

    def _auth_for_url(self, url: str) -> dict[str, str]:
        try:
            target_host = (urlparse_host(url) or "").lower()
            base_host = (urlparse_host(self.credential.base_url) or "").lower()
        except Exception:
            return {}
        if not target_host:
            return {}
        if target_host == base_host:
            return self._headers()
        if self.provider == "google" and target_host.endswith("googleapis.com"):
            return self._headers()
        return {"User-Agent": "AetherForgeStudio/1.2 (cross-platform)"}

    async def _download_url(
        self,
        client: httpx.AsyncClient,
        url: str,
        expected_kind: str,
        progress_base: int,
        progress_span: int,
    ) -> tuple[Path, str, str]:
        """Stream a URL to a temporary file and return (temp_path, mime, ext)."""

        self._check_cancel()
        headers = self._auth_for_url(url)
        attempts = [headers]
        if any(key in headers for key in ("Authorization", "x-key", "x-goog-api-key")):
            attempts.append({"User-Agent": headers.get("User-Agent", "AetherForgeStudio/1.2")})
        last_error = ""
        for attempt_index, attempt_headers in enumerate(attempts):
            temp_path = self.output_dir / f".download_{secrets.token_hex(8)}.part"
            retry_without_auth = False
            try:
                async with client.stream("GET", url, headers=attempt_headers) as response:
                    if response.status_code in {401, 403} and attempt_index == 0 and len(attempts) > 1:
                        last_error = f"HTTP {response.status_code}"
                        retry_without_auth = True
                    else:
                        if response.status_code >= 400:
                            body = b""
                            try:
                                body = await response.aread()
                            except Exception:
                                pass
                            detail = _error_text_from_bytes(body)
                            suffix = f": {detail}" if detail else ""
                            raise GenerationError(
                                f"Не удалось скачать результат: HTTP {response.status_code}{suffix}"
                            )
                        content_type = (
                            response.headers.get("content-type", "").lower().split(";")[0].strip()
                        )
                        total = int(response.headers.get("content-length", "0") or 0)
                        received = 0
                        with temp_path.open("wb") as file:
                            async for chunk in response.aiter_bytes(65536):
                                self._check_cancel()
                                if not chunk:
                                    continue
                                file.write(chunk)
                                received += len(chunk)
                                if total > 0:
                                    fraction = min(1.0, received / total)
                                    self._emit(
                                        tr("Скачивание результата · {} {}").format(
                                            f"{received / (1024 * 1024):.1f}",
                                            tr("МБ"),
                                        ),
                                        progress_base + int(progress_span * fraction),
                                    )
                        if received < 64:
                            raise GenerationError("Сервер вернул пустой медиафайл.")
                        if "application/json" in content_type or "text/html" in content_type:
                            body = b""
                            try:
                                body = temp_path.read_bytes()[:4000]
                            except OSError:
                                pass
                            detail = _error_text_from_bytes(body)
                            suffix = f": {detail}" if detail else ""
                            raise GenerationError(
                                f"Вместо медиафайла сервер вернул {content_type or 'текст'}{suffix}"
                            )
                        extension = (
                            MIME_EXTENSIONS.get(content_type, "")
                            or _suffix_from_url(url)
                            or (".mp4" if expected_kind == "video" else ".png")
                        )
                        if extension in {"", ".bin", ".part"}:
                            extension = ".mp4" if expected_kind == "video" else ".png"
                        return temp_path, content_type, extension
                if retry_without_auth:
                    try:
                        temp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    continue
            except (httpx.HTTPError, OSError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
                continue
        raise GenerationError(f"Не удалось скачать медиафайл. {last_error}".strip())

    async def _materialize(
        self,
        client: httpx.AsyncClient,
        candidates: list[MediaCandidate],
        expected_kind: str,
        expected_count: int,
        seed: int | None,
        extra_meta: dict[str, Any] | None = None,
    ) -> list[GenerationOutput]:
        if not candidates:
            raise GenerationError("Провайдер не вернул ни одного медиафайла.")
        filtered = self._filter_candidates(candidates, expected_kind)
        if not filtered:
            raise GenerationError(
                "Провайдер вернул данные, но среди них нет готового "
                f"{'видео' if expected_kind == 'video' else 'изображения'}."
            )
        if expected_kind == "image":
            filtered = filtered[: max(1, min(4, expected_count))]
        else:
            filtered = filtered[:1]

        outputs: list[GenerationOutput] = []
        failures: list[str] = []
        total = len(filtered)
        base_name = datetime.now().strftime("%Y%m%d_%H%M%S")
        for index, candidate in enumerate(filtered):
            self._check_cancel()
            span = max(1, 80 // total)
            progress_base = 18 + index * span
            try:
                output = await self._materialize_one(
                    client,
                    candidate,
                    expected_kind,
                    index,
                    total,
                    progress_base,
                    span,
                    seed,
                    extra_meta,
                    base_name,
                )
            except GenerationCancelled:
                raise
            except (GenerationError, OSError) as exc:
                failures.append(str(exc))
                LOGGER.warning("Кандидат %s/%s не сохранён: %s", index + 1, total, exc)
                continue
            outputs.append(output)
            self._emit(
                tr("Сохранено {}/{}").format(index + 1, total), progress_base + span
            )

        if not outputs:
            detail = failures[0] if failures else "неизвестная ошибка"
            raise GenerationError(f"Не удалось сохранить ни один результат. {detail}")
        return outputs

    async def _materialize_one(
        self,
        client: httpx.AsyncClient,
        candidate: MediaCandidate,
        expected_kind: str,
        index: int,
        total: int,
        progress_base: int,
        progress_span: int,
        seed: int | None,
        extra_meta: dict[str, Any] | None,
        base_name: str,
    ) -> GenerationOutput:
        mime = (candidate.mime or "").split(";")[0].strip().lower()
        extension = ""
        raw: bytes | None = None
        temp_download: Path | None = None
        value = candidate.value

        if isinstance(value, bytes):
            raw = value
            extension = MIME_EXTENSIONS.get(mime, "")
        elif value.startswith("data:"):
            mime = mime or _mime_from_data_uri(value)
            raw = _decode_base64(value)
            extension = MIME_EXTENSIONS.get(mime, "")
        elif value.startswith(("http://", "https://")):
            self._emit(
                tr("Скачивание {} {}/{}").format(
                    tr("видео") if expected_kind == "video" else tr("изображения"),
                    index + 1,
                    total,
                ),
                progress_base,
            )
            temp_download, mime, extension = await self._download_url(
                client, value, expected_kind, progress_base, progress_span
            )
        else:
            raw = _decode_base64(value)
            extension = MIME_EXTENSIONS.get(mime, "")

        if raw is None and temp_download is None:
            raise GenerationError("Кандидат не содержит ни URL, ни бинарных данных.")
        if raw is not None and not raw:
            raise GenerationError("Сервер вернул пустой бинарный ответ.")

        head = b""
        try:
            if raw is not None:
                head = raw[:64]
            elif temp_download is not None:
                with temp_download.open("rb") as handle:
                    head = handle.read(64)
        except OSError:
            head = b""
        mime = mime or ""
        extension = extension or ""
        magic = _magic_kind(head)
        if magic:
            magic_kind, magic_mime, magic_ext = magic
            if magic_kind != expected_kind:
                if temp_download is not None:
                    temp_download.unlink(missing_ok=True)
                raise GenerationError(
                    f"Вместо {expected_kind} сервер вернул {magic_kind} ({magic_mime})."
                )
            if not mime or mime in {"application/octet-stream", "binary/octet-stream"}:
                mime = magic_mime
            if extension in {"", ".bin", ".part"}:
                extension = magic_ext
            elif expected_kind == "video" and extension in {".png", ".jpg", ".webp", ".gif"}:
                extension = magic_ext
        if not extension:
            extension = ".mp4" if expected_kind == "video" else ".png"
        if expected_kind == "image" and extension in {".mp4", ".webm", ".mov", ".mkv", ".avi", ".ogv"}:
            if temp_download is not None:
                temp_download.unlink(missing_ok=True)
            raise GenerationError("Ожидалось изображение, но получен видеофайл.")
        if expected_kind == "video" and extension in {".png", ".jpg", ".webp", ".gif", ".bmp"}:
            if temp_download is not None:
                temp_download.unlink(missing_ok=True)
            raise GenerationError("Ожидалось видео, но получено изображение.")

        file_path = self.output_dir / (
            f"aetherforge_{base_name}_{secrets.token_hex(3)}_{index + 1}{extension}"
        )
        try:
            if temp_download is not None:
                os.replace(temp_download, file_path)
            else:
                file_path.write_bytes(raw or b"")
        except OSError as exc:
            if temp_download is not None:
                temp_download.unlink(missing_ok=True)
            raise GenerationError(f"Не удалось сохранить файл: {exc}") from exc

        width = 0
        height = 0
        duration = _safe_number(candidate.meta.get("duration"), 0.0)
        detected_mime = mime or mimetypes.guess_type(str(file_path))[0] or ""
        if expected_kind == "image":
            try:
                with Image.open(file_path) as image:
                    width, height = image.size
                    detected_mime = Image.MIME.get(image.format, detected_mime)
            except Exception:
                pass
        else:
            if not detected_mime:
                detected_mime = mimetypes.guess_type(str(file_path))[0] or "video/mp4"
            size_meta = candidate.meta.get("size") if isinstance(candidate.meta, dict) else None
            if not duration and isinstance(size_meta, (list, tuple)) and len(size_meta) == 2:
                width, height = int(size_meta[0]), int(size_meta[1])

        meta = dict(extra_meta or {})
        meta.update(candidate.meta or {})
        if seed is not None:
            meta["seed"] = seed
        meta["source"] = candidate.source
        return GenerationOutput(
            path=str(file_path),
            kind=expected_kind,
            mime=detected_mime,
            width=width,
            height=height,
            duration=duration,
            meta=meta,
        )

    @staticmethod
    def _candidate_kind(candidate: MediaCandidate) -> str:
        value = candidate.value
        if isinstance(value, str) and value.startswith(("http://", "https://")):
            if _is_video_url(value):
                return "video"
            if _is_image_url(value):
                return "image"
        mime = (candidate.mime or "").lower()
        if mime.startswith("video/"):
            return "video"
        if mime.startswith("image/"):
            return "image"
        return candidate.kind if candidate.kind in {"image", "video"} else ""

    @classmethod
    def _filter_candidates(
        cls, candidates: list[MediaCandidate], expected_kind: str
    ) -> list[MediaCandidate]:
        if expected_kind == "video":
            videos = [item for item in candidates if cls._candidate_kind(item) == "video"]
            unknown = [item for item in candidates if cls._candidate_kind(item) == ""]
            return videos or unknown
        images = [item for item in candidates if cls._candidate_kind(item) == "image"]
        unknown = [item for item in candidates if cls._candidate_kind(item) == ""]
        return images or unknown

    # ------------------------------------------------------------------
    # Public generation API
    # ------------------------------------------------------------------
    async def generate_image(
        self,
        model: ModelInfo,
        prompt: str,
        negative_prompt: str = "",
        params: dict[str, Any] | None = None,
        reference_path: str | Path | None = None,
        count: int = 1,
    ) -> GenerationResult:
        return await self.generate(
            model=model,
            prompt=prompt,
            negative_prompt=negative_prompt,
            params=params,
            reference_path=reference_path,
            last_frame_path=None,
            count=count,
        )

    async def generate_video(
        self,
        model: ModelInfo,
        prompt: str,
        negative_prompt: str = "",
        params: dict[str, Any] | None = None,
        first_frame: str | Path | None = None,
        last_frame: str | Path | None = None,
    ) -> GenerationResult:
        return await self.generate(
            model=model,
            prompt=prompt,
            negative_prompt=negative_prompt,
            params=params,
            reference_path=first_frame,
            last_frame_path=last_frame,
            count=1,
        )

    async def generate(
        self,
        model: ModelInfo,
        prompt: str,
        negative_prompt: str = "",
        params: dict[str, Any] | None = None,
        reference_path: str | Path | None = None,
        last_frame_path: str | Path | None = None,
        count: int = 1,
    ) -> GenerationResult:
        if not (prompt or "").strip():
            raise GenerationError("Промпт не может быть пустым.")
        if not self.credential.has_endpoint:
            raise GenerationError("У активного ключа нет Base URL. Укажите шлюз вручную.")
        if not model.id:
            raise GenerationError("Модель не выбрана.")

        params = dict(params or {})
        count = max(1, min(4, int(count))) if model.category == "image" else 1
        reference = Path(reference_path) if reference_path else None
        last_frame = Path(last_frame_path) if last_frame_path else None
        if reference and not reference.exists():
            raise GenerationError(f"Референсный кадр не найден: {reference}")
        if last_frame and not last_frame.exists():
            raise GenerationError(f"Конечный кадр не найден: {last_frame}")
        if reference and not model.supports_reference:
            raise GenerationError(
                f"Модель {model.name} не заявляет поддержку входного изображения. "
                "Выберите edit/image-to-video модель или уберите референс."
            )
        if last_frame and not model.supports_last_frame:
            raise GenerationError(
                f"Модель {model.name} не заявляет поддержку конечного кадра. "
                "Очистите слот Last Frame."
            )

        seed_value: int | None = None
        if "seed" in params:
            try:
                seed_value = int(params.get("seed") or 0)
            except (TypeError, ValueError):
                seed_value = 0
            if seed_value <= 0:
                seed_value = secrets.randbelow(2_147_483_646) + 1
                params["seed"] = seed_value

        engine = self._effective_engine(model)
        started = time.perf_counter()
        self._emit(tr("Подготовка запроса…"), 3)
        LOGGER.info(
            "Генерация: provider=%s engine=%s model=%s category=%s",
            self.provider or self.credential.provider,
            engine,
            model.id,
            model.category,
        )
        timeout = httpx.Timeout(
            REQUEST_TIMEOUT, connect=25.0, read=REQUEST_TIMEOUT, write=120.0
        )
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=True,
                headers={"User-Agent": "AetherForgeStudio/1.2 (cross-platform)"},
            ) as client:
                if model.category == "video":
                    provider_result = await self._dispatch_video(
                        client, model, prompt, negative_prompt, params, reference, last_frame
                    )
                    expected_kind = "video"
                else:
                    provider_result = await self._dispatch_image(
                        client, model, prompt, negative_prompt, params, reference, count
                    )
                    expected_kind = "image"
                self._emit(tr("Загрузка результата…"), 16)
                outputs = await self._materialize(
                    client,
                    provider_result.candidates,
                    expected_kind,
                    count,
                    seed_value,
                    {
                        "provider": self.credential.provider,
                        "engine": engine,
                        "model": model.id,
                        "endpoint": provider_result.endpoint,
                        **(provider_result.meta or {}),
                    },
                )
        except GenerationCancelled:
            raise
        except HttpAPIError as exc:
            LOGGER.error(
                "Генерация отклонена: HTTP %s · %s · %s",
                exc.status_code,
                exc.url,
                _short(exc, 2000),
            )
            raise GenerationError(self._format_api_error(exc)) from exc
        except GenerationError:
            raise
        except Exception as exc:  # defensive: never leak a traceback to the UI
            LOGGER.exception("Непредвиденная ошибка генерации")
            raise GenerationError(f"{type(exc).__name__}: {exc}") from exc

        self._emit(tr("Готово"), 100)
        LOGGER.info(
            "Готово: %s файл(ов), %.1f с, endpoint=%s",
            len(outputs),
            time.perf_counter() - started,
            provider_result.endpoint,
        )
        return GenerationResult(
            outputs=outputs,
            model_id=model.id,
            model_name=model.name,
            provider=self.credential.provider,
            prompt=prompt,
            negative_prompt=negative_prompt,
            params=params,
            seed=seed_value,
            elapsed=time.perf_counter() - started,
            raw=_sanitize_raw(provider_result.raw),
            endpoint=provider_result.endpoint,
            category=model.category,
        )

    # ------------------------------------------------------------------
    # Image dispatch
    # ------------------------------------------------------------------
    async def _dispatch_image(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        reference: Path | None,
        count: int,
    ) -> ProviderResult:
        engine = self._effective_engine(model)
        if engine == "polza_media":
            return await self._polza_media(
                client, model, prompt, negative, params, reference, None, count, "image"
            )
        if engine == "openrouter":
            return await self._image_openrouter(
                client, model, prompt, negative, params, reference, count
            )
        if engine == "fal":
            return await self._image_fal(
                client, model, prompt, negative, params, reference, count
            )
        if engine == "replicate":
            return await self._image_replicate(
                client, model, prompt, negative, params, reference, count
            )
        if engine == "bfl":
            return await self._image_bfl(
                client, model, prompt, negative, params, reference, count
            )
        if engine == "google":
            return await self._image_google(
                client, model, prompt, negative, params, reference, count
            )
        if engine == "openai":
            return await self._image_openai(
                client, model, prompt, negative, params, reference, count
            )
        return await self._image_compatible(
            client, model, prompt, negative, params, reference, count
        )

    @staticmethod
    def _merge_results(results: list[ProviderResult]) -> ProviderResult:
        candidates: list[MediaCandidate] = []
        raws: list[Any] = []
        meta: dict[str, Any] = {}
        endpoint = ""
        for result in results:
            candidates.extend(result.candidates)
            raws.append(result.raw)
            endpoint = result.endpoint or endpoint
            meta.update(result.meta or {})
        raw: Any = raws[0] if len(raws) == 1 else raws
        return ProviderResult(candidates, raw, endpoint, meta)

    async def _image_openai(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        reference: Path | None,
        count: int,
    ) -> ProviderResult:
        if "dall-e-3" in model.id.lower() and count > 1:
            results = []
            for _ in range(count):
                results.append(
                    await self._image_gateway(
                        client,
                        model,
                        prompt,
                        negative,
                        params,
                        reference,
                        count=1,
                        openai_style=True,
                    )
                )
            return self._merge_results(results)
        return await self._image_gateway(
            client,
            model,
            prompt,
            negative,
            params,
            reference,
            count=count,
            openai_style=True,
        )

    async def _image_compatible(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        reference: Path | None,
        count: int,
    ) -> ProviderResult:
        return await self._image_gateway(
            client,
            model,
            prompt,
            negative,
            params,
            reference,
            count=count,
            openai_style=False,
        )

    async def _image_gateway(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        reference: Path | None,
        count: int,
        *,
        openai_style: bool,
    ) -> ProviderResult:
        base = self.credential.base_url.rstrip("/")
        aspect = str(params.get("aspect_ratio") or "1:1")
        is_gpt_image = "gpt-image" in model.id.lower()
        if openai_style:
            size = self._openai_image_size(aspect, is_gpt_image)
        else:
            width, height = ASPECT_DIMENSIONS.get(aspect, (1024, 1024))
            size = f"{width}x{height}"
        full_prompt = _clean_prompt(prompt, negative, model.supports_negative)
        errors: list[BaseException] = []
        candidates: list[MediaCandidate] = []
        raws: list[Any] = []
        endpoint_used = ""
        quantity = max(1, count)

        def collect(payload: Any, endpoint: str) -> list[MediaCandidate]:
            nonlocal endpoint_used
            found = self._media_candidates(payload, "image")
            if found:
                candidates.extend(found)
                raws.append(payload)
                endpoint_used = endpoint
            return found

        def finish() -> ProviderResult:
            return ProviderResult(
                candidates=candidates,
                raw=raws[0] if len(raws) == 1 else list(raws),
                endpoint=endpoint_used,
                meta={"size": size, "aspect_ratio": aspect},
            )

        if reference:
            mime = mimetypes.guess_type(reference.name)[0] or "image/png"
            try:
                image_bytes = reference.read_bytes()
            except OSError as exc:
                raise GenerationError(f"Не удалось прочитать входное изображение: {exc}") from exc
            data_url = f"data:{mime};base64,{base64.b64encode(image_bytes).decode('ascii')}"
            edit_endpoint = f"{base}/images/edits"
            form: dict[str, Any] = {
                "model": model.id,
                "prompt": full_prompt,
                "n": str(quantity),
                "size": size,
            }
            quality = str(params.get("quality") or "").strip()
            if quality:
                form["quality"] = quality
            if model.supports_negative and negative:
                form["negative_prompt"] = negative
            if not is_gpt_image and not openai_style:
                form["response_format"] = "b64_json"
            self._emit(tr("Передача входного изображения · multipart…"), 8)
            try:
                payload = await self._request_json(
                    client,
                    "POST",
                    edit_endpoint,
                    data=form,
                    files={"image": (reference.name, image_bytes, mime)},
                )
                collect(payload, edit_endpoint)
            except HttpAPIError as exc:
                errors.append(exc)
                LOGGER.info("Image edit multipart отклонён: HTTP %s %s", exc.status_code, _short(exc, 300))
            if candidates:
                return finish()

            json_edit: dict[str, Any] = {
                "model": model.id,
                "prompt": full_prompt,
                "n": quantity,
                "size": size,
                "image": data_url,
            }
            if model.supports_negative and negative:
                json_edit["negative_prompt"] = negative
            self._emit(tr("Повтор image-to-image с data-URL…"), 10)
            try:
                payload = await self._post_json_with_param_fallback(
                    client,
                    edit_endpoint,
                    json_edit,
                    minimal={"model": model.id, "prompt": full_prompt, "image": data_url},
                )
                collect(payload, edit_endpoint)
            except HttpAPIError as exc:
                errors.append(exc)
                LOGGER.info("Image edit JSON отклонён: HTTP %s %s", exc.status_code, _short(exc, 300))
            if candidates:
                return finish()

            if not openai_style:
                ref_generation: dict[str, Any] = {
                    "model": model.id,
                    "prompt": full_prompt,
                    "n": quantity,
                    "size": size,
                    "aspect_ratio": aspect,
                    "image": data_url,
                }
                if model.supports_negative and negative:
                    ref_generation["negative_prompt"] = negative
                self._emit(tr("Повтор image-to-image через /images/generations…"), 11)
                try:
                    payload = await self._post_json_with_param_fallback(
                        client,
                        f"{base}/images/generations",
                        ref_generation,
                        minimal={
                            "model": model.id,
                            "prompt": full_prompt,
                            "image": data_url,
                        },
                    )
                    collect(payload, f"{base}/images/generations")
                except HttpAPIError as exc:
                    errors.append(exc)
                    LOGGER.info(
                        "Images generations с референсом отклонён: HTTP %s %s",
                        exc.status_code,
                        _short(exc, 300),
                    )
                if candidates:
                    return finish()

            for _ in range(quantity):
                payload = await self._image_chat(
                    client,
                    model,
                    full_prompt,
                    aspect,
                    reference,
                    errors,
                    image_config=not openai_style,
                )
                if payload is None:
                    break
                collect(payload, f"{base}/chat/completions")
            if candidates:
                return finish()
            raise self._best_error(errors, "Не удалось выполнить image-to-image.")

        body: dict[str, Any] = {
            "model": model.id,
            "prompt": full_prompt,
            "n": quantity,
            "size": size,
        }
        if openai_style:
            if not is_gpt_image:
                body["response_format"] = "b64_json"
            quality = str(params.get("quality") or "").strip()
            if quality:
                body["quality"] = quality
        else:
            body["aspect_ratio"] = aspect
            if model.supports_negative and negative:
                body["negative_prompt"] = negative
            for source_key, target_key in (
                ("steps", "num_inference_steps"),
                ("guidance", "guidance_scale"),
                ("seed", "seed"),
            ):
                if source_key in params:
                    body[target_key] = params[source_key]
            quality = str(params.get("quality") or "").strip()
            if quality:
                body["quality"] = quality

        endpoint = f"{base}/images/generations"
        self._emit(tr("Отправка запроса к OpenAI-совместимому image API…"), 9)
        try:
            payload = await self._post_json_with_param_fallback(
                client, endpoint, body, minimal=_minimal_body(body)
            )
            collect(payload, endpoint)
        except HttpAPIError as exc:
            errors.append(exc)
            LOGGER.info("Images generations отклонён: HTTP %s %s", exc.status_code, _short(exc, 300))
        if candidates:
            if len(candidates) < quantity:
                for index in range(quantity - len(candidates)):
                    self._emit(
                        tr("Догенерация изображения {}/{}…").format(
                            len(candidates) + 1, quantity
                        ),
                        12 + index * 6,
                    )
                    single_body = dict(body)
                    single_body["n"] = 1
                    try:
                        payload = await self._post_json_with_param_fallback(
                            client,
                            endpoint,
                            single_body,
                            minimal=_minimal_body(single_body),
                        )
                    except HttpAPIError as exc:
                        errors.append(exc)
                        LOGGER.info(
                            "Догенерация остановлена: HTTP %s %s",
                            exc.status_code,
                            _short(exc, 300),
                        )
                        break
                    found = collect(payload, endpoint)
                    if not found:
                        break
            return finish()

        fatal = any(
            isinstance(item, HttpAPIError) and item.status_code in {401, 402, 403, 429}
            for item in errors
        )
        if not fatal:
            for index in range(quantity):
                self._emit(
                    tr("Chat-completions с модальностью image · {}/{}…").format(
                        index + 1, quantity
                    ),
                    12,
                )
                payload = await self._image_chat(
                    client,
                    model,
                    full_prompt,
                    aspect,
                    None,
                    errors,
                    image_config=not openai_style,
                )
                if payload is None:
                    break
                collect(payload, f"{base}/chat/completions")
        if candidates:
            return finish()
        raise self._best_error(errors, f"Шлюз {base} не вернул изображение.")

    async def _image_chat(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        aspect: str,
        reference: Path | None,
        errors: list[BaseException],
        *,
        image_config: bool = True,
    ) -> Any | None:
        base = self.credential.base_url.rstrip("/")
        text_prompt = _augment_aspect_prompt(prompt, aspect)
        content: Any = text_prompt
        if reference:
            mime = mimetypes.guess_type(reference.name)[0] or "image/png"
            encoded = base64.b64encode(reference.read_bytes()).decode("ascii")
            content = [
                {"type": "text", "text": text_prompt},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{mime};base64,{encoded}"},
                },
            ]
        base_body: dict[str, Any] = {
            "model": model.id,
            "messages": [{"role": "user", "content": content}],
        }
        variants: list[dict[str, Any]] = []
        if image_config:
            variants.append(
                {
                    **base_body,
                    "modalities": ["image", "text"],
                    "image_config": {"aspect_ratio": aspect},
                }
            )
        variants.append({**base_body, "modalities": ["image", "text"]})
        variants.append(dict(base_body))

        for body in variants:
            try:
                payload = await self._request_json(
                    client, "POST", f"{base}/chat/completions", json_body=body
                )
            except HttpAPIError as exc:
                errors.append(exc)
                if exc.status_code in {400, 404, 405, 415, 422}:
                    continue
                raise
            if self._media_candidates(payload, "image"):
                return payload
            text = self._assistant_text(payload)
            if text:
                errors.append(
                    GenerationError(
                        f"Модель ответила текстом вместо изображения: {_short(text, 500)}"
                    )
                )
        return None

    async def _image_openrouter(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        reference: Path | None,
        count: int,
    ) -> ProviderResult:
        aspect = str(params.get("aspect_ratio") or "1:1")
        full_prompt = _clean_prompt(prompt, negative, False)
        supports_image_config = bool(
            re.search(r"(?i)(gemini|nano.?banana|image)", model.id + " " + model.name)
        )
        errors: list[BaseException] = []
        candidates: list[MediaCandidate] = []
        raws: list[Any] = []
        for index in range(max(1, count)):
            self._emit(
                tr("OpenRouter · изображение {}/{}…").format(index + 1, count),
                10 + index * 8,
            )
            payload = await self._image_chat(
                client,
                model,
                full_prompt,
                aspect,
                reference,
                errors,
                image_config=supports_image_config,
            )
            if payload is None:
                break
            found = self._media_candidates(payload, "image")
            candidates.extend(found)
            raws.append(payload)
        if candidates:
            return ProviderResult(
                candidates=candidates,
                raw=raws[0] if len(raws) == 1 else raws,
                endpoint=f"{self.credential.base_url.rstrip('/')}/chat/completions",
                meta={"aspect_ratio": aspect},
            )
        raise self._best_error(errors, "OpenRouter не вернул изображение.")

    # ------------------------------------------------------------------
    # Polza unified Media API
    # ------------------------------------------------------------------
    async def _polza_media(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        first_frame: Path | None,
        last_frame: Path | None,
        count: int,
        category: str,
    ) -> ProviderResult:
        """Polza ``POST /v1/media`` + ``GET /v1/media/{id}`` transport.

        Polza rejects media models on ``/images/generations`` and asks for the
        unified Media API, whose body is ``{"model": ..., "input": {...}}``.
        """

        base = self.credential.base_url.rstrip("/")
        aspect = str(
            params.get("aspect_ratio") or ("16:9" if category == "video" else "1:1")
        )
        duration = _int_param(params, "duration", 5)
        resolution = str(params.get("resolution") or "720p")
        fps = _int_param(params, "fps", 24)
        full_prompt = _clean_prompt(prompt, negative, False)

        def media_file(path: Path | None) -> list[dict[str, Any]]:
            if path is None:
                return []
            mime = mimetypes.guess_type(path.name)[0] or "image/png"
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            return [{"type": "base64", "data": f"data:{mime};base64,{encoded}"}]

        images = media_file(first_frame) + media_file(last_frame)

        def build_input(extra: bool = True) -> dict[str, Any]:
            payload: dict[str, Any] = {
                "prompt": full_prompt,
                "aspect_ratio": aspect,
            }
            if images:
                payload["images"] = images
            if category == "video":
                payload["duration"] = str(max(1, duration))
                payload["resolution"] = resolution
            if extra:
                if "seed" in params:
                    payload["seed"] = _int_param(params, "seed")
                if "steps" in params:
                    payload["num_inference_steps"] = _int_param(params, "steps", 28)
                if "guidance" in params:
                    payload["guidance_scale"] = _float_param(params, "guidance", 3.5)
                if "quality" in params:
                    quality = str(params.get("quality") or "").strip()
                    if quality:
                        payload["quality"] = quality
                if category == "image" and count > 1:
                    payload["max_images"] = max(1, min(4, count))
                if category == "image" and "resolution" in params:
                    image_resolution = str(params.get("resolution") or "").strip()
                    if image_resolution:
                        payload["image_resolution"] = image_resolution
            return payload

        def input_variants() -> list[dict[str, Any]]:
            variants: list[dict[str, Any]] = [build_input(True), build_input(False)]
            lean = {key: value for key, value in build_input(False).items() if key != "aspect_ratio"}
            if lean:
                variants.append(lean)
            auto = build_input(False)
            auto["aspect_ratio"] = "auto"
            variants.append(auto)
            minimal = {"prompt": full_prompt}
            if images:
                minimal["images"] = images
            variants.append(minimal)
            unique: list[dict[str, Any]] = []
            for item in variants:
                if item not in unique:
                    unique.append(item)
            return unique

        endpoint = f"{base}/media"
        errors: list[BaseException] = []
        response: Any = None
        variant_used: dict[str, Any] = {}
        for payload_input in input_variants():
            self._check_cancel()
            self._emit(tr("Polza Media · постановка задачи…"), 9)
            try:
                response = await self._request_json(
                    client,
                    "POST",
                    endpoint,
                    json_body={"model": model.id, "input": payload_input, "async": True},
                )
                variant_used = payload_input
                break
            except HttpAPIError as exc:
                errors.append(exc)
                if exc.status_code in {400, 404, 405, 422}:
                    LOGGER.info(
                        "Polza Media отклонил вариант (%s): HTTP %s %s",
                        ", ".join(payload_input.keys()),
                        exc.status_code,
                        _short(exc, 300),
                    )
                    continue
                raise
        if response is None:
            # Legacy fallback: some gateways expose only OpenAI image endpoints.
            try:
                return await self._image_gateway(
                    client,
                    model,
                    prompt,
                    negative,
                    params,
                    first_frame,
                    count=count,
                    openai_style=False,
                )
            except Exception as legacy_error:
                errors.append(legacy_error)
            raise self._best_error(errors, "Polza Media не принял запрос.")

        def finish(payload: Any, endpoint_used: str) -> ProviderResult:
            candidates = self._filter_candidates(
                self._media_candidates(payload, category), category
            )
            meta: dict[str, Any] = {
                "aspect_ratio": aspect,
                "polza_input": variant_used,
            }
            if category == "video":
                meta.update({"duration": duration, "resolution": resolution})
            usage = payload.get("usage") if isinstance(payload, dict) else None
            if isinstance(usage, dict):
                meta["usage"] = usage
            warnings = payload.get("warnings") if isinstance(payload, dict) else None
            if warnings:
                meta["warnings"] = warnings
            return ProviderResult(candidates, payload, endpoint_used, meta)

        status = _status_of(response)
        if _is_failure_status(status):
            raise GenerationError(
                self._payload_error(response) or "Polza: генерация завершилась с ошибкой."
            )

        direct = self._filter_candidates(
            self._media_candidates(response, category), category
        )
        if direct and (not status or _is_success_status(status)):
            result = finish(response, endpoint)
            if category != "image" or count <= 1 or len(result.candidates) >= count:
                return result
            for index in range(count - len(result.candidates)):
                extra = await self._polza_media(
                    client, model, prompt, negative, params, first_frame, last_frame, 1, category
                )
                result.candidates.extend(extra.candidates)
            return result

        if _is_success_status(status) and not direct:
            text = self._assistant_text(response) or ""
            if isinstance(response, dict):
                raw_content = response.get("content")
                if isinstance(raw_content, str) and raw_content.strip():
                    text = raw_content.strip()
            detail = f" Сервер ответил: {_short(text, 400)}" if text else ""
            raise GenerationError(
                "Модель завершила задачу, но не вернула "
                f"{'видео' if category == 'video' else 'изображение'}." + detail
            )

        task_id = response.get("id") if isinstance(response, dict) else None
        if not task_id:
            raise GenerationError("Polza Media не вернул идентификатор генерации.")
        poll_url = f"{base}/media/{task_id}"
        stage = (
            "Polza Media · " + tr("видео")
            if category == "video"
            else "Polza Media · " + tr("изображение")
        )
        final = await self._poll_json(
            client,
            poll_url,
            category,
            stage,
            interval=3.0,
        )
        result = finish(final, poll_url)
        if category == "image" and count > 1 and len(result.candidates) < count:
            for _ in range(count - len(result.candidates)):
                extra = await self._polza_media(
                    client, model, prompt, negative, params, first_frame, last_frame, 1, category
                )
                result.candidates.extend(extra.candidates)
        return result

    async def _image_fal(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        reference: Path | None,
        count: int,
    ) -> ProviderResult:
        aspect = str(params.get("aspect_ratio") or "1:1")
        full_prompt = _clean_prompt(prompt, negative, False)
        payload: dict[str, Any] = {
            "prompt": full_prompt,
            "num_images": max(1, count),
        }
        if model.supports_negative and negative:
            payload["negative_prompt"] = negative
        if "seed" in params:
            payload["seed"] = _int_param(params, "seed")
        if "steps" in params:
            payload["num_inference_steps"] = _int_param(params, "steps", 28)
        if "guidance" in params:
            payload["guidance_scale"] = _float_param(params, "guidance", 3.5)
        if model.family.upper() == "FLUX":
            payload["image_size"] = FAL_IMAGE_SIZE.get(aspect, "square_hd")
        else:
            payload["aspect_ratio"] = aspect
        if reference:
            mime = mimetypes.guess_type(reference.name)[0] or "image/png"
            encoded = base64.b64encode(reference.read_bytes()).decode("ascii")
            payload["image_url"] = f"data:{mime};base64,{encoded}"
        return await self._fal_queue(client, model.id, payload, "image")

    async def _image_replicate(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        reference: Path | None,
        count: int,
    ) -> ProviderResult:
        aspect = str(params.get("aspect_ratio") or "1:1")
        full_prompt = _clean_prompt(prompt, negative, False)
        payload: dict[str, Any] = {
            "prompt": full_prompt,
            "num_outputs": max(1, count),
        }
        schema = self._replicate_schema_properties(model)
        if not schema or "aspect_ratio" in schema:
            payload["aspect_ratio"] = aspect
        if model.supports_negative and negative and (not schema or "negative_prompt" in schema):
            payload["negative_prompt"] = negative
        for source_key, target_key in (
            ("seed", "seed"),
            ("steps", "num_inference_steps"),
            ("guidance", "guidance_scale"),
        ):
            if source_key in params and (not schema or target_key in schema):
                payload[target_key] = params[source_key]
        if not schema or "output_format" in schema:
            payload["output_format"] = "png"
        if reference:
            image_url = await self._replicate_upload(client, reference)
            key = self._pick_schema_key(
                schema, ["image", "input_image", "init_image", "reference_image"]
            )
            payload[key or "image"] = image_url
        return await self._replicate_run(client, model, payload, "image")

    async def _image_bfl(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        reference: Path | None,
        count: int,
    ) -> ProviderResult:
        base = self.credential.base_url.rstrip("/")
        host = urlparse_host(base)
        if host in {"bfl.ai", "www.bfl.ai"}:
            base = "https://api.bfl.ai/v1"
        elif host == "api.bfl.ai" and not base.endswith("/v1"):
            base = f"{base}/v1"
        aspect = str(params.get("aspect_ratio") or "1:1")
        width, height = ASPECT_DIMENSIONS.get(aspect, (1024, 1024))
        width = max(256, min(1920, (width // 16) * 16))
        height = max(256, min(1920, (height // 16) * 16))
        full_prompt = _clean_prompt(prompt, negative, False)
        model_id = model.id.split("/", 1)[-1] if "/" in model.id else model.id
        endpoint = f"{base}/{model_id}"
        candidates: list[MediaCandidate] = []
        raws: list[Any] = []
        for index in range(max(1, count)):
            self._check_cancel()
            payload: dict[str, Any] = {
                "prompt": full_prompt,
                "width": width,
                "height": height,
                "output_format": "png",
            }
            if "seed" in params:
                payload["seed"] = _int_param(params, "seed")
            if model.supports_negative and negative:
                payload["negative_prompt"] = negative
            if reference:
                mime = mimetypes.guess_type(reference.name)[0] or "image/png"
                payload["input_image"] = base64.b64encode(reference.read_bytes()).decode("ascii")
                payload["input_image_mime"] = mime
            self._emit(
                tr("Black Forest Labs · изображение {}/{}…").format(index + 1, count),
                10 + index * 8,
            )
            response = await self._post_json_with_param_fallback(
                client,
                endpoint,
                payload,
                minimal={"prompt": full_prompt, "width": width, "height": height},
            )
            polling_url = (
                response.get("polling_url")
                or response.get("pollingUrl")
                or _find_nested_value(response, {"polling_url", "pollingurl"})
                if isinstance(response, dict)
                else None
            )
            if not polling_url and isinstance(response, dict):
                task_id = response.get("id") or response.get("task_id")
                if task_id:
                    polling_url = f"{base}/get_result?id={task_id}"
            if not polling_url:
                local_candidates = self._media_candidates(response, "image")
                if local_candidates:
                    candidates.extend(local_candidates)
                    raws.append(response)
                    continue
                raise GenerationError("BFL не вернул polling URL.")
            final = await self._poll_json(
                client,
                str(polling_url),
                "image",
                tr("BFL · ожидание {}/{}").format(index + 1, count),
                interval=BFL_POLL_INTERVAL,
            )
            raws.append(final)
            candidates.extend(self._media_candidates(final, "image"))
        return ProviderResult(
            candidates=candidates,
            raw=raws[0] if len(raws) == 1 else raws,
            endpoint=endpoint,
            meta={"width": width, "height": height},
        )

    async def _image_google(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        reference: Path | None,
        count: int,
    ) -> ProviderResult:
        base = self.credential.base_url.rstrip("/")
        model_id = model.id
        aspect = str(params.get("aspect_ratio") or "1:1")
        full_prompt = _clean_prompt(prompt, negative, model.supports_negative)
        methods = " ".join(
            str(item) for item in (model.raw.get("supportedGenerationMethods") or [])
        ).lower()
        is_imagen = (
            "imagen" in model_id.lower()
            or "predict" in methods
            or "predict" in str(model.raw.get("task", "")).lower()
        )
        if is_imagen:
            endpoint = f"{base}/models/{model_id}:predict"
            body: dict[str, Any] = {
                "instances": [{"prompt": full_prompt}],
                "parameters": {
                    "sampleCount": max(1, min(4, count)),
                    "aspectRatio": aspect,
                    "personGeneration": "allow_adult",
                },
            }
            if model.supports_negative and negative:
                body["parameters"]["negativePrompt"] = negative
            if "seed" in params:
                body["parameters"]["seed"] = _int_param(params, "seed")
            self._emit(tr("Google Imagen · запрос…"), 10)
            payload = await self._post_json_with_param_fallback(
                client,
                endpoint,
                body,
                minimal={
                    "instances": [{"prompt": full_prompt}],
                    "parameters": {"aspectRatio": aspect},
                },
            )
            return ProviderResult(
                candidates=self._media_candidates(payload, "image"),
                raw=payload,
                endpoint=endpoint,
                meta={"aspect_ratio": aspect},
            )

        endpoint = f"{base}/models/{model_id}:generateContent"
        parts: list[dict[str, Any]] = [
            {"text": _augment_aspect_prompt(full_prompt, aspect)}
        ]
        if reference:
            mime = mimetypes.guess_type(reference.name)[0] or "image/png"
            parts.append(
                {
                    "inlineData": {
                        "mimeType": mime,
                        "data": base64.b64encode(reference.read_bytes()).decode("ascii"),
                    }
                }
            )
        body = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {
                "responseModalities": ["TEXT", "IMAGE"],
                "imageConfig": {"aspectRatio": aspect},
            },
        }
        self._emit(tr("Google Gemini Image · запрос…"), 10)
        try:
            payload = await self._request_json(client, "POST", endpoint, json_body=body)
        except HttpAPIError as exc:
            if exc.status_code not in {400, 422}:
                raise
            body["generationConfig"].pop("imageConfig", None)
            payload = await self._request_json(client, "POST", endpoint, json_body=body)
        return ProviderResult(
            candidates=self._media_candidates(payload, "image"),
            raw=payload,
            endpoint=endpoint,
            meta={"aspect_ratio": aspect},
        )

    # ------------------------------------------------------------------
    # Video dispatch
    # ------------------------------------------------------------------
    async def _dispatch_video(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        first_frame: Path | None,
        last_frame: Path | None,
    ) -> ProviderResult:
        engine = self._effective_engine(model)
        if engine == "polza_media":
            return await self._polza_media(
                client,
                model,
                prompt,
                negative,
                params,
                first_frame,
                last_frame,
                1,
                "video",
            )
        if engine == "fal":
            return await self._video_fal(
                client, model, prompt, negative, params, first_frame, last_frame
            )
        if engine == "replicate":
            return await self._video_replicate(
                client, model, prompt, negative, params, first_frame, last_frame
            )
        if engine == "google":
            return await self._video_google(
                client, model, prompt, negative, params, first_frame, last_frame
            )
        if engine == "openai":
            return await self._video_openai(
                client, model, prompt, negative, params, first_frame, last_frame
            )
        return await self._video_generic(
            client, model, prompt, negative, params, first_frame, last_frame
        )

    async def _video_fal(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        first_frame: Path | None,
        last_frame: Path | None,
    ) -> ProviderResult:
        aspect = str(params.get("aspect_ratio") or "16:9")
        duration = _int_param(params, "duration", 5)
        resolution = str(params.get("resolution") or "1080p")
        fps = _int_param(params, "fps", 24)
        family = (model.family or "").lower()
        full_prompt = _clean_prompt(prompt, negative, False)
        payload: dict[str, Any] = {
            "prompt": full_prompt,
            "aspect_ratio": aspect,
        }
        if "veo" in family:
            payload["duration"] = f"{duration}s"
            payload["resolution"] = resolution
        else:
            payload["duration"] = str(duration)
        if model.supports_negative and negative:
            payload["negative_prompt"] = negative
        if "seed" in params:
            payload["seed"] = _int_param(params, "seed")
        if "motion_strength" in params:
            payload["motion_strength"] = _float_param(params, "motion_strength", 0.5)
        if family in {"wan", "hailuo", "cogvideo"}:
            payload["fps"] = fps
        if first_frame:
            mime = mimetypes.guess_type(first_frame.name)[0] or "image/png"
            encoded = base64.b64encode(first_frame.read_bytes()).decode("ascii")
            payload["image_url"] = f"data:{mime};base64,{encoded}"
        if last_frame:
            mime = mimetypes.guess_type(last_frame.name)[0] or "image/png"
            encoded = base64.b64encode(last_frame.read_bytes()).decode("ascii")
            if family in {"kling", "luma"}:
                payload["tail_image_url"] = f"data:{mime};base64,{encoded}"
            else:
                payload["end_image_url"] = f"data:{mime};base64,{encoded}"
        return await self._fal_queue(client, model.id, payload, "video")

    async def _video_replicate(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        first_frame: Path | None,
        last_frame: Path | None,
    ) -> ProviderResult:
        aspect = str(params.get("aspect_ratio") or "16:9")
        duration = _int_param(params, "duration", 5)
        resolution = str(params.get("resolution") or "1080p")
        fps = _int_param(params, "fps", 24)
        full_prompt = _clean_prompt(prompt, negative, False)
        payload: dict[str, Any] = {"prompt": full_prompt, "aspect_ratio": aspect}
        schema = self._replicate_schema_properties(model)
        for source_key, target_key in (
            ("duration", "duration"),
            ("resolution", "resolution"),
            ("fps", "fps"),
            ("seed", "seed"),
        ):
            if source_key not in params and source_key != "duration":
                continue
            if source_key == "duration":
                value: Any = duration
            elif source_key == "resolution":
                value = resolution
            elif source_key == "fps":
                value = fps
            else:
                value = _int_param(params, "seed")
            if not schema or target_key in schema:
                payload[target_key] = value
        if "motion_strength" in params and (not schema or "motion_strength" in schema):
            payload["motion_strength"] = _float_param(params, "motion_strength", 0.5)
        if model.supports_negative and negative and (not schema or "negative_prompt" in schema):
            payload["negative_prompt"] = negative
        if first_frame:
            image_url = await self._replicate_upload(client, first_frame)
            key = self._pick_schema_key(
                schema, ["start_image", "image", "first_frame", "init_image", "input_image"]
            )
            payload[key or "start_image"] = image_url
        if last_frame:
            image_url = await self._replicate_upload(client, last_frame)
            key = self._pick_schema_key(
                schema, ["end_image", "last_frame", "tail_image", "end_frame"]
            )
            payload[key or "end_image"] = image_url
        return await self._replicate_run(client, model, payload, "video")

    async def _video_google(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        first_frame: Path | None,
        last_frame: Path | None,
    ) -> ProviderResult:
        base = self.credential.base_url.rstrip("/")
        endpoint = f"{base}/models/{model.id}:predictLongRunning"
        aspect = str(params.get("aspect_ratio") or "16:9")
        duration = _int_param(params, "duration", 8)
        resolution = str(params.get("resolution") or "1080p")
        full_prompt = _clean_prompt(prompt, negative, model.supports_negative)
        instance: dict[str, Any] = {"prompt": full_prompt}
        if first_frame:
            mime = mimetypes.guess_type(first_frame.name)[0] or "image/png"
            instance["image"] = {
                "bytesBase64Encoded": base64.b64encode(first_frame.read_bytes()).decode("ascii"),
                "mimeType": mime,
            }
        if last_frame:
            mime = mimetypes.guess_type(last_frame.name)[0] or "image/png"
            instance["lastFrame"] = {
                "bytesBase64Encoded": base64.b64encode(last_frame.read_bytes()).decode("ascii"),
                "mimeType": mime,
            }
        parameters: dict[str, Any] = {
            "aspectRatio": aspect,
            "durationSeconds": duration,
            "resolution": resolution,
            "personGeneration": "allow_adult",
        }
        if model.supports_negative and negative:
            parameters["negativePrompt"] = negative
        if "seed" in params:
            parameters["seed"] = _int_param(params, "seed")
        body = {"instances": [instance], "parameters": parameters}
        self._emit(tr("Google Veo · запуск рендера…"), 9)
        operation = await self._post_json_with_param_fallback(
            client,
            endpoint,
            body,
            minimal={
                "instances": [instance],
                "parameters": {"aspectRatio": aspect, "durationSeconds": duration},
            },
        )
        name = operation.get("name") if isinstance(operation, dict) else None
        if name:
            poll_url = f"{base}/{str(name).lstrip('/')}"
            final = await self._poll_json(
                client, poll_url, "video", "Google Veo · " + tr("рендер"), interval=GENERIC_POLL_INTERVAL
            )
        else:
            final = operation
        return ProviderResult(
            candidates=self._media_candidates(final, "video"),
            raw=final,
            endpoint=endpoint,
            meta={"aspect_ratio": aspect, "resolution": resolution, "duration": duration},
        )

    async def _video_openai(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        first_frame: Path | None,
        last_frame: Path | None,
    ) -> ProviderResult:
        base = self.credential.base_url.rstrip("/")
        aspect = str(params.get("aspect_ratio") or "16:9")
        duration = _int_param(params, "duration", 5)
        size = VIDEO_SIZE_MAP.get(aspect, "1280x720")
        full_prompt = _clean_prompt(prompt, negative, False)
        if last_frame and not first_frame:
            first_frame = last_frame
            last_frame = None
        endpoints = [
            f"{base}/videos",
            f"{base}/videos/generations",
            f"{base}/video/generations",
        ]
        errors: list[BaseException] = []
        response: Any = None
        endpoint_used = ""
        for endpoint in endpoints:
            self._check_cancel()
            try:
                if first_frame:
                    mime = mimetypes.guess_type(first_frame.name)[0] or "image/png"
                    response = await self._request_json(
                        client,
                        "POST",
                        endpoint,
                        data={
                            "model": model.id,
                            "prompt": full_prompt,
                            "size": size,
                            "seconds": str(duration),
                        },
                        files={
                            "input_reference": (
                                first_frame.name,
                                first_frame.read_bytes(),
                                mime,
                            )
                        },
                    )
                else:
                    response = await self._post_json_with_param_fallback(
                        client,
                        endpoint,
                        {
                            "model": model.id,
                            "prompt": full_prompt,
                            "size": size,
                            "seconds": str(duration),
                        },
                        minimal={"model": model.id, "prompt": full_prompt, "size": size},
                    )
                endpoint_used = endpoint
                break
            except HttpAPIError as exc:
                errors.append(exc)
                if exc.status_code in {400, 404, 405, 415, 422}:
                    continue
                raise
        if response is None:
            raise self._best_error(errors, "Не найден endpoint генерации видео.")

        direct = self._filter_candidates(self._media_candidates(response, "video"), "video")
        if direct:
            return ProviderResult(
                direct,
                response,
                endpoint_used,
                {"duration": duration, "size": size},
            )
        if not isinstance(response, dict):
            raise GenerationError("Не удалось распознать ответ видео-API.")

        task_id = self._video_task_id(response)
        if not task_id:
            status = _status_of(response)
            if _is_failure_status(status):
                raise GenerationError(
                    self._payload_error(response) or "Видео-задача завершилась с ошибкой."
                )
            raise GenerationError("OpenAI Video не вернул идентификатор задачи.")

        poll_urls = [
            f"{endpoint_used}/{task_id}",
            f"{base}/videos/{task_id}",
            f"{base}/video/{task_id}",
            f"{base}/tasks/{task_id}",
        ]
        final = await self._poll_first_available(
            client, poll_urls, "video", "OpenAI Video · рендер"
        )
        content_url = f"{endpoint_used}/{task_id}/content"
        candidates = self._filter_candidates(self._media_candidates(final, "video"), "video")
        if not candidates and isinstance(final, dict):
            enriched = dict(final)
            enriched["_content_url"] = content_url
            candidates = self._filter_candidates(
                self._media_candidates(enriched, "video"), "video"
            )
        if not candidates:
            candidates = [MediaCandidate(content_url, "video", "video/mp4", "api-content")]
        return ProviderResult(
            candidates=candidates,
            raw=final,
            endpoint=endpoint_used,
            meta={"duration": duration, "size": size},
        )

    async def _video_generic(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        negative: str,
        params: dict[str, Any],
        first_frame: Path | None,
        last_frame: Path | None,
    ) -> ProviderResult:
        base = self.credential.base_url.rstrip("/")
        aspect = str(params.get("aspect_ratio") or "16:9")
        duration = _int_param(params, "duration", 5)
        resolution = str(params.get("resolution") or "1080p")
        fps = _int_param(params, "fps", 24)
        full_prompt = _clean_prompt(prompt, negative, False)
        host = urlparse_host(base)
        direct_host = any(
            token in host
            for token in ("luma", "kling", "runway", "novita", "siliconflow", "dashscope")
        )
        reference_primary = ""
        reference_alt = ""
        if first_frame:
            mime = mimetypes.guess_type(first_frame.name)[0] or "image/png"
            reference_primary = (
                f"data:{mime};base64,{base64.b64encode(first_frame.read_bytes()).decode('ascii')}"
            )
            reference_alt = reference_primary
        last_primary = ""
        last_alt = ""
        if last_frame:
            mime = mimetypes.guess_type(last_frame.name)[0] or "image/png"
            last_primary = (
                f"data:{mime};base64,{base64.b64encode(last_frame.read_bytes()).decode('ascii')}"
            )
            last_alt = last_primary

        body: dict[str, Any] = {
            "model": model.id,
            "prompt": full_prompt,
            "aspect_ratio": aspect,
            "duration": duration,
        }
        if not direct_host:
            body["resolution"] = resolution
            body["fps"] = fps
        if model.supports_negative and negative:
            body["negative_prompt"] = negative
        if "seed" in params:
            body["seed"] = _int_param(params, "seed")
        if "motion_strength" in params:
            body["motion_strength"] = _float_param(params, "motion_strength", 0.5)
        if first_frame:
            body["image"] = reference_primary
        if last_frame:
            body["last_frame_image"] = last_primary

        variants: list[dict[str, Any]] = [dict(body)]
        if first_frame or last_frame:
            alt = dict(body)
            if first_frame:
                alt.pop("image", None)
                alt["image_url"] = reference_alt
            if last_frame:
                alt.pop("last_frame_image", None)
                alt["end_image_url"] = last_alt
            variants.append(alt)
            alt2 = dict(body)
            if first_frame:
                alt2.pop("image", None)
                alt2["start_image"] = reference_primary
            if last_frame:
                alt2.pop("last_frame_image", None)
                alt2["end_image"] = last_alt
            variants.append(alt2)
        if "resolution" in body or "fps" in body:
            variants.append(
                {key: value for key, value in body.items() if key not in {"resolution", "fps"}}
            )
        string_duration = dict(body)
        string_duration["duration"] = str(duration)
        variants.append(string_duration)
        lean = {
            key: value
            for key, value in body.items()
            if key not in {"resolution", "fps", "model"}
        }
        if lean:
            variants.append(lean)
        unique_variants: list[dict[str, Any]] = []
        for item in variants:
            if item not in unique_variants:
                unique_variants.append(item)
        variants = unique_variants

        endpoints = [
            f"{base}/videos/generations",
            f"{base}/video/generations",
            f"{base}/videos",
            f"{base}/generate/video",
            f"{base}/video/generate",
        ]
        errors: list[BaseException] = []
        payload: Any = None
        endpoint_used = ""
        for endpoint in endpoints:
            self._check_cancel()
            for candidate_body in variants:
                self._emit(
                    tr("Запуск видео через {}…").format(endpoint.rsplit("/", 1)[-1]), 9
                )
                try:
                    payload = await self._post_json_with_param_fallback(
                        client,
                        endpoint,
                        candidate_body,
                        minimal=_minimal_body(candidate_body),
                    )
                    endpoint_used = endpoint
                    break
                except HttpAPIError as exc:
                    errors.append(exc)
                    if exc.status_code in {400, 404, 405, 415, 422}:
                        continue
                    raise
            if payload is not None:
                break

        if payload is None:
            payload = await self._video_chat(
                client, model, full_prompt, aspect, first_frame, errors
            )
            endpoint_used = f"{base}/chat/completions"

        if payload is None:
            raise self._best_error(errors, "Не найден endpoint генерации видео.")
        result = await self._video_from_payload(
            client, payload, base, endpoint_used, errors, "Видео · рендер"
        )
        result.meta.update({"duration": duration, "resolution": resolution})
        return result

    async def _video_chat(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        aspect: str,
        first_frame: Path | None,
        errors: list[BaseException],
    ) -> Any | None:
        base = self.credential.base_url.rstrip("/")
        text_prompt = _augment_aspect_prompt(prompt, aspect)
        content: Any = text_prompt
        if first_frame:
            mime = mimetypes.guess_type(first_frame.name)[0] or "image/png"
            encoded = base64.b64encode(first_frame.read_bytes()).decode("ascii")
            content = [
                {"type": "text", "text": text_prompt},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}},
            ]
        base_body: dict[str, Any] = {
            "model": model.id,
            "messages": [{"role": "user", "content": content}],
        }
        variants = [
            {**base_body, "modalities": ["video", "text"]},
            {**base_body, "modalities": ["image", "video", "text"]},
            dict(base_body),
        ]
        for body in variants:
            try:
                payload = await self._request_json(
                    client, "POST", f"{base}/chat/completions", json_body=body
                )
            except HttpAPIError as exc:
                errors.append(exc)
                if exc.status_code in {400, 404, 405, 415, 422}:
                    continue
                raise
            if self._filter_candidates(self._media_candidates(payload, "video"), "video"):
                return payload
            if isinstance(payload, dict) and (
                self._video_task_id(payload) or _status_of(payload)
            ):
                return payload
            text = self._assistant_text(payload)
            if text:
                errors.append(
                    GenerationError(
                        f"Модель ответила текстом вместо видео: {_short(text, 500)}"
                    )
                )
        return None

    async def _video_from_payload(
        self,
        client: httpx.AsyncClient,
        payload: Any,
        base: str,
        endpoint_used: str,
        errors: list[BaseException],
        stage: str,
    ) -> ProviderResult:
        direct = self._filter_candidates(self._media_candidates(payload, "video"), "video")
        if direct:
            return ProviderResult(direct, payload, endpoint_used)

        if isinstance(payload, dict):
            nested = payload.get("data") if isinstance(payload.get("data"), dict) else None
            if nested:
                nested_direct = self._filter_candidates(
                    self._media_candidates(nested, "video"), "video"
                )
                if nested_direct:
                    return ProviderResult(nested_direct, payload, endpoint_used)

        status = _status_of(payload)
        if _is_failure_status(status):
            raise GenerationError(
                self._payload_error(payload) or "Видео-задача завершилась с ошибкой."
            )
        if not isinstance(payload, dict):
            raise GenerationError("Не удалось распознать ответ видео-API.")

        poll_urls = self._video_poll_urls(payload, base, endpoint_used)
        if not poll_urls:
            if _is_success_status(status):
                raise GenerationError(
                    self._payload_error(payload)
                    or "Видео-задача завершилась, но ссылка на файл отсутствует."
                )
            raise GenerationError("Видео-API не вернул ни ссылку, ни идентификатор задачи.")

        final = await self._poll_first_available(
            client, poll_urls, "video", stage
        )
        candidates = self._filter_candidates(
            self._media_candidates(final, "video"), "video"
        )
        if not candidates:
            task_id = self._video_task_id(payload)
            if task_id:
                content = MediaCandidate(
                    f"{endpoint_used}/{task_id}/content", "video", "video/mp4", "api-content"
                )
                candidates = [content]
        if not candidates:
            raise GenerationError(
                self._payload_error(final)
                or "Задача завершилась, но провайдер не вернул видеофайл."
            )
        return ProviderResult(candidates, final, endpoint_used)

    @staticmethod
    def _video_task_id(payload: Any) -> str:
        if not isinstance(payload, dict):
            return ""
        for key in (
            "task_id",
            "request_id",
            "prediction_id",
            "job_id",
            "operation_id",
            "generation_id",
            "id",
        ):
            value = payload.get(key)
            if isinstance(value, (str, int)) and str(value).strip():
                return str(value).strip()
        nested = _find_nested_value(
            payload,
            {
                "task_id",
                "request_id",
                "prediction_id",
                "job_id",
                "operation_id",
                "generation_id",
            },
        )
        return str(nested).strip() if isinstance(nested, (str, int)) else ""

    @staticmethod
    def _video_poll_urls(payload: Any, base: str, endpoint_used: str) -> list[str]:
        if not isinstance(payload, dict):
            return []
        urls: list[str] = []
        for key in (
            "polling_url",
            "status_url",
            "poll_url",
            "statusUrl",
            "pollingUrl",
            "result_url",
            "get_url",
            "content_url",
        ):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                urls.append(value.strip())
        for key in ("urls", "links"):
            group = payload.get(key)
            if isinstance(group, dict):
                for nested_key in ("get", "status", "self", "poll", "result"):
                    value = group.get(nested_key)
                    if isinstance(value, str) and value.strip():
                        urls.append(value.strip())
        nested = _find_nested_value(
            payload, {"polling_url", "status_url", "poll_url", "statusurl", "pollingurl"}
        )
        if isinstance(nested, str) and nested.strip():
            urls.append(nested.strip())
        task_id = UniversalClient._video_task_id(payload)
        if task_id:
            for pattern in (
                f"{endpoint_used}/{task_id}",
                f"{base}/videos/generations/{task_id}",
                f"{base}/video/generations/{task_id}",
                f"{base}/videos/{task_id}",
                f"{base}/video/{task_id}",
                f"{base}/tasks/{task_id}",
                f"{base}/jobs/{task_id}",
                f"{base}/predictions/{task_id}",
                f"{base}/generations/{task_id}",
            ):
                urls.append(pattern)
        deduped: list[str] = []
        for url in urls:
            if url and url not in deduped:
                deduped.append(url)
        return deduped

    async def _poll_first_available(
        self,
        client: httpx.AsyncClient,
        urls: list[str],
        expected_kind: str,
        stage: str,
    ) -> Any:
        errors: list[BaseException] = []
        for url in urls:
            self._check_cancel()
            try:
                first = await self._request_json(client, "GET", url)
            except HttpAPIError as exc:
                errors.append(exc)
                if exc.status_code in {400, 404, 405}:
                    continue
                if exc.status_code in {401, 402, 403, 429}:
                    raise
                await self._sleep(0.8)
                try:
                    first = await self._request_json(client, "GET", url)
                except HttpAPIError as inner:
                    errors.append(inner)
                    continue
            return await self._poll_json(
                client,
                url,
                expected_kind,
                stage,
                initial=first,
                interval=GENERIC_POLL_INTERVAL,
            )
        raise self._best_error(errors, "Не удалось найти рабочую ссылку опроса задачи.")

    # ------------------------------------------------------------------
    # Provider queue adapters
    # ------------------------------------------------------------------
    async def _fal_queue(
        self,
        client: httpx.AsyncClient,
        model_id: str,
        payload: dict[str, Any],
        expected_kind: str,
    ) -> ProviderResult:
        queue_base = "https://queue.fal.run"
        parsed = _urlparse(self.credential.base_url)
        host = (parsed.hostname or "").lower()
        if host in {"127.0.0.1", "localhost", "::1"}:
            queue_base = f"{parsed.scheme}://{parsed.netloc}"
        elif "fal.run" in host:
            queue_base = f"{parsed.scheme}://{host}"
            if parsed.port:
                queue_base += f":{parsed.port}"
        endpoint = f"{queue_base}/{model_id.lstrip('/')}"
        self._emit(tr("Fal · постановка задачи в очередь…"), 10)
        response = await self._post_json_with_param_fallback(
            client,
            endpoint,
            payload,
            minimal={"prompt": payload.get("prompt", "")},
        )
        if not isinstance(response, dict):
            candidates = self._media_candidates(response, expected_kind)
            if not candidates:
                raise GenerationError("Fal вернул ответ без медиафайла.")
            return ProviderResult(candidates, response, endpoint)

        direct = self._media_candidates(response, expected_kind)
        status = _status_of(response)
        if direct and (not status or _is_success_status(status)):
            return ProviderResult(direct, response, endpoint)
        if _is_failure_status(status):
            raise GenerationError(
                self._payload_error(response) or "Fal: задача завершилась с ошибкой."
            )

        request_id = response.get("request_id") or response.get("id")
        status_url = response.get("status_url") or response.get("statusUrl")
        response_url = response.get("response_url") or response.get("responseUrl")
        if not status_url and request_id:
            status_url = f"{endpoint}/requests/{request_id}/status"
        if not response_url and request_id:
            response_url = f"{endpoint}/requests/{request_id}"
        if not status_url:
            raise GenerationError("Fal не вернул status URL.")

        started = time.time()
        while True:
            self._check_cancel()
            if time.time() - started > MAX_POLL_SECONDS:
                raise GenerationError("Fal: превышено время ожидания рендера.")
            status_payload = await self._request_json(client, "GET", str(status_url))
            state = _status_of(status_payload)
            self._emit(
                f"Fal · {self._queue_label(state)}",
                22 + min(52, int((time.time() - started) / MAX_POLL_SECONDS * 52)),
            )
            if _is_failure_status(state):
                raise GenerationError(
                    self._payload_error(status_payload) or "Fal: задача завершилась с ошибкой."
                )
            if _is_success_status(state):
                final_url = (
                    status_payload.get("response_url") if isinstance(status_payload, dict) else None
                )
                final_url = final_url or response_url
                if final_url:
                    final = await self._request_json(client, "GET", str(final_url))
                else:
                    final = status_payload
                candidates = self._media_candidates(final, expected_kind)
                if not candidates and response_url and final is not status_payload:
                    final = await self._request_json(client, "GET", str(response_url))
                    candidates = self._media_candidates(final, expected_kind)
                if not candidates:
                    raise GenerationError("Fal завершил задачу, но не вернул медиафайл.")
                return ProviderResult(
                    candidates,
                    final,
                    endpoint,
                    {"queue_status": status_payload},
                )
            await self._sleep(FAL_POLL_INTERVAL)

    async def _replicate_run(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        payload: dict[str, Any],
        expected_kind: str,
    ) -> ProviderResult:
        base = self.credential.base_url.rstrip("/")
        version = ""
        latest = model.raw.get("latest_version")
        if isinstance(latest, dict):
            version = str(latest.get("id") or "")
        if not version:
            version = str(model.raw.get("version") or "")
        if version:
            endpoint = f"{base}/predictions"
            body = {"version": version, "input": payload}
        else:
            model_id = model.id.split(":", 1)[0]
            endpoint = f"{base}/models/{model_id}/predictions"
            body = {"input": payload}
        self._emit(tr("Replicate · постановка задачи…"), 10)
        response = await self._request_json(
            client,
            "POST",
            endpoint,
            json_body=body,
            headers_extra={"Prefer": "wait=60"},
        )
        if not isinstance(response, dict):
            candidates = self._media_candidates(response, expected_kind)
            return ProviderResult(candidates, response, endpoint)
        if _is_success_status(_status_of(response)):
            candidates = self._media_candidates(
                response.get("output", response), expected_kind
            )
            if not candidates:
                candidates = self._media_candidates(response, expected_kind)
            return ProviderResult(candidates, response, endpoint)
        if _is_failure_status(_status_of(response)):
            raise GenerationError(
                self._payload_error(response) or "Replicate: задача завершилась с ошибкой."
            )

        poll_url = ""
        urls = response.get("urls")
        if isinstance(urls, dict):
            poll_url = str(urls.get("get") or urls.get("status") or "")
        if not poll_url:
            nested = _find_nested_value(response, {"get", "poll_url", "status_url"})
            if isinstance(nested, str):
                poll_url = nested
        task_id = response.get("id")
        if not poll_url and task_id:
            poll_url = f"{base}/predictions/{task_id}"
        if not poll_url:
            raise GenerationError("Replicate не вернул URL отслеживания.")
        poll_url = _absolute_url(base, poll_url)

        started = time.time()
        while True:
            self._check_cancel()
            if time.time() - started > MAX_POLL_SECONDS:
                raise GenerationError("Replicate: превышено время ожидания.")
            poll = await self._request_json(client, "GET", poll_url)
            state = _status_of(poll)
            self._emit(
                f"Replicate · {self._queue_label(state)}",
                22 + min(52, int((time.time() - started) / MAX_POLL_SECONDS * 52)),
            )
            if _is_failure_status(state):
                raise GenerationError(
                    self._payload_error(poll) or "Replicate: задача завершилась с ошибкой."
                )
            if _is_success_status(state):
                output = poll.get("output") if isinstance(poll, dict) else poll
                candidates = self._media_candidates(output, expected_kind)
                if not candidates:
                    candidates = self._media_candidates(poll, expected_kind)
                if not candidates:
                    raise GenerationError("Replicate завершил задачу без медиафайла.")
                return ProviderResult(candidates, poll, endpoint)
            await self._sleep(POLL_INTERVAL)

    async def _poll_json(
        self,
        client: httpx.AsyncClient,
        url: str,
        expected_kind: str,
        stage: str,
        *,
        initial: Any = None,
        interval: float = POLL_INTERVAL,
        max_seconds: float = MAX_POLL_SECONDS,
    ) -> Any:
        started = time.time()
        payload: Any = initial
        while True:
            self._check_cancel()
            if payload is not None:
                status = _status_of(payload)
                elapsed = time.time() - started
                progress_value = 22 + min(52, int(elapsed / max_seconds * 52))
                if isinstance(payload, dict) and isinstance(
                    payload.get("progress"), (int, float)
                ):
                    raw_progress = float(payload["progress"])
                    if raw_progress > 1:
                        raw_progress = raw_progress / 100.0
                    progress_value = max(
                        progress_value, 20 + int(max(0.0, min(1.0, raw_progress)) * 55)
                    )
                self._emit(
                    f"{stage} · {self._queue_label(status)} · {int(elapsed)} " + tr("с"),
                    progress_value,
                )
                if isinstance(payload, dict) and payload.get("error"):
                    raise GenerationError(
                        self._payload_error(payload) or tr("{}: ошибка.").format(stage)
                    )
                if _is_failure_status(status):
                    raise GenerationError(
                        self._payload_error(payload)
                        or tr("{}: задача завершилась с ошибкой.").format(stage)
                    )
                if _is_success_status(status):
                    return payload
                if not status:
                    candidates = self._media_candidates(payload, expected_kind)
                    if candidates:
                        return payload
                    if not isinstance(payload, dict):
                        return payload

            if time.time() - started > max_seconds:
                raise GenerationError(
                    f"{stage}: превышено время ожидания ({int(max_seconds)} с)."
                )
            await self._sleep(interval)
            try:
                payload = await self._request_json(client, "GET", url)
            except HttpAPIError as exc:
                if exc.status_code in {404, 405}:
                    raise
                if exc.status_code in {429, 500, 502, 503, 504}:
                    LOGGER.info(
                        "Временная ошибка опроса %s: HTTP %s", url, exc.status_code
                    )
                    continue
                raise

    async def _replicate_upload(self, client: httpx.AsyncClient, path: Path) -> str:
        base = self.credential.base_url.rstrip("/")
        mime = mimetypes.guess_type(path.name)[0] or "image/png"
        try:
            with path.open("rb") as handle:
                payload = await self._request_json(
                    client,
                    "POST",
                    f"{base}/files",
                    files={"file": (path.name, handle.read(), mime)},
                )
            if isinstance(payload, dict):
                urls = payload.get("urls")
                if isinstance(urls, dict) and urls.get("get"):
                    return str(urls["get"])
                for key in ("url", "download_url"):
                    if payload.get(key):
                        return str(payload[key])
        except Exception:
            pass
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{encoded}"

    @staticmethod
    def _replicate_schema_properties(model: ModelInfo) -> set[str]:
        latest = model.raw.get("latest_version")
        schema = None
        if isinstance(latest, dict):
            schema = latest.get("openapi_schema") or latest.get("openapiSchema")
        if not schema:
            schema = model.raw.get("openapi_schema") or model.raw.get("openapiSchema")
        if isinstance(schema, str):
            try:
                schema = json.loads(schema)
            except json.JSONDecodeError:
                schema = None
        if not isinstance(schema, dict):
            return set()
        try:
            props = schema["components"]["schemas"]["Input"]["properties"]
            if isinstance(props, dict):
                return set(props.keys())
        except (KeyError, TypeError):
            pass
        return set()

    @staticmethod
    def _pick_schema_key(schema: set[str], candidates: list[str]) -> str:
        if not schema:
            return ""
        for candidate in candidates:
            if candidate in schema:
                return candidate
        return ""

    # ------------------------------------------------------------------
    # Prompt enhancement
    # ------------------------------------------------------------------
    async def enhance_prompt(
        self, text_model: ModelInfo, prompt: str, mode: str = "image"
    ) -> str:
        if text_model.category != "text":
            raise GenerationError("Для улучшения промпта нужна текстовая LLM.")
        system = (
            "You are a principal art director and prompt engineer. Rewrite the user's idea "
            "into one production-ready generation prompt. Preserve the original language. "
            "Add precise composition, lighting, lens/camera language, materials, color palette, "
            "atmosphere and quality cues. Do not explain your changes, do not use markdown, "
            "and return only the final prompt. For video, describe subject motion, camera motion, "
            "pacing and continuity explicitly."
        )
        if mode == "video":
            system += " The result must be a cinematic video prompt, not a still-image prompt."
        user_text = f"Original idea:\n{prompt.strip()}"
        provider = self._effective_engine(text_model)
        timeout = httpx.Timeout(90.0, connect=20.0, read=90.0)
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "AetherForgeStudio/1.2 (cross-platform)"},
        ) as client:
            if provider == "google":
                endpoint = f"{self.credential.base_url.rstrip('/')}/models/{text_model.id}:generateContent"
                body = {
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": user_text}]}],
                    "generationConfig": {"temperature": 0.75, "maxOutputTokens": 700},
                }
                payload = await self._request_json(client, "POST", endpoint, json_body=body)
                text = self._assistant_text(payload)
            else:
                endpoint = f"{self.credential.base_url.rstrip('/')}/chat/completions"
                body = {
                    "model": text_model.id,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user_text},
                    ],
                    "temperature": 0.75,
                    "max_tokens": 700,
                }
                try:
                    payload = await self._request_json(
                        client, "POST", endpoint, json_body=body
                    )
                except HttpAPIError as exc:
                    if exc.status_code not in {400, 422}:
                        raise
                    retry = dict(body)
                    retry.pop("max_tokens", None)
                    retry["max_completion_tokens"] = 700
                    payload = await self._request_json(
                        client, "POST", endpoint, json_body=retry
                    )
                text = self._assistant_text(payload)
        text = (text or "").strip()
        text = re.sub(r"^```(?:text|markdown)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text).strip()
        text = text.strip("\"'«» ").strip()
        if not text:
            raise GenerationError("LLM вернула пустой промпт.")
        return text

    # ------------------------------------------------------------------
    # Universal response extraction
    # ------------------------------------------------------------------
    def _media_candidates(self, payload: Any, expected_kind: str) -> list[MediaCandidate]:
        candidates: list[MediaCandidate] = []
        seen: set[str] = set()

        def add(candidate: MediaCandidate) -> None:
            if isinstance(candidate.value, bytes):
                signature = f"bytes:{len(candidate.value)}:{hash(candidate.value[:64])}"
            else:
                signature = f"{candidate.kind}:{candidate.value[:300]}"
            if signature in seen:
                return
            seen.add(signature)
            candidates.append(candidate)

        def add_binary(raw: bytes, mime: str, hint_key: str, node: Any) -> None:
            if not raw:
                return
            magic = _magic_kind(raw)
            if magic:
                kind, magic_mime, _ = magic
                add(
                    MediaCandidate(
                        raw,
                        kind,
                        mime or magic_mime,
                        hint_key,
                        self._candidate_meta(node) if isinstance(node, dict) else {},
                    )
                )
                return
            hint = _nearest_media_key(hint_key)
            if not hint and not mime:
                return
            kind = hint or ("video" if mime.startswith("video") else "image")
            add(
                MediaCandidate(
                    raw,
                    kind,
                    mime or ("video/mp4" if kind == "video" else "image/png"),
                    hint_key,
                    self._candidate_meta(node) if isinstance(node, dict) else {},
                )
            )

        def visit(node: Any, key: str = "", depth: int = 0) -> None:
            if depth > 22:
                return
            lower_key = key.lower()
            if lower_key in SKIP_MEDIA_KEYS:
                return

            if isinstance(node, dict):
                for b64_key in (
                    "b64_json",
                    "bytesBase64Encoded",
                    "bytesbase64encoded",
                    "image_base64",
                    "video_base64",
                    "b64",
                    "base64",
                    "image_data",
                    "video_data",
                ):
                    value = node.get(b64_key)
                    if isinstance(value, str) and value.strip():
                        try:
                            raw = _decode_base64(value)
                        except GenerationError:
                            raw = b""
                        add_binary(raw, _mime_from_data_uri(value), b64_key, node)
                        return
                inline = node.get("inlineData") or node.get("inline_data")
                if isinstance(inline, dict):
                    data = inline.get("data")
                    mime = str(
                        inline.get("mimeType") or inline.get("mime_type") or ""
                    ).lower()
                    if isinstance(data, str) and data:
                        add_binary(_decode_base64(data), mime, "inlineData", node)
                        return
                images = node.get("images")
                if isinstance(images, list):
                    for item in images:
                        visit(item, "images", depth + 1)
                for child_key, child in node.items():
                    if str(child_key).lower() in SKIP_MEDIA_KEYS:
                        continue
                    visit(child, str(child_key), depth + 1)
                return

            if isinstance(node, list):
                for item in node:
                    visit(item, key, depth + 1)
                return

            if not isinstance(node, str):
                return
            value = node.strip()
            if not value:
                return

            if value.startswith("data:") and "," in value:
                mime = _mime_from_data_uri(value)
                if mime.startswith("video/"):
                    kind = "video"
                elif mime.startswith("image/"):
                    kind = "image"
                else:
                    hint = _nearest_media_key(lower_key)
                    kind = hint or expected_kind
                add(MediaCandidate(value, kind, mime, lower_key))
                return

            if value.startswith(("http://", "https://")):
                if any(part in lower_key for part in BAD_URL_PARTS):
                    return
                key_kind = _nearest_media_key(lower_key)
                if _is_video_url(value):
                    kind = "video"
                elif _is_image_url(value):
                    kind = "image"
                elif key_kind:
                    kind = key_kind
                else:
                    kind = expected_kind
                if expected_kind == "video" and lower_key in {
                    "image",
                    "image_url",
                    "input_image",
                    "init_image",
                    "reference_image",
                    "input_reference",
                }:
                    kind = "image"
                add(MediaCandidate(value, kind, "", lower_key))
                return

            if lower_key in TEXT_MEDIA_KEYS:
                for url in _text_media_urls(value):
                    kind = (
                        "video"
                        if _is_video_url(url)
                        else "image"
                        if _is_image_url(url)
                        else expected_kind
                    )
                    add(MediaCandidate(url, kind, "", lower_key))
                for match in re.finditer(
                    r"data:(?:image|video)/[^;\s]+;base64,[A-Za-z0-9+/=]+", value
                ):
                    token = match.group(0)
                    mime = _mime_from_data_uri(token)
                    kind = "video" if mime.startswith("video") else "image"
                    add(MediaCandidate(token, kind, mime, lower_key))
                if _looks_like_base64(value):
                    try:
                        raw = _decode_base64(value)
                    except GenerationError:
                        return
                    add_binary(raw, "", lower_key, {})
                return

            if _looks_like_base64(value):
                try:
                    raw = _decode_base64(value)
                except GenerationError:
                    return
                add_binary(raw, "", lower_key, {})

        if isinstance(payload, dict) and "_binary_content" in payload:
            content = payload["_binary_content"]
            mime = str(payload.get("_content_type", ""))
            if isinstance(content, (bytes, bytearray)) and content:
                magic = _magic_kind(bytes(content))
                kind = (
                    magic[0]
                    if magic
                    else "video"
                    if mime.startswith("video/")
                    else "image"
                )
                add(MediaCandidate(bytes(content), kind, mime, "binary"))
                return candidates

        visit(payload)
        return candidates

    @staticmethod
    def _candidate_meta(node: dict[str, Any]) -> dict[str, Any]:
        meta: dict[str, Any] = {}
        for key in (
            "width",
            "height",
            "duration",
            "size",
            "content_type",
            "mime_type",
            "seed",
            "fps",
        ):
            if key in node and isinstance(node[key], (str, int, float, list, tuple)):
                meta[key] = node[key]
        if "size" in meta and isinstance(meta["size"], dict):
            width = meta["size"].get("width")
            height = meta["size"].get("height")
            if width and height:
                meta["size"] = [width, height]
        return meta

    @staticmethod
    def _assistant_text(payload: Any) -> str:
        if not isinstance(payload, dict):
            return ""
        choices = payload.get("choices")
        if isinstance(choices, list) and choices:
            message = choices[0].get("message") if isinstance(choices[0], dict) else None
            if isinstance(message, dict):
                content = message.get("content")
                if isinstance(content, str):
                    return content.strip()
                if isinstance(content, list):
                    parts = []
                    for item in content:
                        if isinstance(item, dict) and item.get("type") in {"text", "output_text"}:
                            parts.append(str(item.get("text", "")))
                    return "\n".join(part for part in parts if part).strip()
                if isinstance(message.get("text"), str):
                    return message["text"].strip()
            text = choices[0].get("text") if isinstance(choices[0], dict) else None
            if isinstance(text, str):
                return text.strip()
        for key in ("output_text", "text", "response", "answer"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        candidates = payload.get("candidates")
        if isinstance(candidates, list) and candidates:
            content = candidates[0].get("content", {}) if isinstance(candidates[0], dict) else {}
            parts = content.get("parts", []) if isinstance(content, dict) else []
            texts = [
                str(item.get("text", ""))
                for item in parts
                if isinstance(item, dict) and item.get("text")
            ]
            return "\n".join(texts).strip()
        return ""

    @staticmethod
    def _payload_error(payload: Any) -> str:
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                message = _message_from_payload(error)
                metadata = error.get("metadata")
                raw = ""
                if isinstance(metadata, dict):
                    raw = str(metadata.get("raw") or "").strip()
                if raw and raw not in message:
                    message = f"{message} · {raw}" if message else raw
                if message:
                    return _short(message, 900)
        message = _message_from_payload(payload)
        return _short(message, 900) if message else ""

    @staticmethod
    def _queue_label(status: str) -> str:
        labels = {
            "in_queue": tr("в очереди"),
            "queued": tr("в очереди"),
            "pending": tr("в очереди"),
            "starting": tr("подготовка"),
            "processing": tr("рендер"),
            "in_progress": tr("рендер"),
            "running": tr("рендер"),
            "rendering": tr("рендер"),
            "generating": tr("рендер"),
            "completed": tr("готово"),
            "succeeded": tr("готово"),
            "success": tr("готово"),
            "ready": tr("готово"),
            "done": tr("готово"),
            "failed": tr("ошибка"),
            "error": tr("ошибка"),
            "canceled": tr("отменено"),
            "cancelled": tr("отменено"),
            "moderated": tr("отклонено модерацией"),
        }
        return labels.get(status, status or tr("ожидание"))

    @staticmethod
    def _openai_image_size(aspect: str, is_gpt_image: bool) -> str:
        if aspect == "1:1":
            return "1024x1024"
        if aspect in {"9:16", "3:4", "2:3"}:
            return "1024x1536" if is_gpt_image else "1024x1792"
        return "1536x1024" if is_gpt_image else "1792x1024"


# ----------------------------------------------------------------------
# Module helpers used by the class
# ----------------------------------------------------------------------
def _urlparse(url: str):
    from urllib.parse import urlparse

    return urlparse(url)


def _absolute_url(base: str, url: str) -> str:
    if url.startswith(("http://", "https://")):
        return url
    parsed = _urlparse(base)
    if url.startswith("/"):
        return f"{parsed.scheme}://{parsed.netloc}{url}"
    return f"{base.rstrip('/')}/{url.lstrip('/')}"


def urlparse_host(url: str) -> str:
    try:
        return _urlparse(url).hostname or ""
    except Exception:
        return ""


