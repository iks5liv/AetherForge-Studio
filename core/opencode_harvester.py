"""Zero-configuration credential and gateway harvester for AetherForge Studio.

The module finds API credentials that already exist on the machine:
OpenCode auth/config files, local project configuration, .env files and the
process environment.  Discovery covers the standard locations of every
supported operating system:

* Linux:   ``~/.config/opencode``, ``~/.local/share/opencode``, XDG paths
* macOS:   ``~/.config/opencode``, ``~/Library/Application Support/opencode``
* Windows: ``%APPDATA%\\opencode``, ``%LOCALAPPDATA%\\opencode``,
  ``~/.config/opencode``

It also reconstructs the endpoint (base URL) that belongs to every credential,
including custom proxies configured inside OpenCode.

No key is ever written to disk or logged by this module.  Only masked values
are exposed to the user interface.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

from . import platform_utils

try:
    import yaml  # type: ignore
except Exception:  # pragma: no cover - YAML is optional at runtime
    yaml = None


# ----------------------------------------------------------------------
# Provider knowledge (endpoints, aliases, defaults)
# ----------------------------------------------------------------------

PROVIDER_ALIASES = {
    "black-forest-labs": "bfl",
    "blackforestlabs": "bfl",
    "black_forest_labs": "bfl",
    "fal.ai": "fal",
    "fal-ai": "fal",
    "falai": "fal",
    "google-ai": "google",
    "googleai": "google",
    "google-gemini": "google",
    "gemini": "google",
    "vertex": "google",
    "vertex-ai": "google",
    "open-router": "openrouter",
    "open_router": "openrouter",
    "openai-compatible": "custom",
    "openai_compatible": "custom",
    "openai-compat": "custom",
    "open-ai": "openai",
    "replicate.com": "replicate",
    "opencode-zen": "opencode",
    "opencode-ai": "opencode",
    "opencode.ai": "opencode",
    "aihubmix": "aihubmix",
    "silicon-flow": "siliconflow",
    "silicon_flow": "siliconflow",
    "together-ai": "together",
    "fireworks-ai": "fireworks",
    "deep-infra": "deepinfra",
    "dash-scope": "dashscope",
    "alibaba-cloud": "dashscope",
    "lm-studio": "lmstudio",
    "ollama-local": "ollama",
    "polza.ai": "polza",
    "polza-ai": "polza",
}

DEFAULT_BASES: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "opencode": "https://opencode.ai/zen/v1",
    "fal": "https://fal.run",
    "replicate": "https://api.replicate.com/v1",
    "bfl": "https://api.bfl.ai/v1",
    "google": "https://generativelanguage.googleapis.com/v1beta",
    "anthropic": "https://api.anthropic.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "xai": "https://api.x.ai/v1",
    "together": "https://api.together.xyz/v1",
    "fireworks": "https://api.fireworks.ai/inference/v1",
    "siliconflow": "https://api.siliconflow.cn/v1",
    "aihubmix": "https://aihubmix.com/v1",
    "minimax": "https://api.minimax.chat/v1",
    "dashscope": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "cerebras": "https://api.cerebras.ai/v1",
    "cohere": "https://api.cohere.com/v1",
    "huggingface": "https://api-inference.huggingface.co",
    "deepinfra": "https://api.deepinfra.com/v1/openai",
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "ollama": "http://127.0.0.1:11434/v1",
    "lmstudio": "http://127.0.0.1:1234/v1",
    "polza": "https://polza.ai/api/v1",
}

HOST_PROVIDER_MAP = {
    "openrouter.ai": "openrouter",
    "api.openai.com": "openai",
    "opencode.ai": "opencode",
    "api.fal.ai": "fal",
    "queue.fal.run": "fal",
    "fal.run": "fal",
    "api.replicate.com": "replicate",
    "replicate.com": "replicate",
    "api.bfl.ai": "bfl",
    "generativelanguage.googleapis.com": "google",
    "api.anthropic.com": "anthropic",
    "api.groq.com": "groq",
    "api.mistral.ai": "mistral",
    "api.deepseek.com": "deepseek",
    "api.x.ai": "xai",
    "api.together.xyz": "together",
    "api.fireworks.ai": "fireworks",
    "api.siliconflow.cn": "siliconflow",
    "aihubmix.com": "aihubmix",
    "api.minimax.chat": "minimax",
    "dashscope.aliyuncs.com": "dashscope",
    "polza.ai": "polza",
    "localhost": "custom",
    "127.0.0.1": "custom",
}

AUTH_STYLES = {
    "fal": "fal",
    "bfl": "bfl",
    "google": "google",
    "replicate": "bearer",
    "openrouter": "bearer",
    "openai": "bearer",
}

KEY_PREFIX_PROVIDERS = (
    ("sk-or-", "openrouter"),
    ("or-", "openrouter"),
    ("bfl-", "bfl"),
    ("fal-", "fal"),
    ("r8_", "replicate"),
    ("AIza", "google"),
    ("gsk_", "groq"),
    ("xai-", "xai"),
    ("hf_", "huggingface"),
    ("nvapi-", "nvidia"),
    ("csk-", "cerebras"),
    ("pplx-", "perplexity"),
    ("pza", "polza"),
)

BASE_URL_KEYS = {
    "baseurl",
    "baseuri",
    "base",
    "apibase",
    "apiendpoint",
    "endpoint",
    "gateway",
    "gatewayurl",
    "host",
    "serverurl",
    "serviceurl",
    "url",
}

KEY_FIELD_NAMES = {
    "key",
    "apikey",
    "api-key",
    "api_key",
    "accesstoken",
    "access-token",
    "access_token",
    "authtoken",
    "auth-token",
    "auth_token",
    "token",
    "secret",
    "clientsecret",
    "client-secret",
    "client_secret",
    "authkey",
    "xapikey",
    "authorization",
    "bearertoken",
    "bearer-token",
}

PLACEHOLDER_MARKERS = (
    "your_",
    "your-",
    "your ",
    "example",
    "placeholder",
    "changeme",
    "change-me",
    "replace_me",
    "replace-me",
    "<",
    ">",
    "xxxx",
    "****",
    "redacted",
    "insert_",
    "insert-",
    "todo",
)

KEY_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bor-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bbfl-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bfal-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\br8_[A-Za-z0-9]{12,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bxai-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"),
    re.compile(
        r"(?i)(?:api[_-]?key|api[_-]?token|access[_-]?token|secret[_-]?key)"
        r"\s*[:=]\s*[\"']?([A-Za-z0-9_\-./+=]{20,})"
    ),
)

GENERIC_PROVIDER_TOKENS = {
    "provider",
    "providers",
    "options",
    "option",
    "models",
    "model",
    "auth",
    "api",
    "config",
    "configuration",
    "settings",
    "setting",
    "openai-compatible",
    "openai_compatible",
    "custom",
    "default",
    "vertex",
    "gateway",
    "client",
}

MODEL_CONTAINER_KEYS = {"models", "availablemodels", "modelcatalog", "model_list"}
SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "site-packages",
    "cache",
    "logs",
}
ALLOWED_SUFFIXES = {".json", ".jsonc", ".yaml", ".yml", ".toml", ".ini", ".conf"}
MAX_FILE_SIZE = 2 * 1024 * 1024
MAX_FILES = 350


# ----------------------------------------------------------------------
# Dataclasses
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class Credential:
    key: str = field(repr=False)
    base_url: str
    provider: str
    source: str
    label: str = ""
    env_var: str = ""
    auth_style: str = ""
    configured_models: tuple[str, ...] = ()
    priority: int = 50

    @property
    def id(self) -> str:
        digest = hashlib.sha1(
            f"{self.provider}|{self.base_url}|{self.key}".encode("utf-8", "ignore")
        ).hexdigest()[:16]
        return f"cred_{digest}"

    @property
    def masked_key(self) -> str:
        return mask_key(self.key)

    @property
    def display_name(self) -> str:
        name = self.label or self.provider
        return f"{name} · {self.masked_key}"

    @property
    def has_endpoint(self) -> bool:
        return bool(self.base_url.strip())

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider": self.provider,
            "base_url": self.base_url,
            "source": self.source,
            "label": self.label,
            "masked_key": self.masked_key,
            "env_var": self.env_var,
            "auth_style": self.auth_style,
            "configured_models": list(self.configured_models),
            "priority": self.priority,
        }


@dataclass
class FileScanReport:
    path: str
    source_type: str
    found_keys: int = 0
    parsed: bool = False
    error: str = ""
    size: int = 0

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "source_type": self.source_type,
            "found_keys": self.found_keys,
            "parsed": self.parsed,
            "error": self.error,
            "size": self.size,
        }


@dataclass
class HarvestResult:
    credentials: list[Credential]
    files: list[FileScanReport]
    scanned_dirs: list[str]
    errors: list[str]
    elapsed: float
    provider_bases: dict[str, str] = field(default_factory=dict)

    @property
    def sources_count(self) -> int:
        return sum(1 for item in self.files if item.found_keys)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "credentials": [item.to_public_dict() for item in self.credentials],
            "files": [item.to_public_dict() for item in self.files],
            "scanned_dirs": list(self.scanned_dirs),
            "errors": list(self.errors),
            "elapsed": self.elapsed,
            "provider_bases": dict(self.provider_bases),
        }


@dataclass
class ParsedFile:
    path: Path
    source_type: str
    kind: str
    data: Any
    text: str
    priority: int
    report: FileScanReport


# ----------------------------------------------------------------------
# Generic helpers
# ----------------------------------------------------------------------


def mask_key(key: str) -> str:
    """Return a safe display form without leaking the secret."""
    value = (key or "").strip()
    if not value:
        return "—"
    if len(value) <= 8:
        return f"{value[:2]}••••"
    prefix = ""
    for candidate in ("sk-or-", "sk-proj-", "sk-", "bfl-", "fal-", "r8_", "AIza", "gsk_", "xai-"):
        if value.startswith(candidate):
            prefix = candidate
            break
    suffix = value[-4:]
    if prefix:
        return f"{prefix}••••{suffix}"
    return f"{value[:3]}••••{suffix}"


def normalize_provider_name(value: str) -> str:
    raw = (value or "").strip().lower()
    if not raw:
        return ""
    normalized = re.sub(r"[\s_.]+", "-", raw)
    if normalized in PROVIDER_ALIASES:
        return PROVIDER_ALIASES[normalized]
    if normalized in DEFAULT_BASES:
        return normalized
    compact = normalized.replace("-", "")
    if compact in PROVIDER_ALIASES:
        return PROVIDER_ALIASES[compact]
    if compact in DEFAULT_BASES:
        return compact
    return normalized


def provider_from_url(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return ""
    if not host:
        return ""
    if host in HOST_PROVIDER_MAP:
        return HOST_PROVIDER_MAP[host]
    for known_host, provider in HOST_PROVIDER_MAP.items():
        if host.endswith("." + known_host):
            return provider
    if "openrouter" in host:
        return "openrouter"
    if "openai" in host:
        return "openai"
    if "fal" in host:
        return "fal"
    if "replicate" in host:
        return "replicate"
    if "bfl" in host or "blackforest" in host:
        return "bfl"
    if "googleapis" in host:
        return "google"
    if "opencode" in host:
        return "opencode"
    return ""


def provider_from_key(key: str) -> str:
    for prefix, provider in KEY_PREFIX_PROVIDERS:
        if key.startswith(prefix):
            return provider
    return ""


def normalize_base_url(url: str) -> str:
    value = (url or "").strip().strip("\"'")
    if not value:
        return ""
    if value.startswith("//"):
        value = "https:" + value
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", value):
        if value.startswith("localhost") or value.startswith("127.0.0.1"):
            value = "http://" + value
        else:
            value = "https://" + value
    value = value.replace("\\", "/")
    value = re.sub(r"/+$", "", value)
    value = re.sub(
        r"/(chat/completions|completions|images/generations|images/edits|"
        r"embeddings|models|predictions|videos/generations|video/generations|videos)$",
        "",
        value,
        flags=re.IGNORECASE,
    )
    return value.rstrip("/")


def default_base_for(provider: str) -> str:
    return DEFAULT_BASES.get(normalize_provider_name(provider), "")


def auth_style_for(provider: str) -> str:
    return AUTH_STYLES.get(normalize_provider_name(provider), "bearer")


def _resolve_env_placeholders(value: str) -> tuple[str, str]:
    """Resolve ``{env:VAR}``, ``${VAR}`` and ``%VAR%`` placeholders."""
    if not isinstance(value, str):
        return "", ""
    found_var = ""
    text = value.strip()

    def repl(match: re.Match[str]) -> str:
        nonlocal found_var
        name = next((group for group in match.groups() if group), "")
        if name:
            found_var = name
            return os.environ.get(name, "")
        return match.group(0)

    text = re.sub(r"\{env:([A-Za-z_][A-Za-z0-9_]*)\}", repl, text, flags=re.IGNORECASE)
    text = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", repl, text)
    text = re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%", repl, text)
    return text.strip(), found_var


def _looks_like_key(value: str, field_name: str = "") -> bool:
    if not value or len(value) < 12:
        return False
    lower = value.lower().strip()
    if any(marker in lower for marker in PLACEHOLDER_MARKERS):
        return False
    if lower in {"none", "null", "true", "false", "bearer", "authorization"}:
        return False
    if lower.startswith("bearer ") and len(value) > 20:
        return True
    if provider_from_key(value):
        return True
    if re.fullmatch(r"[A-Za-z0-9_\-./+=]{20,}", value):
        normalized_field = re.sub(r"[_\-]", "", field_name.lower())
        return normalized_field in {
            "key",
            "apikey",
            "token",
            "accesstoken",
            "authtoken",
            "secret",
            "clientsecret",
            "authkey",
            "xapikey",
            "authorization",
            "bearertoken",
        }
    return False


def _clean_key_value(value: str, field_name: str = "") -> str:
    text, _ = _resolve_env_placeholders(value)
    text = text.strip().strip("\"'")
    if text.lower().startswith("bearer "):
        text = text[7:].strip()
    if text.lower().startswith("key "):
        text = text[4:].strip()
    return text if _looks_like_key(text, field_name) else ""


def _is_key_field(name: str) -> bool:
    raw = (name or "").strip()
    return raw in KEY_FIELD_NAMES or raw.lower() in KEY_FIELD_NAMES


def _is_env_key_name(name: str) -> bool:
    upper = name.upper()
    if upper in {
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "OPENCODE_API_KEY",
        "FAL_KEY",
        "FAL_API_KEY",
        "REPLICATE_API_TOKEN",
        "BFL_API_KEY",
        "CUSTOM_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "XAI_API_KEY",
        "GROQ_API_KEY",
        "MISTRAL_API_KEY",
        "DEEPSEEK_API_KEY",
        "TOGETHER_API_KEY",
        "FIREWORKS_API_KEY",
        "SILICONFLOW_API_KEY",
        "AIHUBMIX_API_KEY",
        "MINIMAX_API_KEY",
        "DASHSCOPE_API_KEY",
    }:
        return True
    if upper.endswith(("_API_KEY", "_APIKEY", "_ACCESS_TOKEN", "_AUTH_TOKEN")):
        return True
    if upper.endswith(("_SECRET_KEY", "_CLIENT_SECRET")):
        return True
    return False


def _provider_from_env_name(name: str) -> str:
    var = name.upper()
    explicit = {
        "OPENAI_API_KEY": "openai",
        "OPENAI_BASE_URL": "openai",
        "OPENROUTER_API_KEY": "openrouter",
        "OPENROUTER_BASE_URL": "openrouter",
        "OPENCODE_API_KEY": "opencode",
        "OPENCODE_BASE_URL": "opencode",
        "FAL_KEY": "fal",
        "FAL_API_KEY": "fal",
        "FAL_BASE_URL": "fal",
        "REPLICATE_API_TOKEN": "replicate",
        "REPLICATE_BASE_URL": "replicate",
        "BFL_API_KEY": "bfl",
        "BFL_BASE_URL": "bfl",
        "GOOGLE_API_KEY": "google",
        "GEMINI_API_KEY": "google",
        "GOOGLE_BASE_URL": "google",
        "GEMINI_BASE_URL": "google",
        "XAI_API_KEY": "xai",
        "GROQ_API_KEY": "groq",
        "MISTRAL_API_KEY": "mistral",
        "DEEPSEEK_API_KEY": "deepseek",
        "TOGETHER_API_KEY": "together",
        "FIREWORKS_API_KEY": "fireworks",
        "SILICONFLOW_API_KEY": "siliconflow",
        "AIHUBMIX_API_KEY": "aihubmix",
        "MINIMAX_API_KEY": "minimax",
        "DASHSCOPE_API_KEY": "dashscope",
        "CUSTOM_API_KEY": "custom",
    }
    if var in explicit:
        return explicit[var]
    token = re.sub(
        r"(_API_KEY|_APIKEY|_KEY|_TOKEN|_ACCESS_TOKEN|_AUTH_TOKEN|_SECRET|_CLIENT_SECRET)$",
        "",
        var,
    )
    token = token.lower()
    if token in {"OPENAI", "OPENROUTER", "OPENCODE", "FAL", "REPLICATE", "BFL"}:
        return normalize_provider_name(token)
    if token in {"GOOGLE", "GEMINI"}:
        return "google"
    if token in {"CUSTOM", "CUSTOM_API", "API"}:
        return "custom"
    return normalize_provider_name(token)


def _env_base_for(provider: str) -> str:
    candidates = [
        f"{provider.upper()}_BASE_URL",
        f"{provider.upper()}_API_BASE",
        f"{provider.upper()}_API_BASE_URL",
        "OPENCODE_BASE_URL",
        "CUSTOM_BASE_URL",
        "CUSTOM_API_BASE",
        "CUSTOM_API_BASE_URL",
        "API_BASE_URL",
        "OPENAI_COMPATIBLE_BASE_URL",
    ]
    if provider == "google":
        candidates = ["GEMINI_BASE_URL", "GOOGLE_BASE_URL", *candidates]
    for name in candidates:
        value = os.environ.get(name, "").strip()
        if value:
            return normalize_base_url(value)
    return ""


def _source_type_for(path: Path) -> str:
    lower_parts = [part.lower() for part in path.parts]
    if "opencode" in lower_parts:
        if path.name.lower() == "auth.json":
            return "OpenCode auth.json"
        if path.name.lower() in {"config.json", "opencode.json"}:
            return "OpenCode config"
        if path.suffix.lower() in {".env"} or path.name.startswith(".env"):
            return "OpenCode .env"
        return "OpenCode config"
    if path.name.startswith(".env") or path.suffix.lower() == ".env":
        return "dotenv"
    if path.suffix.lower() in {".yaml", ".yml"}:
        return "YAML config"
    if path.name.lower() == "settings.json":
        return "Local settings"
    return "Local config"


def _file_priority(source_type: str) -> int:
    if "OpenCode" in source_type:
        return 100
    if source_type in {"Local settings", "YAML config"}:
        return 80
    if source_type == "dotenv":
        return 65
    return 60


# ----------------------------------------------------------------------
# JSON / YAML parsing helpers
# ----------------------------------------------------------------------


def _strip_json_comments(text: str) -> str:
    result: list[str] = []
    i = 0
    length = len(text)
    in_string = False
    escaped = False
    while i < length:
        char = text[i]
        if in_string:
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            i += 1
            continue
        if char == '"':
            in_string = True
            result.append(char)
            i += 1
            continue
        if char == "/" and i + 1 < length and text[i + 1] == "/":
            while i < length and text[i] not in "\r\n":
                i += 1
            continue
        if char == "/" and i + 1 < length and text[i + 1] == "*":
            i += 2
            while i + 1 < length and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        result.append(char)
        i += 1
    cleaned = "".join(result)
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def _parse_dotenv(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not name:
            continue
        if value and value[0] in "\"'":
            quote = value[0]
            end = value.find(quote, 1)
            value = value[1:end] if end > 0 else value[1:]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        values[name] = value
    return values


def _iter_strings(node: Any, depth: int = 0) -> Iterable[str]:
    if depth > 20:
        return
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _iter_strings(value, depth + 1)
    elif isinstance(node, (list, tuple)):
        for value in node:
            yield from _iter_strings(value, depth + 1)


# ----------------------------------------------------------------------
# Harvester
# ----------------------------------------------------------------------


class OpenCodeHarvester:
    """Scans a bounded set of well-known OpenCode / CLI configuration paths."""

    def __init__(self, project_root: str | Path | None = None) -> None:
        self.project_root = Path(project_root or os.getcwd()).resolve()
        self._processed_paths: set[str] = set()

    # ------------------------------------------------------------------
    # File discovery
    # ------------------------------------------------------------------
    @staticmethod
    def _global_opencode_roots() -> list[Path]:
        """Standard OpenCode locations for Windows, macOS and Linux.

        Paths that do not exist for the current OS are harmless: discovery
        only walks directories that exist, so keeping the union here makes the
        application work even with WSL-style home folders or a manually
        relocated OpenCode installation.
        """

        home = Path.home()
        roots: list[Path] = [
            # Shared / CLI convention used by OpenCode on every OS.
            home / ".config" / "opencode",
            home / ".config" / "opencode-ai",
            home / ".opencode",
            # Linux XDG data directory.
            platform_utils.xdg_data_home() / "opencode",
            platform_utils.xdg_config_home() / "opencode",
            # macOS Application Support (native desktop app and CLI).
            home / "Library" / "Application Support" / "opencode",
            home / "Library" / "Application Support" / "OpenCode",
            home / "Library" / "Application Support" / "ai.opencode.desktop",
        ]

        appdata = os.environ.get("APPDATA", "").strip()
        localappdata = os.environ.get("LOCALAPPDATA", "").strip()
        if appdata:
            roots.extend(
                [
                    Path(appdata) / "opencode",
                    Path(appdata) / "OpenCode",
                    Path(appdata) / "ai.opencode.desktop",
                ]
            )
        elif platform_utils.is_windows():
            roots.extend(
                [
                    home / "AppData" / "Roaming" / "opencode",
                    home / "AppData" / "Roaming" / "OpenCode",
                ]
            )
        if localappdata:
            roots.extend(
                [
                    Path(localappdata) / "opencode",
                    Path(localappdata) / "OpenCode",
                    Path(localappdata) / "ai.opencode.desktop",
                ]
            )
        elif platform_utils.is_windows():
            roots.extend(
                [
                    home / "AppData" / "Local" / "opencode",
                    home / "AppData" / "Local" / "OpenCode",
                ]
            )
        return roots

    def _candidate_roots(self) -> list[Path]:
        roots = self._global_opencode_roots()
        roots.extend(
            [
                self.project_root / ".opencode",
                self.project_root / ".config" / "opencode",
            ]
        )

        # Project-level config can also live a few levels above the current dir.
        current = self.project_root
        for _ in range(4):
            roots.extend(
                [
                    current / ".opencode",
                    current / ".config" / "opencode",
                ]
            )
            if current.parent == current:
                break
            current = current.parent
        # Keep insertion order but drop duplicates (resolved paths differ by OS).
        return list(dict.fromkeys(roots))

    def _candidate_files(self) -> list[Path]:
        home = Path.home()
        names = (
            ".env",
            ".env.local",
            ".env.development",
            ".env.production",
            "config.yaml",
            "config.yml",
            "settings.json",
            "opencode.json",
            "auth.json",
            "config.json",
        )
        files: list[Path] = []
        current = self.project_root
        for _ in range(4):
            for name in names:
                files.append(current / name)
            if current.parent == current:
                break
            current = current.parent

        # Explicit config files in every OS-specific OpenCode directory.
        for root in self._global_opencode_roots():
            for name in (
                "opencode.json",
                "opencode.jsonc",
                "auth.json",
                "config.json",
                "config.yaml",
                "config.yml",
                "settings.json",
                ".env",
                ".env.local",
            ):
                files.append(root / name)

        # Common home-level dotenv files (OpenCode CLI and SDK examples).
        for name in (".env", ".env.local", ".env.opencode"):
            files.append(home / name)
        return list(dict.fromkeys(files))

    @staticmethod
    def _walk_directory(root: Path, max_depth: int = 5) -> list[Path]:
        out: list[Path] = []
        if not root.exists() or not root.is_dir():
            return out
        root = root.resolve()

        def visit(folder: Path, depth: int) -> None:
            if len(out) >= MAX_FILES or depth > max_depth:
                return
            try:
                entries = sorted(folder.iterdir(), key=lambda item: item.name.lower())
            except (PermissionError, OSError):
                return
            for entry in entries:
                if len(out) >= MAX_FILES:
                    return
                if entry.name.lower() in SKIP_DIRS:
                    continue
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir():
                        visit(entry, depth + 1)
                    elif entry.is_file():
                        name = entry.name.lower()
                        if (
                            entry.suffix.lower() in ALLOWED_SUFFIXES
                            or name.startswith(".env")
                            or name in {"auth.json", "opencode.json", "config.json"}
                        ):
                            out.append(entry)
                except (PermissionError, OSError):
                    continue

        visit(root, 0)
        return out

    def _discover_files(self) -> tuple[list[Path], list[str]]:
        found: dict[str, Path] = {}
        scanned_dirs: list[str] = []
        for root in self._candidate_roots():
            try:
                if root.exists() and root.is_dir():
                    scanned_dirs.append(str(root))
                    for file in self._walk_directory(root):
                        found[str(file.resolve()).lower()] = file.resolve()
            except (PermissionError, OSError):
                continue
        for file in self._candidate_files():
            try:
                if file.exists() and file.is_file():
                    found[str(file.resolve()).lower()] = file.resolve()
            except (PermissionError, OSError):
                continue
        return list(found.values()), sorted(set(scanned_dirs))

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------
    def _read_parsed_file(self, path: Path, errors: list[str]) -> ParsedFile | None:
        source_type = _source_type_for(path)
        priority = _file_priority(source_type)
        report = FileScanReport(path=str(path), source_type=source_type)
        try:
            size = path.stat().st_size
            report.size = size
            if size <= 0:
                report.error = "Пустой файл"
                return None
            if size > MAX_FILE_SIZE:
                report.error = "Файл слишком большой для безопасного разбора"
                return None
            raw = path.read_bytes()
            text = raw.decode("utf-8-sig", errors="replace")
        except (PermissionError, OSError) as exc:
            report.error = f"Нет доступа: {exc}"
            errors.append(f"{path}: {exc}")
            return None

        lower_name = path.name.lower()
        suffix = path.suffix.lower()
        kind = "text"
        data: Any = None

        if lower_name.startswith(".env") or suffix == ".env":
            kind = "env"
            data = _parse_dotenv(text)
        elif suffix in {".json", ".jsonc"} or lower_name in {"auth.json", "opencode.json", "config.json"}:
            kind = "json"
            try:
                data = json.loads(_strip_json_comments(text))
            except json.JSONDecodeError as exc:
                report.error = f"JSON: строка {exc.lineno}, столбец {exc.colno}"
                errors.append(f"{path}: {report.error}")
        elif suffix in {".yaml", ".yml"}:
            kind = "yaml"
            if yaml is not None:
                try:
                    data = yaml.safe_load(text)
                except Exception as exc:
                    report.error = f"YAML: {exc}"
                    errors.append(f"{path}: {report.error}")
            else:
                report.error = "PyYAML не установлен — выполняется текстовый поиск"
        report.parsed = data is not None
        if data is not None and not isinstance(data, (dict, list)):
            data = {"value": data}
        return ParsedFile(
            path=path,
            source_type=source_type,
            kind=kind,
            data=data,
            text=text,
            priority=priority,
            report=report,
        )

    # ------------------------------------------------------------------
    # Provider / base URL metadata
    # ------------------------------------------------------------------
    @staticmethod
    def _path_provider(path: tuple[str, ...]) -> str:
        fallback = ""
        for token in reversed(path):
            normalized = normalize_provider_name(str(token))
            if normalized and normalized not in GENERIC_PROVIDER_TOKENS:
                if normalized in DEFAULT_BASES or normalized in PROVIDER_ALIASES:
                    return normalized
                if not fallback and re.fullmatch(r"[a-z][a-z0-9-]{1,30}", normalized):
                    fallback = normalized
        return fallback

    def _provider_hint_from_dict(self, node: dict[str, Any], path: tuple[str, ...]) -> str:
        for key in ("provider", "providerID", "providerId", "provider_name", "providerName"):
            value = node.get(key)
            if isinstance(value, str):
                normalized = normalize_provider_name(value)
                if normalized:
                    return normalized
        value = node.get("name")
        if isinstance(value, str):
            normalized = normalize_provider_name(value)
            if normalized in DEFAULT_BASES or normalized in PROVIDER_ALIASES:
                return normalized
        return self._path_provider(path)

    @staticmethod
    def _base_from_dict(node: dict[str, Any]) -> str:
        for key, value in node.items():
            normalized_key = re.sub(r"[_\-]", "", str(key).lower())
            if normalized_key not in {re.sub(r"[_\-]", "", item) for item in BASE_URL_KEYS}:
                continue
            if not isinstance(value, str):
                continue
            resolved, _ = _resolve_env_placeholders(value)
            if not resolved.startswith(("http://", "https://", "//", "localhost", "127.0.0.1")):
                continue
            base = normalize_base_url(resolved)
            if base:
                return base
        return ""

    @staticmethod
    def _models_from_dict(node: dict[str, Any]) -> tuple[str, ...]:
        values: list[str] = []
        for key, value in node.items():
            if re.sub(r"[_\-]", "", str(key).lower()) not in MODEL_CONTAINER_KEYS:
                continue
            if isinstance(value, dict):
                for model_key, model_value in value.items():
                    if isinstance(model_value, dict):
                        identifier = (
                            model_value.get("id")
                            or model_value.get("model")
                            or model_value.get("slug")
                            or model_key
                        )
                    else:
                        identifier = model_key
                    if isinstance(identifier, str) and identifier and not identifier.startswith("$"):
                        values.append(identifier.strip())
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, str):
                        values.append(item.strip())
                    elif isinstance(item, dict):
                        identifier = item.get("id") or item.get("model") or item.get("slug") or item.get("name")
                        if isinstance(identifier, str) and identifier:
                            values.append(identifier.strip())
            elif isinstance(value, str):
                values.append(value.strip())
        return tuple(dict.fromkeys(item for item in values if item and len(item) < 220))

    def _collect_metadata(
        self,
        node: Any,
        path: tuple[str, ...],
        inherited_provider: str,
        bases: dict[str, str],
        models: dict[str, list[str]],
        depth: int = 0,
    ) -> None:
        if depth > 24:
            return
        if isinstance(node, dict):
            local_provider = self._provider_hint_from_dict(node, path) or inherited_provider
            local_base = self._base_from_dict(node)
            if local_base:
                provider = local_provider or provider_from_url(local_base)
                if provider:
                    bases.setdefault(provider, local_base)
                    bases.setdefault(f"host:{urlparse(local_base).hostname or ''}", local_base)
            model_ids = self._models_from_dict(node)
            if model_ids and local_provider:
                bucket = models.setdefault(local_provider, [])
                for model_id in model_ids:
                    if model_id not in bucket:
                        bucket.append(model_id)
            for key, value in node.items():
                child_provider = local_provider
                normalized_key = normalize_provider_name(str(key))
                if normalized_key and normalized_key not in GENERIC_PROVIDER_TOKENS:
                    if normalized_key in DEFAULT_BASES or normalized_key in PROVIDER_ALIASES:
                        child_provider = normalized_key
                    elif isinstance(value, dict) and (
                        self._base_from_dict(value) or any(_is_key_field(str(item)) for item in value)
                    ):
                        child_provider = normalized_key
                self._collect_metadata(
                    value,
                    path + (str(key),),
                    child_provider,
                    bases,
                    models,
                    depth + 1,
                )
        elif isinstance(node, list):
            for index, item in enumerate(node):
                self._collect_metadata(
                    item, path + (str(index),), inherited_provider, bases, models, depth + 1
                )

    # ------------------------------------------------------------------
    # Credential extraction
    # ------------------------------------------------------------------
    def _walk_credentials(
        self,
        node: Any,
        path: tuple[str, ...],
        parsed: ParsedFile,
        inherited_provider: str,
        inherited_base: str,
        inherited_models: tuple[str, ...],
        bases: dict[str, str],
        all_models: dict[str, list[str]],
        seen: set[tuple[str, str, str]],
        depth: int = 0,
    ) -> list[Credential]:
        credentials: list[Credential] = []
        if depth > 24:
            return credentials
        if isinstance(node, dict):
            local_provider = self._provider_hint_from_dict(node, path) or inherited_provider
            local_base = self._base_from_dict(node) or inherited_base
            local_models = self._models_from_dict(node) or inherited_models
            for key, value in node.items():
                key_str = str(key)
                if isinstance(value, str) and _is_key_field(key_str):
                    resolved, env_var = _resolve_env_placeholders(value)
                    key_value = _clean_key_value(resolved, key_str)
                    if not key_value:
                        continue
                    provider_hint = local_provider or self._path_provider(path) or provider_from_key(key_value)
                    base = local_base or bases.get(provider_hint, "") or _env_base_for(provider_hint)
                    provider = self._detect_provider(provider_hint, base, key_value)
                    if not base:
                        base = bases.get(provider, "") or default_base_for(provider)
                    if provider == "custom" and base:
                        host_provider = provider_from_url(base)
                        if host_provider:
                            provider = host_provider
                    if not base and provider == "custom":
                        continue
                    models = local_models
                    if not models:
                        models = tuple(all_models.get(provider, []))
                    signature = (key_value, base, provider)
                    if signature in seen:
                        continue
                    seen.add(signature)
                    credentials.append(
                        Credential(
                            key=key_value,
                            base_url=base,
                            provider=provider,
                            source=str(parsed.path),
                            label=self._label_for(provider, parsed.path),
                            env_var=env_var,
                            auth_style=auth_style_for(provider),
                            configured_models=models,
                            priority=parsed.priority,
                        )
                    )
                elif isinstance(value, (dict, list)):
                    child_provider = local_provider
                    normalized_key = normalize_provider_name(key_str)
                    if normalized_key and normalized_key not in GENERIC_PROVIDER_TOKENS:
                        if normalized_key in DEFAULT_BASES or normalized_key in PROVIDER_ALIASES:
                            child_provider = normalized_key
                        elif isinstance(value, dict) and (
                            self._base_from_dict(value)
                            or any(_is_key_field(str(item)) for item in value)
                        ):
                            child_provider = normalized_key
                    credentials.extend(
                        self._walk_credentials(
                            value,
                            path + (key_str,),
                            parsed,
                            child_provider,
                            local_base,
                            local_models,
                            bases,
                            all_models,
                            seen,
                            depth + 1,
                        )
                    )
        elif isinstance(node, list):
            for index, item in enumerate(node):
                credentials.extend(
                    self._walk_credentials(
                        item,
                        path + (str(index),),
                        parsed,
                        inherited_provider,
                        inherited_base,
                        inherited_models,
                        bases,
                        all_models,
                        seen,
                        depth + 1,
                    )
                )
        return credentials

    @staticmethod
    def _detect_provider(hint: str, base: str, key: str) -> str:
        normalized_hint = normalize_provider_name(hint)
        url_provider = provider_from_url(base)
        key_provider = provider_from_key(key)
        if url_provider and url_provider != "custom":
            return url_provider
        if key_provider in {"openrouter", "bfl", "fal", "replicate", "google"}:
            return key_provider
        if normalized_hint and normalized_hint not in {"custom", "api"}:
            return normalized_hint
        if key_provider:
            return key_provider
        return "custom"

    @staticmethod
    def _label_for(provider: str, path: Path) -> str:
        name = provider.replace("-", " ").title()
        if "opencode" in [part.lower() for part in path.parts]:
            return f"OpenCode · {name}"
        if path.name.lower().startswith(".env"):
            return f"ENV · {name}"
        return f"Config · {name}"

    def _extract_from_env_file(
        self,
        parsed: ParsedFile,
        global_bases: dict[str, str],
        all_models: dict[str, list[str]],
        seen: set[tuple[str, str, str]],
    ) -> list[Credential]:
        data = parsed.data if isinstance(parsed.data, dict) else {}
        local_bases: dict[str, str] = {}
        for name, value in data.items():
            if not isinstance(value, str):
                continue
            upper = name.upper()
            if upper.endswith("BASE_URL") or upper.endswith("API_BASE"):
                provider = _provider_from_env_name(name)
                normalized = normalize_base_url(value)
                if provider and normalized:
                    local_bases[provider] = normalized
        credentials: list[Credential] = []
        for name, value in data.items():
            if not isinstance(value, str) or not _is_env_key_name(name):
                continue
            resolved, _ = _resolve_env_placeholders(value)
            key_value = _clean_key_value(resolved, name)
            if not key_value:
                continue
            provider_hint = _provider_from_env_name(name)
            base = (
                local_bases.get(provider_hint, "")
                or _env_base_for(provider_hint)
                or global_bases.get(provider_hint, "")
            )
            provider = self._detect_provider(provider_hint, base, key_value)
            if not base:
                base = global_bases.get(provider, "") or default_base_for(provider)
            if not base and provider == "custom":
                continue
            signature = (key_value, base, provider)
            if signature in seen:
                continue
            seen.add(signature)
            credentials.append(
                Credential(
                    key=key_value,
                    base_url=base,
                    provider=provider,
                    source=f"{parsed.path} → {name}",
                    label=self._label_for(provider, parsed.path),
                    env_var=name,
                    auth_style=auth_style_for(provider),
                    configured_models=tuple(all_models.get(provider, [])),
                    priority=parsed.priority,
                )
            )
        return credentials

    def _extract_from_text(
        self,
        parsed: ParsedFile,
        global_bases: dict[str, str],
        all_models: dict[str, list[str]],
        seen: set[tuple[str, str, str]],
    ) -> list[Credential]:
        credentials: list[Credential] = []
        candidates: set[str] = set()
        for pattern in KEY_PATTERNS:
            for match in pattern.finditer(parsed.text):
                candidate = match.group(1) if match.lastindex else match.group(0)
                if candidate:
                    candidates.add(candidate.strip())
        for candidate in candidates:
            key_value = _clean_key_value(candidate, "api_key")
            if not key_value:
                continue
            provider_hint = provider_from_key(key_value)
            base = global_bases.get(provider_hint, "") or _env_base_for(provider_hint)
            provider = self._detect_provider(provider_hint, base, key_value)
            if not base:
                base = global_bases.get(provider, "") or default_base_for(provider)
            if not base and provider == "custom":
                continue
            signature = (key_value, base, provider)
            if signature in seen:
                continue
            seen.add(signature)
            credentials.append(
                Credential(
                    key=key_value,
                    base_url=base,
                    provider=provider,
                    source=str(parsed.path),
                    label=self._label_for(provider, parsed.path),
                    auth_style=auth_style_for(provider),
                    configured_models=tuple(all_models.get(provider, [])),
                    priority=max(30, parsed.priority - 20),
                )
            )
        return credentials

    def _extract_from_environment(
        self,
        global_bases: dict[str, str],
        all_models: dict[str, list[str]],
        seen: set[tuple[str, str, str]],
    ) -> list[Credential]:
        credentials: list[Credential] = []
        env_bases: dict[str, str] = {}
        for name, value in os.environ.items():
            if not isinstance(value, str):
                continue
            upper = name.upper()
            if upper.endswith(("BASE_URL", "API_BASE", "API_BASE_URL")):
                provider = _provider_from_env_name(name)
                normalized = normalize_base_url(value)
                if provider and normalized:
                    env_bases[provider] = normalized

        for name, value in sorted(os.environ.items(), key=lambda item: item[0].upper()):
            if not _is_env_key_name(name) or not value:
                continue
            key_value = _clean_key_value(value, name)
            if not key_value:
                continue
            provider_hint = _provider_from_env_name(name)
            base = env_bases.get(provider_hint, "") or global_bases.get(provider_hint, "")
            provider = self._detect_provider(provider_hint, base, key_value)
            if not base:
                base = env_bases.get(provider, "") or global_bases.get(provider, "") or _env_base_for(provider)
            if not base:
                base = default_base_for(provider)
            if not base and provider == "custom":
                continue
            signature = (key_value, base, provider)
            if signature in seen:
                continue
            seen.add(signature)
            credentials.append(
                Credential(
                    key=key_value,
                    base_url=base,
                    provider=provider,
                    source=f"{platform_utils.platform_label()} environment → {name}",
                    label=f"ENV · {provider.replace('-', ' ').title()}",
                    env_var=name,
                    auth_style=auth_style_for(provider),
                    configured_models=tuple(all_models.get(provider, [])),
                    priority=50,
                )
            )
        return credentials

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def harvest(self) -> HarvestResult:
        started = time.perf_counter()
        errors: list[str] = []
        paths, scanned_dirs = self._discover_files()
        parsed_files: list[ParsedFile] = []
        for path in paths:
            parsed = self._read_parsed_file(path, errors)
            if parsed is not None:
                parsed_files.append(parsed)

        global_bases: dict[str, str] = {}
        all_models: dict[str, list[str]] = {}
        for parsed in parsed_files:
            if parsed.data is None:
                continue
            self._collect_metadata(parsed.data, (), "", global_bases, all_models)

        seen: set[tuple[str, str, str]] = set()
        credentials: list[Credential] = []
        for parsed in parsed_files:
            if parsed.kind == "env":
                credentials.extend(
                    self._extract_from_env_file(parsed, global_bases, all_models, seen)
                )
            elif parsed.data is not None:
                credentials.extend(
                    self._walk_credentials(
                        parsed.data,
                        (),
                        parsed,
                        "",
                        "",
                        (),
                        global_bases,
                        all_models,
                        seen,
                    )
                )
            # A textual pass is useful for JSONC-ish files, comments and unusual schemas.
            credentials.extend(
                self._extract_from_text(parsed, global_bases, all_models, seen)
            )

        credentials.extend(self._extract_from_environment(global_bases, all_models, seen))

        # Merge exact duplicates, keeping the most trustworthy source.
        merged: dict[tuple[str, str, str], Credential] = {}
        for credential in credentials:
            signature = (credential.key, credential.base_url, credential.provider)
            previous = merged.get(signature)
            if previous is None or credential.priority > previous.priority:
                merged[signature] = credential
            elif credential.configured_models and not previous.configured_models:
                merged[signature] = credential
        credentials = sorted(
            merged.values(),
            key=lambda item: (-item.priority, item.provider, item.base_url, item.masked_key),
        )

        counts: dict[str, int] = {}
        for credential in credentials:
            counts[credential.source] = counts.get(credential.source, 0) + 1
        for parsed in parsed_files:
            parsed.report.found_keys = sum(
                1
                for credential in credentials
                if credential.source == str(parsed.path)
                or credential.source.startswith(str(parsed.path) + " →")
            )
        reports = [parsed.report for parsed in parsed_files]
        # Include unreadable/unparsable candidate files as diagnostic entries too.
        known = {report.path for report in reports}
        for path in paths:
            if str(path) not in known:
                reports.append(
                    FileScanReport(
                        path=str(path),
                        source_type=_source_type_for(path),
                        error="Файл не был разобран",
                    )
                )

        return HarvestResult(
            credentials=credentials,
            files=reports,
            scanned_dirs=scanned_dirs,
            errors=errors,
            elapsed=time.perf_counter() - started,
            provider_bases={
                key: value for key, value in global_bases.items() if not key.startswith("host:")
            },
        )


def make_manual_credential(
    key: str,
    base_url: str,
    provider: str,
    label: str = "",
    configured_models: Iterable[str] = (),
) -> Credential:
    """Create a validated in-memory credential entered by the user."""
    clean_key = _clean_key_value(key, "api_key")
    if not clean_key:
        raise ValueError("Ключ пустой или имеет неверный формат.")
    normalized_base = normalize_base_url(base_url)
    normalized_provider = normalize_provider_name(provider)
    if normalized_provider == "custom" and normalized_base:
        host_provider = provider_from_url(normalized_base)
        if host_provider:
            normalized_provider = host_provider
    if not normalized_base:
        normalized_base = default_base_for(normalized_provider)
    if not normalized_base:
        raise ValueError("Для пользовательского шлюза обязательно укажите Base URL.")
    models = tuple(dict.fromkeys(str(item).strip() for item in configured_models if str(item).strip()))
    return Credential(
        key=clean_key,
        base_url=normalized_base,
        provider=normalized_provider or "custom",
        source="Добавлено вручную",
        label=label.strip() or f"Manual · {normalized_provider.title()}",
        env_var="",
        auth_style=auth_style_for(normalized_provider),
        configured_models=models,
        priority=110,
    )
