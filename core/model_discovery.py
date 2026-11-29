"""Dynamic model discovery and capability inference.

The discovery engine understands the common model-list dialects used by
OpenAI-compatible gateways, OpenRouter, Replicate, Fal, Black Forest Labs and
Google.  It never relies on a hard-coded catalogue: every model is loaded from
the API (or, when a provider does not expose a catalogue, from the models
already declared in the OpenCode config).
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable
from urllib.parse import urljoin, urlparse

import httpx

from .i18n import tr
from .opencode_harvester import Credential, normalize_provider_name


# ----------------------------------------------------------------------
# Dataclasses
# ----------------------------------------------------------------------


@dataclass
class ParamSpec:
    name: str
    label: str
    kind: str
    default: Any
    choices: list[Any] = field(default_factory=list)
    minimum: float = 0.0
    maximum: float = 100.0
    step: float = 1.0
    suffix: str = ""
    hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "kind": self.kind,
            "default": self.default,
            "choices": list(self.choices),
            "minimum": self.minimum,
            "maximum": self.maximum,
            "step": self.step,
            "suffix": self.suffix,
            "hint": self.hint,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ParamSpec":
        return cls(
            name=str(data.get("name", "")),
            label=str(data.get("label", "")),
            kind=str(data.get("kind", "choice")),
            default=data.get("default"),
            choices=list(data.get("choices") or []),
            minimum=float(data.get("minimum", 0) or 0),
            maximum=float(data.get("maximum", 100) or 100),
            step=float(data.get("step", 1) or 1),
            suffix=str(data.get("suffix", "")),
            hint=str(data.get("hint", "")),
        )


@dataclass
class ModelInfo:
    id: str
    name: str
    category: str
    provider: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    created: int = 0
    engine: str = "openai_compatible"
    family: str = ""
    parameters: list[ParamSpec] = field(default_factory=list)
    supports_reference: bool = False
    supports_last_frame: bool = False
    supports_negative: bool = False
    quality: str = ""
    price: str = ""
    price_currency: str = ""
    price_unit: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.name or self.id

    @property
    def quality_label(self) -> str:
        """Human readable quality tier, derived lazily for cached models."""
        if not self.quality:
            self.quality = quality_tier(self.id, self.name, self.family)
        return self.quality

    @property
    def price_label(self) -> str:
        """Formatted price (per image/second) derived from the API payload."""
        if not self.price:
            label, currency, unit = price_details_for(
                self.id,
                self.name,
                self.family,
                self.category,
                self.raw,
            )
            self.price = label
            if not self.price_currency:
                self.price_currency = currency
            if not self.price_unit:
                self.price_unit = unit
        return self.price

    @property
    def is_video(self) -> bool:
        return self.category == "video"

    @property
    def is_image(self) -> bool:
        return self.category == "image"

    @property
    def is_text(self) -> bool:
        return self.category == "text"

    def to_dict(self, include_raw: bool = True) -> dict[str, Any]:
        data = {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "provider": self.provider,
            "description": self.description,
            "tags": list(self.tags),
            "created": self.created,
            "engine": self.engine,
            "family": self.family,
            "parameters": [item.to_dict() for item in self.parameters],
            "supports_reference": self.supports_reference,
            "supports_last_frame": self.supports_last_frame,
            "supports_negative": self.supports_negative,
            "quality": self.quality,
            "price": self.price,
            "price_currency": self.price_currency,
            "price_unit": self.price_unit,
        }
        if include_raw:
            data["raw"] = self.raw
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ModelInfo":
        return cls(
            id=str(data.get("id", "")),
            name=str(data.get("name", "")),
            category=str(data.get("category", "unknown")),
            provider=str(data.get("provider", "")),
            description=str(data.get("description", "")),
            tags=list(data.get("tags") or []),
            created=int(data.get("created", 0) or 0),
            engine=str(data.get("engine", "openai_compatible")),
            family=str(data.get("family", "")),
            parameters=[ParamSpec.from_dict(item) for item in data.get("parameters") or []],
            supports_reference=bool(data.get("supports_reference", False)),
            supports_last_frame=bool(data.get("supports_last_frame", False)),
            supports_negative=bool(data.get("supports_negative", False)),
            quality=str(data.get("quality", "") or ""),
            price=str(data.get("price", "") or ""),
            price_currency=str(data.get("price_currency", "") or ""),
            price_unit=str(data.get("price_unit", "") or ""),
            raw=dict(data.get("raw") or {}),
        )


@dataclass
class DiscoveryResult:
    credential_id: str
    credential_label: str
    models: list[ModelInfo]
    raw_models: list[dict[str, Any]]
    endpoint: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    fetched_at: float = field(default_factory=time.time)
    source: str = "api"
    total_raw: int = 0

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "credential_id": self.credential_id,
            "credential_label": self.credential_label,
            "endpoint": self.endpoint,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "fetched_at": self.fetched_at,
            "source": self.source,
            "total_raw": self.total_raw,
            "model_count": len(self.models),
            "models": [item.to_dict(include_raw=True) for item in self.models],
        }


# ----------------------------------------------------------------------
# Keyword inference
# ----------------------------------------------------------------------

VIDEO_RE = re.compile(
    r"(?i)(?:"
    r"\bvideo\b|\bveo\b|\bsora\b|\bkling\b|\brunway\b|gen[-_ ]?[34]\b|"
    r"\bluma\b|dream[-_ ]?machine|\bhailuo\b|"
    r"\bwan2[.\-]?[125]\b|\bwan[-_ ]?(?:t2v|i2v|video)\b|"
    r"hunyuan[-_ ]?video|\bcogvideo\b|\bpika\b|\bseedance\b|"
    r"\bt2v\b|\bi2v\b|text[-_ ]to[-_ ]video|image[-_ ]to[-_ ]video|"
    r"video[-_ ]generation|motion[-_ ]bucket|"
    r"\bltx[-_ ]?video\b|\bmochi\b|\bstable[-_ ]video\b"
    r")"
)
IMAGE_RE = re.compile(
    r"(?i)(?:"
    r"\bflux\b|dall[-_ ]?e|gpt[-_ ]?image|\bimagen\b|\bideogram\b|"
    r"\brecraft\b|stable[-_ ]?diffusion|\bsdxl\b|\bsd[-_ ]?3\b|"
    r"qwen[-_ ]?image|\bseedream\b|\bkolors\b|\bmidjourney\b|"
    r"\bphotoreal\b|\bphoto[-_ ]?realistic\b|text[-_ ]to[-_ ]image|"
    r"\bt2i\b|image[-_ ]generation|\bimg2img\b|image[-_ ]to[-_ ]image|"
    r"\binpaint|\bhidream\b|\blumina\b|\bplayground\b|\bkandinsky\b|"
    r"\bblack[-_ ]?forest\b|\bimage[-_ ]?edit"
    r")"
)
TEXT_RE = re.compile(
    r"(?i)(?:"
    r"\bchat\b|\binstruct\b|\breason\b|\bclaude\b|\bgpt[-_ ]?[345]\b|"
    r"\bgpt[-_ ]?4o\b|\bgemini\b|\bllama\b|\bmistral\b|\bmixtral\b|"
    r"\bqwen\b|\bdeepseek\b|\bgrok\b|\bphi[-_ ]?\d|\bcommand[-_ ]?r|"
    r"\btext[-_ ]generation\b|\bcompletion\b|\bperplexity\b|\bsonar\b"
    r")"
)

FAMILY_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)flux"), "FLUX"),
    (re.compile(r"(?i)(?:stable[-_ ]?diffusion|sdxl|sd[-_ ]?3|sd[-_ ]?1)"), "Stable Diffusion"),
    (re.compile(r"(?i)imagen"), "Imagen"),
    (re.compile(r"(?i)ideogram"), "Ideogram"),
    (re.compile(r"(?i)recraft"), "Recraft"),
    (re.compile(r"(?i)qwen[-_ ]?image"), "Qwen Image"),
    (re.compile(r"(?i)seedream"), "Seedream"),
    (re.compile(r"(?i)dall[-_ ]?e"), "DALL·E"),
    (re.compile(r"(?i)gpt[-_ ]?image"), "GPT Image"),
    (re.compile(r"(?i)midjourney"), "Midjourney"),
    (re.compile(r"(?i)kolors"), "Kolors"),
    (re.compile(r"(?i)hidream"), "HiDream"),
    (re.compile(r"(?i)lumina"), "Lumina"),
    (re.compile(r"(?i)\bveo\b"), "Veo"),
    (re.compile(r"(?i)\bsora\b"), "Sora"),
    (re.compile(r"(?i)kling"), "Kling"),
    (re.compile(r"(?i)runway|gen[-_ ]?[34]"), "Runway"),
    (re.compile(r"(?i)luma|dream[-_ ]?machine"), "Luma"),
    (re.compile(r"(?i)hailuo|minimax"), "Hailuo"),
    (re.compile(r"(?i)\bwan(?:2|[-_ ]?video|[-_ ]?t2v|[-_ ]?i2v)"), "Wan"),
    (re.compile(r"(?i)hunyuan"), "Hunyuan"),
    (re.compile(r"(?i)cogvideo"), "CogVideo"),
    (re.compile(r"(?i)pika"), "Pika"),
    (re.compile(r"(?i)seedance"), "Seedance"),
    (re.compile(r"(?i)gemini"), "Gemini"),
    (re.compile(r"(?i)claude"), "Claude"),
    (re.compile(r"(?i)gpt"), "GPT"),
    (re.compile(r"(?i)llama"), "Llama"),
    (re.compile(r"(?i)deepseek"), "DeepSeek"),
)


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            if isinstance(item, (str, int, float, bool, list)):
                parts.append(f"{key}={_as_text(item)}")
        return " ".join(parts)
    if isinstance(value, list):
        return " ".join(_as_text(item) for item in value)
    return str(value)


def _walk_dicts(node: Any, depth: int = 0) -> Iterable[dict[str, Any]]:
    if depth > 20:
        return
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk_dicts(value, depth + 1)
    elif isinstance(node, list):
        for value in node:
            yield from _walk_dicts(value, depth + 1)


def _find_next_url(payload: Any, base_url: str) -> str:
    if not isinstance(payload, dict):
        return ""
    candidates: list[Any] = [
        payload.get("next"),
        payload.get("next_url"),
        payload.get("nextPageToken"),
    ]
    links = payload.get("links")
    if isinstance(links, dict):
        candidates.append(links.get("next"))
    for value in candidates:
        if not isinstance(value, str) or not value:
            continue
        if value.startswith("http://") or value.startswith("https://"):
            return value
        if value.startswith("/"):
            return urljoin(base_url + "/", value)
        if value.startswith("?"):
            return base_url + value
    return ""


def _extract_model_id(item: dict[str, Any], path: tuple[str, ...] = ()) -> str:
    for key in ("id", "model", "model_id", "modelId", "slug", "endpoint_id", "endpointId"):
        value = item.get(key)
        if isinstance(value, str) and value.strip() and not value.startswith(("http://", "https://")):
            return value.strip()
    owner = item.get("owner")
    name = item.get("name")
    if isinstance(owner, str) and isinstance(name, str) and owner and name:
        return f"{owner.strip()}/{name.strip()}"
    if isinstance(name, str) and name.strip():
        if name.startswith("models/") or "models" in path or item.get("object") == "model":
            return name.strip()
    return ""


def _looks_like_model(item: dict[str, Any], path: tuple[str, ...]) -> bool:
    model_id = _extract_model_id(item, path)
    if not model_id:
        return False
    keys = {key.lower() for key in item}
    signals = {
        "object",
        "id",
        "model",
        "slug",
        "description",
        "architecture",
        "provider",
        "owned_by",
        "created",
        "pricing",
        "permission",
        "capabilities",
        "supported_generation_methods",
        "versions",
        "latest_version",
        "owner",
    }
    if "models" in path and len(model_id) < 220:
        return True
    return bool(keys & signals) and len(model_id) < 220


def _extract_model_items(payload: Any) -> list[tuple[dict[str, Any], tuple[str, ...]]]:
    results: list[tuple[dict[str, Any], tuple[str, ...]]] = []

    def visit(node: Any, path: tuple[str, ...], depth: int) -> None:
        if depth > 16:
            return
        if isinstance(node, dict):
            if _looks_like_model(node, path):
                results.append((node, path))
                return
            for key, value in node.items():
                visit(value, path + (str(key),), depth + 1)
        elif isinstance(node, list):
            for item in node:
                visit(item, path, depth + 1)

    visit(payload, (), 0)
    return results


def _collect_deep_strings(node: Any, predicate: Callable[[str], bool], depth: int = 0) -> list[str]:
    values: list[str] = []
    if depth > 18:
        return values
    if isinstance(node, dict):
        for key, value in node.items():
            if predicate(str(key).lower()) and isinstance(value, (str, int, float)):
                values.append(str(value))
            else:
                values.extend(_collect_deep_strings(value, predicate, depth + 1))
    elif isinstance(node, list):
        for value in node:
            if isinstance(value, (str, int, float)) and predicate(""):
                values.append(str(value))
            else:
                values.extend(_collect_deep_strings(value, predicate, depth + 1))
    return values


def _collect_deep_lists(node: Any, key_predicate: Callable[[str], bool], depth: int = 0) -> list[Any]:
    values: list[Any] = []
    if depth > 18:
        return values
    if isinstance(node, dict):
        for key, value in node.items():
            if key_predicate(str(key).lower()):
                if isinstance(value, list):
                    values.extend(value)
                elif isinstance(value, (str, int, float)):
                    values.append(value)
                elif isinstance(value, dict):
                    for inner_key in ("values", "allowed", "options", "enum", "items"):
                        inner = value.get(inner_key)
                        if isinstance(inner, list):
                            values.extend(inner)
            values.extend(_collect_deep_lists(value, key_predicate, depth + 1))
    elif isinstance(node, list):
        for value in node:
            values.extend(_collect_deep_lists(value, key_predicate, depth + 1))
    return values


def _deep_has_key(node: Any, names: set[str], depth: int = 0) -> bool:
    if depth > 18:
        return False
    if isinstance(node, dict):
        for key, value in node.items():
            if str(key).lower() in names:
                return True
            if _deep_has_key(value, names, depth + 1):
                return True
    elif isinstance(node, list):
        for value in node:
            if _deep_has_key(value, names, depth + 1):
                return True
    return False


def _extract_modalities(item: dict[str, Any], output: bool = True) -> set[str]:
    modalities: set[str] = set()
    architecture = item.get("architecture")
    containers = [item]
    if isinstance(architecture, dict):
        containers.append(architecture)
    keys = (
        {"output_modalities", "output_modality", "output", "modality"}
        if output
        else {"input_modalities", "input_modality", "input"}
    )
    for container in containers:
        for key, value in container.items():
            if str(key).lower() not in keys:
                continue
            for text in _as_text(value).lower().replace(",", " ").split():
                text = text.strip("[]\"'{}:")
                if text in {"image", "images", "video", "videos", "text", "audio"}:
                    modalities.add("video" if text.startswith("video") else "image" if text.startswith("image") else text)
    return modalities


def _parse_created(value: Any) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            if value.isdigit():
                return int(value)
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return int(parsed.timestamp())
        except (ValueError, TypeError):
            return 0
    return 0


def _pretty_name(model_id: str) -> str:
    tail = model_id.split(":")[0].split("/")[-1]
    tail = re.sub(r"[-_]+", " ", tail).strip()
    if not tail:
        return model_id
    known = {
        "gpt": "GPT",
        "dall": "DALL",
        "e": "E",
        "sdxl": "SDXL",
        "sd3": "SD3",
        "veo": "Veo",
        "sora": "Sora",
        "wan": "Wan",
    }
    parts = [known.get(part.lower(), part) for part in tail.split()]
    return " ".join(part if part.isupper() or any(ch.isdigit() for ch in part) else part.title() for part in parts)


def _family_for(model_id: str, name: str, description: str, category: str) -> str:
    haystack = f"{model_id} {name} {description}"
    for pattern, family in FAMILY_RULES:
        if pattern.search(haystack):
            return family
    if category == "video":
        prefix = model_id.split("/")[0].split(":")[0]
        return _pretty_name(prefix) if prefix else "Video"
    if category == "image":
        prefix = model_id.split("/")[0].split(":")[0]
        return _pretty_name(prefix) if prefix else "Image"
    return _pretty_name(model_id.split("/")[0]) if "/" in model_id else ""


# ----------------------------------------------------------------------
# Quality tiers and pricing
# ----------------------------------------------------------------------

QUALITY_IDEAL = "Идеальное"
QUALITY_GREAT = "Отличное"
QUALITY_FAST = "Хорошее (Быстро)"
QUALITY_BASIC = "Базовое"


def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    """Match a hyphenated catalogue token, not a fragment of another word."""
    parts = [re.escape(part) for part in phrase.replace("_", "-").split("-")]
    return re.compile(
        r"(?<![a-z0-9])" + r"[-_. ]?".join(parts) + r"(?![a-z0-9])",
        re.IGNORECASE,
    )


# Ordered from the strongest evidence to the weakest. Premium modifiers win
# over a family name, then fast variants, then the family's default tier.
_QUALITY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (QUALITY_IDEAL, ("pro", "ultra", "max", "veo", "sora", "gen-4", "kling-2")),
    (QUALITY_FAST, ("schnell", "turbo", "flash", "fast", "lite", "mini", "klein")),
    (QUALITY_IDEAL, ("flux-2", "imagen-3", "imagen-4", "gpt-image")),
    (
        QUALITY_GREAT,
        ("dev", "plus", "hd", "standard", "sd3.5-large", "recraft", "ideogram", "luma", "hailuo"),
    ),
)
_QUALITY_PATTERNS: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = tuple(
    (label, tuple(_phrase_pattern(token) for token in tokens))
    for label, tokens in _QUALITY_RULES
)

_PRICE_NUMBER_RE = re.compile(r"-?(?:\d+(?:[.,]\d+)?|[.,]\d+)(?:[eE][+-]?\d+)?")
_PRICE_IMAGE_KEYS = {
    "per_image",
    "image",
    "images",
    "image_price",
    "price_per_image",
    "cost_per_image",
    "image_cost",
    "per_generation",
    "generation",
    "request",
    "requests",
    "per_request",
    "request_price",
    "output_image",
    "image_output",
    "image_output_price",
}
_PRICE_SECOND_KEYS = {
    "per_second",
    "second",
    "seconds",
    "per_sec",
    "second_price",
    "video",
    "videos",
    "video_price",
    "price_per_second",
    "cost_per_second",
    "second_cost",
    "video_per_second",
    "per_second_price",
}
_PRICE_GENERIC_KEYS = {
    "cost",
    "costs",
    "price",
    "prices",
    "amount",
    "usd",
    "rub",
    "eur",
    "unit",
    "unit_price",
    "price_usd",
    "total",
    "fee",
    "fees",
}
_PRICE_TOKEN_KEYS = {
    "prompt",
    "completion",
    "input",
    "output",
    "prompt_tokens",
    "completion_tokens",
}
_PRICE_TIER_KEYS = {"tiers", "price_tiers", "pricing_tiers", "rate_tiers", "rates"}
# Prices per million tokens / per 1K calls describe a unit the image list
# cannot resolve, so they are never rendered as a per-image price.
_PRICE_SKIP_FRAGMENTS = (
    "per_million",
    "per_1k",
    "per_thousand",
    "million",
    "per_token",
    "token",
)

_CURRENCY_SYMBOLS = {
    "USD": "$",
    "RUB": "₽",
    "EUR": "€",
    "GBP": "£",
    "CNY": "¥",
    "JPY": "¥",
    "KZT": "₸",
    "UAH": "₴",
    "BYN": "Br",
    "TRY": "₺",
    "INR": "₹",
    "BRL": "R$",
    "CAD": "C$",
    "AUD": "A$",
}
_CURRENCY_ALIASES = {
    "usd": "USD",
    "$": "USD",
    "us$": "USD",
    "dollar": "USD",
    "dollars": "USD",
    "rub": "RUB",
    "rur": "RUB",
    "₽": "RUB",
    "руб": "RUB",
    "руб.": "RUB",
    "eur": "EUR",
    "€": "EUR",
    "gbp": "GBP",
    "£": "GBP",
    "cny": "CNY",
    "rmb": "CNY",
    "¥": "CNY",
    "jpy": "JPY",
    "yen": "JPY",
    "kzt": "KZT",
    "₸": "KZT",
    "uah": "UAH",
    "₴": "UAH",
    "try": "TRY",
    "₺": "TRY",
    "inr": "INR",
    "₹": "INR",
    "brl": "BRL",
    "r$": "BRL",
}
_CURRENCY_CODES = (
    "usd",
    "rub",
    "eur",
    "gbp",
    "cny",
    "jpy",
    "kzt",
    "uah",
    "byn",
    "try",
    "inr",
    "brl",
)

# Exact prices are used when the gateway exposes them; otherwise these
# public list prices give the user a useful estimate (marked with "~").
_PRICE_FALLBACK: tuple[tuple[tuple[str, ...], float], ...] = (
    (("flux-2-pro",), 0.05),
    (("flux-1.1-pro", "flux-1-1-pro"), 0.04),
    (("schnell",), 0.003),
    (("flux-2",), 0.05),
    (("flux-pro",), 0.04),
    (("flux",), 0.03),
    (("dall-e-3", "dall-e"), 0.04),
    (("gpt-image",), 0.04),
    (("imagen",), 0.03),
    (("kling",), 0.25),
    (("sora", "veo"), 0.45),
    (("wan", "luma"), 0.10),
)
_PRICE_FALLBACK_PATTERNS: tuple[tuple[tuple[re.Pattern[str], ...], float], ...] = tuple(
    (tuple(_phrase_pattern(token) for token in tokens), value)
    for tokens, value in _PRICE_FALLBACK
)


def quality_tier(model_id: str, name: str = "", family: str = "") -> str:
    """Return the Russian quality tier shown next to the model name."""
    haystack = f"{model_id} {name} {family}".replace("_", "-")
    for label, patterns in _QUALITY_PATTERNS:
        if any(pattern.search(haystack) for pattern in patterns):
            return label
    return QUALITY_BASIC


def _normalize_price_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")


def _is_price_container(key: str) -> bool:
    return (
        "pric" in key
        or key in {"cost", "costs", "billing", "rate", "rates", "fee", "fees"}
    )


_PRICE_AMBIGUOUS_KEYS = {
    "image",
    "images",
    "video",
    "videos",
    "prompt",
    "completion",
    "input",
    "output",
    "request",
    "requests",
    "second",
    "seconds",
    "generation",
}


def _is_explicit_price_leaf(key: str) -> bool:
    """True for keys whose value is a price even outside a pricing block."""
    return (
        key in (_PRICE_IMAGE_KEYS | _PRICE_SECOND_KEYS | _PRICE_GENERIC_KEYS)
        and key not in _PRICE_AMBIGUOUS_KEYS
    ) or "price" in key or key.endswith("_cost") or key.startswith("cost_")


def _is_skipped_price_key(key: str) -> bool:
    """Per-token / per-million values can never describe an image or a clip."""
    if key in {"currency"}:
        return True
    if key in _PRICE_TOKEN_KEYS:
        return True
    return any(fragment in key for fragment in _PRICE_SKIP_FRAGMENTS)


def _normalize_currency(value: Any) -> str:
    text = str(value).strip().lower()
    if not text:
        return ""
    if text in _CURRENCY_ALIASES:
        return _CURRENCY_ALIASES[text]
    if len(text) == 3 and text.isalpha():
        return text.upper()
    return ""


def _currency_from_key(key: str) -> str:
    for code in _CURRENCY_CODES:
        if key == code or key.endswith("_" + code):
            return code.upper()
    return ""


_UNIT_HINT_KEYS = {"unit", "unitparam", "unit_param", "billing_unit", "price_unit"}


def _normalize_unit_hint(value: str) -> str:
    """Map provider unit wording to ``second`` / ``generation`` / ``""``."""
    text = str(value or "").strip().lower()
    if not text:
        return ""
    if any(token in text for token in ("second", "sec", "duration")):
        return "second"
    if any(
        token in text
        for token in ("image", "generation", "request", "call", "item", "piece")
    ):
        return "generation"
    return ""


def _parse_price_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip().lower().replace(",", ".")
        if not text:
            return None
        if text in {"free", "free_tier", "бесплатно"}:
            return 0.0
        match = _PRICE_NUMBER_RE.search(text)
        if not match:
            return None
        try:
            number = float(match.group(0).replace(",", "."))
        except ValueError:
            return None
        if "cent" in text or "¢" in text:
            number /= 100.0
    else:
        return None
    if not math.isfinite(number) or number < 0 or number > 100000:
        return None
    return number


def _price_candidates(
    item: dict[str, Any],
) -> tuple[list[tuple[tuple[str, ...], Any, str]], dict[str, Any]]:
    """Collect ``(path, value, currency)`` pairs plus the detected currency.

    The payload may expose prices in several currencies and units; the actual
    choice is made later by :func:`_extract_price_info`.
    """
    found: list[tuple[tuple[str, ...], Any, str]] = []
    seen: set[tuple[tuple[str, ...], str]] = set()
    state: dict[str, Any] = {"currency": "", "token_positive": False, "unit": ""}

    def add(path: tuple[str, ...], value: Any, currency: str) -> None:
        marker = (path, repr(value))
        if marker in seen:
            return
        seen.add(marker)
        found.append((path, value, currency))

    def visit(
        node: Any,
        path: tuple[str, ...] = (),
        inside_pricing: bool = False,
        depth: int = 0,
    ) -> None:
        if depth > 12:
            return
        if isinstance(node, dict):
            for key, value in node.items():
                norm = _normalize_price_key(key)
                if norm == "currency" and isinstance(value, str):
                    code = _normalize_currency(value)
                    if code and not state["currency"]:
                        state["currency"] = code
                elif norm in _UNIT_HINT_KEYS and isinstance(value, str):
                    hint = _normalize_unit_hint(value)
                    if hint and not state["unit"]:
                        state["unit"] = hint
            for key, value in node.items():
                norm = _normalize_price_key(key)
                if norm in _PRICE_TIER_KEYS and isinstance(value, list):
                    # Tiered tariffs list one price per resolution/duration
                    # preset; the row shows the cheapest one ("from ...").
                    for tier in value[:12]:
                        if not isinstance(tier, dict):
                            continue
                        unit_hint = _normalize_unit_hint(
                            str(tier.get("unitParam") or tier.get("unit_param") or "")
                        )
                        if unit_hint and not state["unit"]:
                            state["unit"] = unit_hint
                        for tier_key, tier_value in tier.items():
                            tier_norm = _normalize_price_key(tier_key)
                            if _is_skipped_price_key(tier_norm):
                                continue
                            if isinstance(tier_value, bool) or not isinstance(
                                tier_value, (int, float, str)
                            ):
                                continue
                            if not _is_explicit_price_leaf(tier_norm):
                                continue
                            currency = _currency_from_key(tier_norm) or state["currency"]
                            add(path + ("tier", tier_norm), tier_value, currency)
                    continue
                child_path = path + (norm,)
                child_inside = inside_pricing or _is_price_container(norm)
                if isinstance(value, (dict, list)):
                    visit(value, child_path, child_inside, depth + 1)
                    continue
                if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                    continue
                if _is_skipped_price_key(norm):
                    if child_inside or _is_explicit_price_leaf(norm):
                        number = _parse_price_number(value)
                        if number is not None and number > 0:
                            state["token_positive"] = True
                    continue
                # Bare "image"/"video"/"prompt" keys are too ambiguous outside
                # a pricing block (they may be dimensions or modalities).
                if not (child_inside or _is_explicit_price_leaf(norm)):
                    continue
                currency = _currency_from_key(norm) or state["currency"]
                add(child_path, value, currency)
        elif isinstance(node, list):
            for value in node[:12]:
                visit(value, path, inside_pricing, depth + 1)

    visit(item)
    return found, state


def _price_priority(path: tuple[str, ...], value: float, category: str) -> int:
    key = path[-1] if path else ""
    full = "_".join(path)
    is_second = "second" in full or "per_sec" in full
    is_image = any(
        token in full for token in ("per_image", "image", "generation", "request")
    )
    if category == "video":
        if is_second:
            return 0
        if is_image:
            return 3
    else:
        if is_image:
            return 0
        if is_second:
            return 3
    if "tier" in path:
        return 1
    if key in _PRICE_GENERIC_KEYS or "price" in key or "cost" in key:
        return 1
    return 4


def _unit_for_path(path: tuple[str, ...]) -> str:
    full = "_".join(path)
    if "second" in full or "per_sec" in full:
        return "second"
    return "generation"


def _extract_price_info(
    item: dict[str, Any], category: str
) -> tuple[float, str, str] | None:
    candidates, state = _price_candidates(item)
    parsed: list[tuple[int, int, float, str, str]] = []
    for path, raw, currency in candidates:
        value = _parse_price_number(raw)
        if value is None:
            continue
        priority = _price_priority(path, value, category)
        unit = _unit_for_path(path)
        parsed.append(
            (priority, 0 if value > 0 else 1, value, currency or state["currency"], unit)
        )
    if not parsed:
        return None
    parsed.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    priority, _, value, currency, unit = parsed[0]
    if unit == "generation" and state.get("unit") == "second":
        unit = "second"
    if value <= 0 and state["token_positive"]:
        # A real per-token price exists, so a zero "request"/"image" field must
        # not be mistaken for a free tier.
        return None
    return value, (currency or "USD"), unit


def _format_price(value: float, approximate: bool = False, currency: str = "USD") -> str:
    if value <= 0:
        return "Бесплатно"
    currency = (currency or "USD").upper()
    symbol = _CURRENCY_SYMBOLS.get(currency, "")
    if value < 0.001 and currency == "USD":
        number = "0.001"
        lead = "<"
    else:
        decimals = 3 if value < 0.1 else 2
        number = f"{value:.{decimals}f}".rstrip("0").rstrip(".")
        if "." not in number:
            number += ".00"
        elif len(number.split(".")[1]) == 1:
            number += "0"
        lead = ""
    if symbol:
        body = f"{lead}{symbol}{number}"
    else:
        body = f"{lead}{number} {currency}"
    return f"~{body}" if approximate else body


def _fallback_price(model_id: str, name: str, family: str) -> float | None:
    haystack = f"{model_id} {name} {family}".replace("_", "-")
    for patterns, value in _PRICE_FALLBACK_PATTERNS:
        if any(pattern.search(haystack) for pattern in patterns):
            return value
    return None


def _looks_free(model_id: str, name: str) -> bool:
    return bool(re.search(r"(?i)(?::free\b|\bfree\b)", f"{model_id} {name}"))


def price_details_for(
    model_id: str,
    name: str = "",
    family: str = "",
    category: str = "",
    raw: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    """Return ``(label, currency, unit)`` for the model price.

    The label keeps the short row format (``₽8.86``, ``$0.04``), while the
    currency and unit let the tooltip explain what the number refers to.
    """
    if isinstance(raw, dict) and raw:
        info = _extract_price_info(raw, category)
        if info is not None:
            value, currency, unit = info
            return _format_price(value, currency=currency), currency, unit
    if _looks_free(model_id, name):
        return "Бесплатно", "USD", ""
    fallback = _fallback_price(model_id, name, family)
    if fallback is not None:
        return _format_price(fallback, approximate=True, currency="USD"), "USD", ""
    return "По тарифу API", "", ""


def price_label_for(
    model_id: str,
    name: str = "",
    family: str = "",
    category: str = "",
    raw: dict[str, Any] | None = None,
) -> str:
    """Return a short price label: exact when known, otherwise ``~$0.05``."""
    return price_details_for(model_id, name, family, category, raw)[0]


def _classify(item: dict[str, Any], model_id: str) -> str:
    name = _as_text(item.get("name") or item.get("title") or "")
    description = _as_text(item.get("description") or item.get("summary") or "")
    type_text = " ".join(
        _as_text(item.get(key))
        for key in ("type", "category", "task", "model_type", "output_type", "pipeline_tag")
    )
    methods = " ".join(_as_text(item.get("supportedGenerationMethods") or item.get("supported_generation_methods")))

    output_modalities = _extract_modalities(item, output=True)
    input_modalities = _extract_modalities(item, output=False)
    # The architecture field often lists *input* media, so only its declared
    # outputs are allowed to influence keyword matching.
    haystack = (
        f"{model_id} {name} {description} {type_text} {methods} "
        f"{' '.join(sorted(output_modalities))}"
    )

    # An explicit "type" field (Polza, fal, Replicate) is the most reliable hint:
    # gateways mark chat models that merely *accept* images as "chat".
    declared = _as_text(item.get("type")).strip().lower()
    if declared:
        if declared in {"image", "images", "image-generation", "text-to-image"}:
            return "image"
        if declared in {"video", "videos", "video-generation", "text-to-video"}:
            return "video"
        if declared in {"chat", "text", "completion", "language", "llm"}:
            if "image" in output_modalities and "text" not in output_modalities:
                return "image"
            if "video" in output_modalities and "text" not in output_modalities:
                return "video"
            return "text"
        if declared in {
            "audio",
            "speech",
            "tts",
            "music",
            "embedding",
            "embeddings",
            "rerank",
            "3d",
        }:
            return "unknown"

    if "video" in output_modalities:
        return "video"
    if "image" in output_modalities:
        return "image"
    if "text" in output_modalities:
        return "text"
    if re.search(r"(?i)\b(image|t2i|text-to-image|inpaint|img2img)\b", type_text):
        return "image"
    if re.search(r"(?i)\b(video|t2v|i2v|text-to-video|image-to-video)\b", type_text):
        return "video"
    if re.search(r"(?i)\b(chat|completion|language|llm|text)\b", type_text):
        return "text"
    if "predictLongRunning" in methods:
        return "video"
    if VIDEO_RE.search(haystack):
        return "video"
    if IMAGE_RE.search(haystack):
        return "image"
    if "generateContent" in methods or "chat" in haystack.lower() or TEXT_RE.search(haystack):
        return "text"
    if "image" in input_modalities and "video" in output_modalities:
        return "video"
    return "unknown"


def _clean_ratio(value: Any) -> str:
    text = str(value).strip().replace("x", ":").replace("×", ":").replace(" ", "")
    match = re.search(r"(\d{1,2}):(\d{1,2})", text)
    if match:
        left, right = int(match.group(1)), int(match.group(2))
        if 1 <= left <= 32 and 1 <= right <= 32:
            return f"{left}:{right}"
    return ""


def _extract_ratios(item: dict[str, Any]) -> list[str]:
    raw_values = _collect_deep_lists(
        item,
        lambda key: "aspect" in key and ("ratio" in key or "ratios" in key or key.endswith("aspect")),
    )
    values = []
    for raw in raw_values:
        ratio = _clean_ratio(raw)
        if ratio and ratio not in values:
            values.append(ratio)
    return values


def _extract_durations(item: dict[str, Any]) -> list[int]:
    raw_values = _collect_deep_lists(
        item,
        lambda key: key in {"duration", "durations", "duration_seconds", "duration_sec", "seconds"}
        or "duration" in key,
    )
    values: list[int] = []
    for raw in raw_values:
        if isinstance(raw, dict):
            continue
        try:
            number = int(float(str(raw).lower().replace("s", "").replace("sec", "").strip()))
        except (TypeError, ValueError):
            continue
        if 1 <= number <= 120 and number not in values:
            values.append(number)
    return sorted(values)


def _extract_resolutions(item: dict[str, Any]) -> list[str]:
    raw_values = _collect_deep_lists(
        item,
        lambda key: "resolution" in key or key in {"quality", "output_resolution"},
    )
    values: list[str] = []
    for raw in raw_values:
        text = str(raw).strip()
        match = re.search(r"(?i)(\d{3,4}p|\d+k)", text)
        if not match:
            continue
        value = match.group(1)
        value = "4K" if value.lower() == "4k" else value.lower()
        if value not in values:
            values.append(value)
    values.sort(key=lambda value: int(re.sub(r"\D", "", value) or 0))
    return values


def _extract_fps(item: dict[str, Any]) -> list[int]:
    raw_values = _collect_deep_lists(
        item, lambda key: key in {"fps", "frame_rate", "framerate", "frame_rates"}
    )
    values: list[int] = []
    for raw in raw_values:
        try:
            number = int(float(str(raw).strip()))
        except (TypeError, ValueError):
            continue
        if 1 <= number <= 240 and number not in values:
            values.append(number)
    return sorted(values)


def _build_parameters(item: dict[str, Any], category: str, engine: str, haystack: str) -> list[ParamSpec]:
    if category not in {"image", "video"}:
        return []
    specs: list[ParamSpec] = []
    ratios = _extract_ratios(item)
    if category == "image":
        default_ratios = ["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3"]
    else:
        default_ratios = ["16:9", "9:16", "1:1", "21:9"]
    if not ratios:
        ratios = default_ratios
    specs.append(
        ParamSpec(
            name="aspect_ratio",
            label=tr("Соотношение сторон"),
            kind="choice",
            default="16:9" if category == "video" and "16:9" in ratios else ratios[0],
            choices=ratios,
            hint=tr("Пропорции итогового кадра."),
        )
    )

    if category == "video":
        durations = _extract_durations(item)
        if not durations:
            durations = [4, 5, 8, 10]
        specs.append(
            ParamSpec(
                name="duration",
                label=tr("Длительность"),
                kind="choice",
                default=5 if 5 in durations else durations[0],
                choices=durations,
                suffix=tr("с"),
                hint=tr("Длительность ролика, если это поддерживает модель."),
            )
        )
        resolutions = _extract_resolutions(item)
        if not resolutions:
            resolutions = ["720p", "1080p"]
            if re.search(r"(?i)(pro|ultra|4k|cinematic)", haystack):
                resolutions.append("4K")
        specs.append(
            ParamSpec(
                name="resolution",
                label=tr("Разрешение"),
                kind="choice",
                default=resolutions[-1] if resolutions else "1080p",
                choices=resolutions,
                hint=tr("Итоговое разрешение видео."),
            )
        )
        fps_values = _extract_fps(item)
        if not fps_values:
            fps_values = [24, 30, 60]
        specs.append(
            ParamSpec(
                name="fps",
                label=tr("Кадров в секунду"),
                kind="choice",
                default=24 if 24 in fps_values else fps_values[0],
                choices=fps_values,
                suffix="fps",
            )
        )

    supports_seed = (
        engine in {"fal", "replicate", "bfl", "google", "generic_video", "openai_compatible"}
        or _deep_has_key(item, {"seed", "seeds", "random_seed"})
    )
    if supports_seed:
        specs.append(
            ParamSpec(
                name="seed",
                label="Seed",
                kind="seed",
                default=0,
                hint=tr("0 — выбрать случайное значение при запуске."),
            )
        )

    supports_steps = (
        engine in {"fal", "replicate", "bfl"}
        and category == "image"
        and "schnell" not in haystack.lower()
    ) or _deep_has_key(item, {"steps", "num_inference_steps", "num_steps"})
    if supports_steps and category == "image":
        specs.append(
            ParamSpec(
                name="steps",
                label=tr("Шаги генерации"),
                kind="int",
                default=28,
                minimum=4,
                maximum=60,
                step=1,
                hint=tr("Больше шагов — детальнее, но медленнее."),
            )
        )
    supports_guidance = (
        engine in {"fal", "replicate", "bfl"} and category == "image"
    ) or _deep_has_key(item, {"guidance", "guidance_scale", "cfg_scale", "cfg"})
    if supports_guidance and category == "image":
        specs.append(
            ParamSpec(
                name="guidance",
                label="Guidance / CFG",
                kind="float",
                default=3.5,
                minimum=0.0,
                maximum=20.0,
                step=0.1,
                hint=tr("Насколько строго модель следует промпту."),
            )
        )

    if category == "video" and (
        engine in {"fal", "replicate", "generic_video"}
        or _deep_has_key(item, {"motion_bucket_id", "motion_strength", "motion"})
    ):
        specs.append(
            ParamSpec(
                name="motion_strength",
                label=tr("Интенсивность движения"),
                kind="float",
                default=0.5,
                minimum=0.0,
                maximum=1.0,
                step=0.05,
                hint=tr("0 — статичная сцена, 1 — максимальная динамика."),
            )
        )

    if category == "image" and engine == "openai":
        lower = haystack.lower()
        if "gpt-image" in lower:
            specs.append(
                ParamSpec(
                    name="quality",
                    label=tr("Качество"),
                    kind="choice",
                    default="high",
                    choices=["low", "medium", "high"],
                    hint=tr("Скорость против детализации."),
                )
            )
        elif "dall-e" in lower or "dalle" in lower:
            specs.append(
                ParamSpec(
                    name="quality",
                    label=tr("Качество"),
                    kind="choice",
                    default="standard",
                    choices=["standard", "hd"],
                    hint=tr("HD доступно для DALL·E 3."),
                )
            )
    return specs


def _has_any(haystack: str, words: Iterable[str]) -> bool:
    lower = haystack.lower()
    return any(word in lower for word in words)


def _infer_capabilities(
    item: dict[str, Any], model_id: str, name: str, description: str, category: str, engine: str
) -> tuple[bool, bool, bool]:
    haystack = f"{model_id} {name} {description} {_as_text(item.get('architecture'))}"
    input_modalities = _extract_modalities(item, output=False)
    output_modalities = _extract_modalities(item, output=True)
    supports_negative = (
        _deep_has_key(item, {"negative_prompt", "negativeprompt", "negative"})
        or _has_any(haystack, ("negative prompt", "negative_prompt", "cfg_scale", "guidance"))
        or engine in {"fal", "replicate", "bfl"}
    ) and engine not in {"openai", "openrouter"}

    if category == "image":
        supports_reference = (
            "image" in input_modalities
            or _has_any(
                haystack,
                (
                    "image edit",
                    "image-to-image",
                    "img2img",
                    "inpaint",
                    "kontext",
                    "reference",
                    "redux",
                    "edit",
                ),
            )
            or engine in {"fal", "replicate", "bfl"}
        )
        return supports_reference, False, supports_negative

    if category == "video":
        supports_reference = (
            "image" in input_modalities
            or _has_any(
                haystack,
                (
                    "image-to-video",
                    "image to video",
                    "i2v",
                    "start image",
                    "first frame",
                    "keyframe",
                    "animate",
                ),
            )
            or engine in {"fal", "replicate", "google", "generic_video"}
        )
        supports_last_frame = _has_any(
            haystack,
            (
                "last frame",
                "last_frame",
                "first-last",
                "first last",
                "start_end",
                "start-end",
                "flf",
                "end frame",
                "keyframes",
            ),
        )
        if not supports_last_frame and re.search(r"(?i)\b(veo|kling|luma|wan)\b", haystack):
            supports_last_frame = True
        return supports_reference, supports_last_frame, supports_negative
    return False, False, False


def _engine_for(provider: str, category: str) -> str:
    provider = normalize_provider_name(provider)
    if provider == "openrouter":
        return "openrouter"
    if provider == "fal":
        return "fal"
    if provider == "replicate":
        return "replicate"
    if provider == "bfl":
        return "bfl"
    if provider == "google":
        return "google"
    if provider == "openai":
        return "openai"
    if provider == "opencode":
        return "openai_compatible"
    if category == "video":
        return "generic_video"
    return "openai_compatible"


def _tags_for(category: str, family: str, haystack: str, created: int) -> list[str]:
    tags: list[str] = []
    if family:
        tags.append(family.upper() if family in {"FLUX"} else family)
    if category == "image" and re.search(r"(?i)(photoreal|photorealistic|realistic|portrait|cinematic)", haystack):
        tags.append("Photoreal")
    if re.search(r"(?i)(fast|schnell|turbo|flash|lightning|realtime|real-time)", haystack):
        tags.append("Fast")
    if category == "video":
        if re.search(r"(?i)(i2v|image-to-video|image to video|start image|keyframe)", haystack):
            tags.append("Image→Video")
        if re.search(r"(?i)(cinematic|film|movie)", haystack):
            tags.append("Cinematic")
    now = int(time.time())
    if created and created > now - 180 * 86400:
        tags.append("New")
    if not tags:
        tags.append(category.title())
    return list(dict.fromkeys(tags))[:6]


def build_model_info(
    item: dict[str, Any],
    provider: str,
    fallback_id: str = "",
    configured: bool = False,
) -> ModelInfo | None:
    model_id = _extract_model_id(item) or fallback_id
    if not model_id:
        return None
    if model_id.startswith("models/"):
        model_id = model_id[len("models/") :]
    raw_name = item.get("name") or item.get("title") or item.get("display_name") or ""
    name = str(raw_name).strip() if raw_name else _pretty_name(model_id)
    if name.startswith("models/"):
        name = name[len("models/") :]
    description = _as_text(item.get("description") or item.get("summary") or "")
    category = _classify(item, model_id)
    engine = _engine_for(provider, category)
    family = _family_for(model_id, name, description, category)
    created = _parse_created(
        item.get("created") or item.get("created_at") or item.get("createdAt") or item.get("released")
    )
    haystack = f"{model_id} {name} {description}"
    parameters = _build_parameters(item, category, engine, haystack)
    supports_reference, supports_last_frame, supports_negative = _infer_capabilities(
        item, model_id, name, description, category, engine
    )
    tags = _tags_for(category, family, haystack, created)
    quality = quality_tier(model_id, name, family)
    price, price_currency, price_unit = price_details_for(
        model_id, name, family, category, item
    )
    result = dict(item)
    if configured:
        result["_configured_in_opencode"] = True
    return ModelInfo(
        id=model_id,
        name=name,
        category=category,
        provider=provider,
        description=description[:1200],
        tags=tags,
        created=created,
        engine=engine,
        family=family,
        parameters=parameters,
        supports_reference=supports_reference,
        supports_last_frame=supports_last_frame,
        supports_negative=supports_negative,
        quality=quality,
        price=price,
        price_currency=price_currency,
        price_unit=price_unit,
        raw=result,
    )


def best_text_model(models: Iterable[ModelInfo]) -> ModelInfo | None:
    candidates = [model for model in models if model.category == "text"]
    if not candidates:
        return None

    def score(model: ModelInfo) -> float:
        text = f"{model.id} {model.name}".lower()
        value = 0.0
        for token, weight in (
            ("free", 30),
            ("mini", 20),
            ("flash", 18),
            ("haiku", 16),
            ("turbo", 12),
            ("gpt-4o", 10),
            ("claude", 9),
            ("gemini", 9),
            ("qwen", 7),
            ("deepseek", 6),
            ("instruct", 4),
        ):
            if token in text:
                value += weight
        if model.created:
            value += min(10, max(0, (model.created - 1700000000) / 20000000))
        return value

    return max(candidates, key=score)


# ----------------------------------------------------------------------
# HTTP helpers
# ----------------------------------------------------------------------


def auth_headers(credential: Credential) -> dict[str, str]:
    style = credential.auth_style or "bearer"
    if style == "fal":
        return {"Authorization": f"Key {credential.key}"}
    if style == "bfl":
        return {"x-key": credential.key}
    if style == "google":
        return {"x-goog-api-key": credential.key}
    return {"Authorization": f"Bearer {credential.key}"}


def model_endpoints(credential: Credential) -> list[str]:
    provider = normalize_provider_name(credential.provider)
    base = credential.base_url.rstrip("/")
    candidates: list[str] = []
    if not base:
        return candidates
    if provider == "google":
        candidates.append(f"{base}/models?pageSize=1000")
        return candidates
    if provider == "fal":
        candidates.extend(
            [
                "https://api.fal.ai/v1/models",
                f"{base}/models",
            ]
        )
    elif provider == "replicate":
        candidates.append(f"{base}/models")
    elif provider == "bfl":
        candidates.append(f"{base}/models")
    else:
        candidates.append(f"{base}/models")
        parsed = urlparse(base)
        root = f"{parsed.scheme}://{parsed.netloc}"
        if not base.rstrip("/").endswith("/v1"):
            candidates.append(f"{root}/v1/models")
        if provider == "openrouter":
            candidates.append("https://openrouter.ai/api/v1/models")
    deduped: list[str] = []
    for endpoint in candidates:
        if endpoint and endpoint not in deduped:
            deduped.append(endpoint)
    return deduped


def _error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                message = error.get("message") or error.get("detail") or error.get("code")
                if message:
                    return str(message)[:700]
            if isinstance(error, str):
                return error[:700]
            if payload.get("message"):
                return str(payload["message"])[:700]
            if payload.get("detail"):
                return str(payload["detail"])[:700]
    except Exception:
        pass
    text = response.text.strip().replace("\n", " ")
    return text[:700] if text else response.reason_phrase


def _raw_to_json(payload: Any) -> Any:
    try:
        json.dumps(payload)
        return payload
    except (TypeError, ValueError):
        return json.loads(json.dumps(payload, default=str))


# ----------------------------------------------------------------------
# Discovery engine
# ----------------------------------------------------------------------


ProgressCallback = Callable[[str, int], None]


class ModelDiscovery:
    def __init__(self, timeout: float = 45.0) -> None:
        self.timeout = timeout

    async def discover(
        self,
        credential: Credential,
        progress: ProgressCallback | None = None,
    ) -> DiscoveryResult:
        errors: list[str] = []
        warnings: list[str] = []
        endpoint_used = ""
        payloads: list[Any] = []
        found_items: list[tuple[dict[str, Any], tuple[str, ...]]] = []

        headers = {
            "Accept": "application/json",
            "User-Agent": "AetherForgeStudio/1.2 (cross-platform)",
            **auth_headers(credential),
        }
        if normalize_provider_name(credential.provider) == "openrouter":
            headers["HTTP-Referer"] = "https://aetherforge.app"
            headers["X-Title"] = "AetherForge Studio"

        endpoints = model_endpoints(credential)
        if not endpoints:
            errors.append("Base URL не найден. Укажите шлюз вручную в перехватчике.")
            return self._fallback(credential, errors, warnings, payloads)

        timeout = httpx.Timeout(self.timeout, connect=15.0, read=self.timeout, write=30.0)
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=True, headers=headers
        ) as client:
            for endpoint in endpoints:
                if progress:
                    progress(tr("Запрос каталога: {}").format(endpoint), 12)
                try:
                    response = await client.get(endpoint)
                except httpx.HTTPError as exc:
                    errors.append(f"{endpoint}: {type(exc).__name__}: {exc}")
                    continue
                if response.status_code in {401, 403}:
                    errors.append(
                        f"{endpoint}: HTTP {response.status_code} — ключ отклонён. {_error_message(response)}"
                    )
                    break
                if response.status_code in {404, 405}:
                    errors.append(f"{endpoint}: HTTP {response.status_code} — каталог не найден.")
                    continue
                if response.status_code >= 400:
                    errors.append(
                        f"{endpoint}: HTTP {response.status_code} — {_error_message(response)}"
                    )
                    continue
                try:
                    payload = response.json()
                except (json.JSONDecodeError, ValueError):
                    errors.append(f"{endpoint}: ответ не является JSON.")
                    continue

                pages = [payload]
                next_url = _find_next_url(payload, endpoint)
                page_number = 0
                while next_url and page_number < 5:
                    page_number += 1
                    if progress:
                        progress(
                            tr("Загрузка следующей страницы моделей ({})").format(
                                page_number + 1
                            ),
                            20,
                        )
                    try:
                        page_response = await client.get(next_url)
                        if page_response.status_code >= 400:
                            break
                        page_payload = page_response.json()
                    except (httpx.HTTPError, ValueError):
                        break
                    pages.append(page_payload)
                    next_url = _find_next_url(page_payload, next_url)

                combined = pages[0] if len(pages) == 1 else {"pages": pages}
                items = []
                for page in pages:
                    items.extend(_extract_model_items(page))
                if not items:
                    errors.append(f"{endpoint}: JSON получен, но список моделей не распознан.")
                    continue
                payloads = pages
                found_items = items
                endpoint_used = endpoint
                break

        if not found_items:
            if progress:
                progress(
                    tr(
                        "API-каталог недоступен, пробуем модели из конфигурации OpenCode…"
                    ),
                    55,
                )
            return self._fallback(credential, errors, warnings, payloads)

        if progress:
            progress(
                tr("Найдено записей: {}. Классификация…").format(len(found_items)),
                62,
            )
        models: dict[str, ModelInfo] = {}
        for item, _path in found_items:
            model = build_model_info(item, credential.provider)
            if model is None:
                continue
            previous = models.get(model.id)
            if previous is None or len(json.dumps(model.raw, default=str)) > len(
                json.dumps(previous.raw, default=str)
            ):
                models[model.id] = model

        configured_added = 0
        for configured_id in credential.configured_models:
            if configured_id in models:
                continue
            model = build_model_info(
                {"id": configured_id, "name": _pretty_name(configured_id), "description": "Модель из конфигурации OpenCode"},
                credential.provider,
                fallback_id=configured_id,
                configured=True,
            )
            if model:
                models[model.id] = model
                configured_added += 1

        if configured_added:
            warnings.append(
                f"Из конфигурации OpenCode добавлено моделей без описания API: {configured_added}."
            )

        result_models = sorted(
            models.values(),
            key=lambda item: (
                {"image": 0, "video": 1, "text": 2, "unknown": 3}.get(item.category, 4),
                item.name.lower(),
                item.id,
            ),
        )
        if progress:
            progress(tr("Модели загружены"), 80)
        return DiscoveryResult(
            credential_id=credential.id,
            credential_label=credential.display_name,
            models=result_models,
            raw_models=[item.to_dict(include_raw=True) for item in result_models],
            endpoint=endpoint_used,
            errors=errors,
            warnings=warnings,
            source="api",
            total_raw=len(found_items),
        )

    def _fallback(
        self,
        credential: Credential,
        errors: list[str],
        warnings: list[str],
        payloads: list[Any],
    ) -> DiscoveryResult:
        models: list[ModelInfo] = []
        for configured_id in credential.configured_models:
            model = build_model_info(
                {
                    "id": configured_id,
                    "name": _pretty_name(configured_id),
                    "description": "Модель объявлена в конфигурации OpenCode",
                },
                credential.provider,
                fallback_id=configured_id,
                configured=True,
            )
            if model:
                models.append(model)
        if models:
            warnings.append(
                "API не вернул каталог. Показаны модели, объявленные в конфигурации. "
                "Часть возможностей определена эвристически."
            )
            source = "config"
        else:
            source = "error"
        return DiscoveryResult(
            credential_id=credential.id,
            credential_label=credential.display_name,
            models=sorted(
                models,
                key=lambda item: (
                    {"image": 0, "video": 1, "text": 2, "unknown": 3}.get(item.category, 4),
                    item.name.lower(),
                ),
            ),
            raw_models=[item.to_dict(include_raw=True) for item in models],
            errors=errors,
            warnings=warnings,
            source=source,
            total_raw=len(models),
        )


async def ping_endpoint(credential: Credential, timeout: float = 20.0) -> dict[str, Any]:
    """Simple authenticated connectivity test used by the harvester page."""
    endpoints = model_endpoints(credential)
    if not endpoints:
        return {
            "ok": False,
            "status": 0,
            "latency": 0.0,
            "endpoint": "",
            "message": "Base URL не задан.",
        }
    headers = {
        "Accept": "application/json",
        "User-Agent": "AetherForgeStudio/1.2 (cross-platform)",
        **auth_headers(credential),
    }
    started = time.perf_counter()
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(timeout, connect=10.0),
        follow_redirects=True,
        headers=headers,
    ) as client:
        last_message = ""
        for endpoint in endpoints:
            try:
                response = await client.get(endpoint)
            except httpx.HTTPError as exc:
                last_message = f"{type(exc).__name__}: {exc}"
                continue
            latency = (time.perf_counter() - started) * 1000
            if response.status_code < 400:
                return {
                    "ok": True,
                    "status": response.status_code,
                    "latency": latency,
                    "endpoint": endpoint,
                    "message": "Соединение установлено.",
                }
            last_message = f"HTTP {response.status_code}: {_error_message(response)}"
        return {
            "ok": False,
            "status": 0,
            "latency": (time.perf_counter() - started) * 1000,
            "endpoint": endpoints[0] if endpoints else "",
            "message": last_message or "Не удалось подключиться.",
        }
