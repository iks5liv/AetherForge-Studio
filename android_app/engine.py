"""AetherForge Mobile - engine.

Everything that talks to the outside world lives here:

* discovery of API keys already present on the phone (OpenCode, Termux,
  Download/Documents folders, .env files, environment variables);
* a dynamic catalogue of image/video models with quality tiers and prices;
* asynchronous generation through OpenRouter, Polza, fal, Replicate,
  Black Forest Labs, Google, OpenAI and any OpenAI-compatible gateway;
* downloading results and publishing them to the Android gallery.

The module has no UI dependencies, so it can be unit-tested on a desktop.
"""

from __future__ import annotations

import asyncio
import base64
import configparser
import hashlib
import json
import mimetypes
import os
import re
import shutil
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

import httpx

APP_NAME = "AetherForge Mobile"
APP_VERSION = "1.0.0"
USER_AGENT = f"AetherForgeMobile/{APP_VERSION}"

ProgressCallback = Callable[[str, int], None]
CancelCheck = Callable[[], bool]

MAX_POLL_SECONDS = 600
REQUEST_TIMEOUT = 180.0
DOWNLOAD_TIMEOUT = 600.0
POLL_INTERVAL = 2.0

# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------

PROVIDER_BASES: dict[str, str] = {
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
    "huggingface": "https://api-inference.huggingface.co",
    "deepinfra": "https://api.deepinfra.com/v1/openai",
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "ollama": "http://127.0.0.1:11434/v1",
    "lmstudio": "http://127.0.0.1:1234/v1",
    "polza": "https://polza.ai/api/v1",
}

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

HOST_PROVIDERS = {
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

KEY_PREFIXES = (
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

AUTH_STYLES = {
    "fal": "fal",
    "bfl": "bfl",
    "google": "google",
}

PROVIDER_LABELS = {
    "openrouter": "OpenRouter",
    "polza": "Polza.ai",
    "fal": "fal.ai",
    "bfl": "Black Forest Labs",
    "replicate": "Replicate",
    "google": "Google AI",
    "openai": "OpenAI",
    "opencode": "OpenCode Zen",
    "custom": "OpenAI-compatible",
}

KEY_FIELDS = {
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

BASE_FIELDS = {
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

PROVIDER_FIELDS = {"provider", "providerid", "provider_id", "vendor", "service"}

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
    re.compile(r"\bsk-or-[A-Za-z0-9_\-]{16,}\b"),
    # Keep the generic patterns from re-matching inside a longer key
    # ("sk-or-..." must not also yield "or-...").
    re.compile(r"\bsk-(?!or-)[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"(?<![A-Za-z0-9_\-])or-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bbfl-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bfal-[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\br8_[A-Za-z0-9]{12,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bxai-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bpza[A-Za-z0-9_\-]{16,}\b"),
    re.compile(
        r"(?i)(?:api[_-]?key|api[_-]?token|access[_-]?token|secret[_-]?key)"
        r"\s*[:=]\s*[\"']?([A-Za-z0-9_\-./+=]{20,})"
    ),
)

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
    "caches",
    "logs",
    "Android",
    "DCIM",
    "Movies",
    "Music",
    "Podcasts",
    "Ringtones",
    "Alarms",
    "Notifications",
    "Pictures",
}

CONFIG_SUFFIXES = {".json", ".jsonc", ".yaml", ".yml", ".toml", ".ini", ".conf", ".env"}
CONFIG_NAMES = (
    ".env",
    ".env.local",
    ".env.development",
    ".env.production",
    ".env.opencode",
    "opencode.json",
    "opencode.jsonc",
    "auth.json",
    "config.json",
    "settings.json",
    "config.yaml",
    "config.yml",
    "config.toml",
    "config.ini",
)
MAX_FILE_SIZE = 2 * 1024 * 1024
MAX_FILES = 400


def normalize_provider(value: str | None) -> str:
    text = (value or "").strip().lower()
    if not text:
        return ""
    text = text.replace(" ", "-")
    return PROVIDER_ALIASES.get(text, text)


def default_base_for(provider: str) -> str:
    return PROVIDER_BASES.get(normalize_provider(provider), "")


def auth_style_for(provider: str) -> str:
    return AUTH_STYLES.get(normalize_provider(provider), "bearer")


def provider_from_url(url: str) -> str:
    host = _host(url)
    if not host:
        return ""
    for known, provider in HOST_PROVIDERS.items():
        if host == known or host.endswith("." + known):
            return provider
    return "custom" if host else ""


def provider_from_key(key: str) -> str:
    for prefix, provider in KEY_PREFIXES:
        if key.startswith(prefix):
            return provider
    return ""


def _host(url: str) -> str:
    match = re.match(r"https?://([^/:?#]+)", (url or "").strip(), re.IGNORECASE)
    return match.group(1).lower() if match else ""


def mask_key(key: str) -> str:
    if len(key) <= 10:
        return key[:2] + "…" + key[-2:] if len(key) > 4 else "••••"
    return f"{key[:5]}…{key[-4:]}"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:12]


def _looks_like_key(value: str) -> bool:
    text = (value or "").strip().strip("\"'")
    low = text.lower()
    if len(text) < 12 or len(text) > 400:
        return False
    if any(marker in low for marker in PLACEHOLDER_MARKERS):
        return False
    if text.startswith(("http://", "https://", "data:")):
        return False
    if " " in text:
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9_\-./+=:]{12,400}", text))


def _clean_key(value: str) -> str:
    text = (value or "").strip().strip("\"'")
    if text.lower().startswith("bearer "):
        text = text[7:].strip()
    return text if _looks_like_key(text) else ""


def _norm_base(url: str) -> str:
    text = (url or "").strip().strip("\"'")
    if not text:
        return ""
    if not re.match(r"^https?://", text, re.IGNORECASE):
        return ""
    return text.rstrip("/")


def _norm_key_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------


@dataclass
class Credential:
    key: str
    base_url: str
    provider: str = "custom"
    label: str = ""
    source: str = ""
    env_var: str = ""
    auth_style: str = "bearer"
    configured_models: list[str] = field(default_factory=list)
    priority: int = 0
    manual: bool = False

    @property
    def id(self) -> str:
        return _sha(f"{self.provider}|{self.base_url}|{self.key}")

    @property
    def masked_key(self) -> str:
        return mask_key(self.key)

    @property
    def display_name(self) -> str:
        if self.label:
            return self.label
        label = PROVIDER_LABELS.get(self.provider, self.provider.title())
        return f"{label} · {self.masked_key}"

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider": self.provider,
            "label": self.display_name,
            "base_url": self.base_url,
            "masked": self.masked_key,
            "source": self.source,
            "env_var": self.env_var,
            "manual": self.manual,
        }

    def to_saved_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "base_url": self.base_url,
            "provider": self.provider,
            "label": self.label,
            "source": self.source,
            "env_var": self.env_var,
            "auth_style": self.auth_style,
            "manual": self.manual,
        }

    @classmethod
    def from_saved_dict(cls, data: dict[str, Any]) -> "Credential | None":
        key = _clean_key(str(data.get("key", "")))
        if not key:
            return None
        provider = normalize_provider(str(data.get("provider", ""))) or "custom"
        base = _norm_base(str(data.get("base_url", ""))) or default_base_for(provider)
        if not base:
            return None
        return cls(
            key=key,
            base_url=base,
            provider=provider,
            label=str(data.get("label", "") or ""),
            source=str(data.get("source", "") or "Сохранено на устройстве"),
            env_var=str(data.get("env_var", "") or ""),
            auth_style=auth_style_for(provider),
            manual=bool(data.get("manual", False)),
            priority=110 if data.get("manual") else 80,
        )


def make_manual_credential(
    key: str,
    base_url: str = "",
    provider: str = "",
    label: str = "",
) -> Credential:
    clean = _clean_key(key)
    if not clean:
        raise ValueError("Ключ пустой или имеет неверный формат.")
    normalized = normalize_provider(provider)
    if not normalized:
        normalized = provider_from_key(clean) or "custom"
    base = _norm_base(base_url)
    if normalized == "custom" and base:
        detected = provider_from_url(base)
        if detected and detected != "custom":
            normalized = detected
    if not base:
        base = default_base_for(normalized)
    if not base:
        raise ValueError("Для пользовательского шлюза обязательно укажите Base URL.")
    return Credential(
        key=clean,
        base_url=base,
        provider=normalized,
        label=label.strip() or f"Вручную · {PROVIDER_LABELS.get(normalized, normalized.title())}",
        source="Добавлено вручную",
        auth_style=auth_style_for(normalized),
        manual=True,
        priority=110,
    )


def merge_credentials(items: Iterable[Credential]) -> list[Credential]:
    merged: dict[tuple[str, str, str], Credential] = {}
    for cred in items:
        signature = (cred.key, cred.base_url, cred.provider)
        previous = merged.get(signature)
        if previous is None or cred.priority > previous.priority:
            merged[signature] = cred
    return sorted(
        merged.values(),
        key=lambda item: (-item.priority, item.provider, item.base_url),
    )


# ---------------------------------------------------------------------------
# Storage helpers
# ---------------------------------------------------------------------------


def app_data_dir() -> Path:
    candidates = [
        os.environ.get("FLET_APP_STORAGE_DATA", ""),
        os.environ.get("FLET_APP_STORAGE_CACHE", ""),
    ]
    for value in candidates:
        if value:
            path = Path(value)
            try:
                path.mkdir(parents=True, exist_ok=True)
                return path
            except OSError:
                continue
    path = Path.home() / ".aetherforge_mobile"
    path.mkdir(parents=True, exist_ok=True)
    return path


def gallery_dir() -> Path:
    path = app_data_dir() / "gallery"
    path.mkdir(parents=True, exist_ok=True)
    return path


def cache_dir() -> Path:
    base = os.environ.get("FLET_APP_STORAGE_CACHE", "")
    path = Path(base) / "aetherforge" if base else app_data_dir() / "cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def keys_file() -> Path:
    return app_data_dir() / "keys.json"


def save_credentials(credentials: Iterable[Credential]) -> None:
    manual = [item.to_saved_dict() for item in credentials if item.manual]
    payload = json.dumps({"version": 1, "keys": manual}, ensure_ascii=False, indent=2)
    path = keys_file()
    try:
        path.write_text(payload, encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError:
        pass


def load_credentials() -> list[Credential]:
    path = keys_file()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    result: list[Credential] = []
    for item in data.get("keys", []):
        cred = Credential.from_saved_dict(item) if isinstance(item, dict) else None
        if cred:
            result.append(cred)
    return result


# ---------------------------------------------------------------------------
# Key harvester
# ---------------------------------------------------------------------------

ANDROID_ROOTS = (
    "/storage/emulated/0",
    "/storage/emulated/0/Download",
    "/storage/emulated/0/Documents",
    "/storage/emulated/0/.config/opencode",
    "/storage/emulated/0/Android/media",
    "/storage/emulated/0/Android/data",
    "/sdcard/Download",
    "/sdcard/Documents",
    "/sdcard/.config/opencode",
    "/data/data/com.termux/files/home/.config/opencode",
    "/data/data/com.termux/files/home",
)

DOTFILE_ROOTS = (
    "~/.config/opencode",
    "~/.config/opencode-ai",
    "~/.config",
    "~/.opencode",
    "~",
)


class KeyHarvester:
    """Finds credentials already stored on the device.

    The scan is deliberately conservative: only small config/text files are
    read, placeholders are ignored and no network calls are made.
    """

    def __init__(self, extra_roots: Iterable[str] = ()) -> None:
        self.extra_roots = [Path(item) for item in extra_roots if item]
        self.errors: list[str] = []
        self.scanned = 0

    # -- public ---------------------------------------------------------
    def scan(self) -> tuple[list[Credential], list[str]]:
        self.errors = []
        self.scanned = 0
        files = self._candidate_files()
        found: list[Credential] = []
        for path in files:
            try:
                found.extend(self._scan_file(path))
            except Exception as exc:  # noqa: BLE001 - diagnostics must not break scan
                self.errors.append(f"{path}: {type(exc).__name__}: {exc}")
        found.extend(self._scan_environment())
        return merge_credentials(found), self.errors

    # -- discovery ------------------------------------------------------
    def _candidate_roots(self) -> list[Path]:
        roots: list[Path] = []
        for value in ANDROID_ROOTS:
            roots.append(Path(value))
        for raw in DOTFILE_ROOTS:
            roots.append(Path(os.path.expanduser(raw)))
        try:
            roots.append(Path.home())
        except RuntimeError:
            pass
        roots.append(app_data_dir())
        roots.extend(self.extra_roots)
        seen: set[str] = set()
        result: list[Path] = []
        for root in roots:
            key = str(root)
            if key in seen:
                continue
            seen.add(key)
            result.append(root)
        return result

    def _candidate_files(self) -> list[Path]:
        files: list[Path] = []
        seen: set[str] = set()

        def add(path: Path) -> bool:
            key = str(path)
            if key in seen:
                return False
            seen.add(key)
            try:
                if path.is_file() and path.stat().st_size <= MAX_FILE_SIZE:
                    files.append(path)
            except OSError:
                return False
            return len(files) >= MAX_FILES

        full = False
        for root in self._candidate_roots():
            if full or len(files) >= MAX_FILES:
                break
            try:
                if not root.exists():
                    continue
            except OSError:
                continue
            if root.is_file():
                full = add(root)
                continue
            # Explicit well-known files first.
            for name in CONFIG_NAMES:
                full = add(root / name) or full
                if full:
                    break
            if full:
                break
            depth = 1 if str(root) in {"/storage/emulated/0", "/sdcard"} else 3
            full = self._walk(root, depth, add)
        return files

    def _walk(self, root: Path, max_depth: int, add: Callable[[Path], bool]) -> bool:
        """Walk ``root`` returning True when the global file limit was hit."""
        stack: list[tuple[Path, int]] = [(root, 0)]
        while stack:
            current, depth = stack.pop()
            if depth > max_depth:
                continue
            try:
                entries = list(current.iterdir())
            except OSError:
                continue
            for entry in entries:
                name = entry.name
                try:
                    if entry.is_dir():
                        if name in SKIP_DIRS:
                            continue
                        if name.startswith(".") and name not in {".config", ".opencode"}:
                            continue
                        if depth < max_depth:
                            stack.append((entry, depth + 1))
                    elif entry.suffix.lower() in CONFIG_SUFFIXES or name.startswith(".env"):
                        if add(entry):
                            return True
                except OSError:
                    continue
        return False

    # -- file readers ---------------------------------------------------
    def _scan_file(self, path: Path) -> list[Credential]:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return []
        if not text.strip():
            return []
        self.scanned += 1
        suffix = path.suffix.lower()
        name = path.name.lower()
        found: list[Credential] = []
        data: Any = None

        if name.startswith(".env") or suffix == ".env":
            env = _parse_dotenv(text)
            found.extend(self._from_env_map(env, path))
        elif suffix in {".json", ".jsonc"}:
            try:
                data = json.loads(_strip_json_comments(text))
            except ValueError:
                data = None
        elif suffix in {".yaml", ".yml"}:
            data = _parse_yaml_like(text)
        elif suffix == ".toml":
            try:
                data = tomllib.loads(text)
            except Exception:  # noqa: BLE001
                data = None
        elif suffix in {".ini", ".conf"}:
            try:
                parser = configparser.ConfigParser()
                parser.read_string(text)
                data = {section: dict(parser.items(section)) for section in parser.sections()}
            except Exception:  # noqa: BLE001
                data = None

        if isinstance(data, (dict, list)):
            found.extend(self._walk_data(data, (), path))
        # A textual pass catches comments, env fragments and odd schemas.
        found.extend(self._from_text(text, path))
        return found

    def _walk_data(
        self,
        node: Any,
        path: tuple[str, ...],
        source: Path,
        inherited_base: str = "",
        inherited_provider: str = "",
    ) -> list[Credential]:
        found: list[Credential] = []
        if isinstance(node, dict):
            base = inherited_base
            provider = inherited_provider
            for key, value in node.items():
                norm = _norm_key_name(str(key))
                if norm in BASE_FIELDS and isinstance(value, str):
                    candidate = _norm_base(value)
                    if candidate:
                        base = candidate
                if norm in PROVIDER_FIELDS and isinstance(value, str):
                    candidate = normalize_provider(value)
                    if candidate:
                        provider = candidate
            # provider name from the path ({"provider": {"openrouter": {...}}})
            if not provider:
                for part in reversed(path):
                    candidate = normalize_provider(part)
                    if candidate in PROVIDER_BASES or candidate in {"bfl", "fal", "openrouter", "polza"}:
                        provider = candidate
                        break

            key_value = ""
            for key, value in node.items():
                norm = _norm_key_name(str(key))
                if norm in KEY_FIELDS or norm.endswith("apikey") or norm.endswith("token"):
                    if isinstance(value, str):
                        clean = _clean_key(value)
                        if clean:
                            key_value = clean
                            break
            if key_value:
                detected = provider_from_key(key_value)
                actual_provider = detected or provider or provider_from_url(base) or "custom"
                actual_base = base or default_base_for(actual_provider)
                if actual_base:
                    found.append(
                        Credential(
                            key=key_value,
                            base_url=actual_base,
                            provider=actual_provider,
                            label=_label_for(actual_provider, source),
                            source=str(source),
                            auth_style=auth_style_for(actual_provider),
                            priority=70,
                        )
                    )

            for key, value in node.items():
                if isinstance(value, (dict, list)):
                    text_key = str(key)
                    if _norm_key_name(text_key) in {"models", "availablemodels", "modelcatalog"}:
                        continue
                    found.extend(
                        self._walk_data(
                            value,
                            path + (text_key,),
                            source,
                            base,
                            provider,
                        )
                    )
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, (dict, list)):
                    found.extend(
                        self._walk_data(item, path, source, inherited_base, inherited_provider)
                    )
        return found

    def _from_env_map(self, env: dict[str, str], source: Path) -> list[Credential]:
        bases: dict[str, str] = {}
        for name, value in env.items():
            upper = name.upper()
            if upper.endswith(("BASE_URL", "API_BASE", "API_BASE_URL")):
                provider = _provider_from_env_name(name)
                base = _norm_base(value)
                if provider and base:
                    bases[provider] = base
        found: list[Credential] = []
        for name, value in env.items():
            if not _is_env_key_name(name):
                continue
            clean = _clean_key(value)
            if not clean:
                continue
            hint = _provider_from_env_name(name)
            provider = provider_from_key(clean) or hint
            base = bases.get(provider) or bases.get(hint) or default_base_for(provider or hint)
            if not base:
                continue
            provider = provider or provider_from_url(base) or "custom"
            found.append(
                Credential(
                    key=clean,
                    base_url=base,
                    provider=provider,
                    label=_label_for(provider, source),
                    source=str(source),
                    env_var=name,
                    auth_style=auth_style_for(provider),
                    priority=60,
                )
            )
        return found

    def _from_text(self, text: str, source: Path) -> list[Credential]:
        found: list[Credential] = []
        candidates: set[str] = set()
        for pattern in KEY_PATTERNS:
            for match in pattern.finditer(text):
                value = match.group(1) if match.lastindex else match.group(0)
                if value:
                    candidates.add(value.strip())
        for value in candidates:
            clean = _clean_key(value)
            if not clean:
                continue
            provider = provider_from_key(clean) or "custom"
            base = default_base_for(provider)
            if not base:
                continue
            found.append(
                Credential(
                    key=clean,
                    base_url=base,
                    provider=provider,
                    label=_label_for(provider, source),
                    source=str(source),
                    auth_style=auth_style_for(provider),
                    priority=40,
                )
            )
        return found

    def _scan_environment(self) -> list[Credential]:
        env = {name: value for name, value in os.environ.items() if isinstance(value, str)}
        # Never surface our own runtime internals.
        creds = self._from_env_map(env, Path("Переменные окружения"))
        for cred in creds:
            cred.source = f"Переменные окружения → {cred.env_var}"
            cred.priority = 50
        return creds


def _label_for(provider: str, source: Path) -> str:
    label = PROVIDER_LABELS.get(provider, provider.title() if provider else "API")
    return f"{label} · {source.name}" if source.name else label


def _provider_from_env_name(name: str) -> str:
    upper = name.upper()
    for token, provider in (
        ("OPENROUTER", "openrouter"),
        ("POLZA", "polza"),
        ("BLACK_FOREST", "bfl"),
        ("BFL", "bfl"),
        ("FAL", "fal"),
        ("REPLICATE", "replicate"),
        ("GOOGLE", "google"),
        ("GEMINI", "google"),
        ("OPENAI", "openai"),
        ("OPENCODE", "opencode"),
        ("GROQ", "groq"),
        ("XAI", "xai"),
        ("TOGETHER", "together"),
        ("SILICONFLOW", "siliconflow"),
        ("DASHSCOPE", "dashscope"),
    ):
        if token in upper:
            return provider
    return ""


def _is_env_key_name(name: str) -> bool:
    upper = name.upper()
    if upper.startswith(("FLET_", "PYTHON", "PATH", "HOME", "TERM", "ANDROID_")):
        return False
    return bool(
        re.search(r"(API[_-]?KEY|API[_-]?TOKEN|ACCESS[_-]?TOKEN|AUTH[_-]?TOKEN|SECRET[_-]?KEY)$", upper)
        or re.fullmatch(r"(OPENROUTER|POLZA|BFL|FAL|REPLICATE|GOOGLE|GEMINI|OPENAI|OPENCODE|GROQ|XAI|TOGETHER|SILICONFLOW|DASHSCOPE)_(API_)?(KEY|TOKEN)", upper)
    )


def _strip_json_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"(^|\s)//[^\n]*", r"\1", text)


def _parse_dotenv(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        name, value = line.split("=", 1)
        value = value.strip().strip("\"'")
        result[name.strip()] = value
    return result


def _parse_yaml_like(text: str) -> Any:
    """Small indentation-aware YAML subset parser (no external deps)."""
    root: dict[str, Any] = {}
    stack: list[tuple[int, dict[str, Any]]] = [(-1, root)]
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        if line.startswith("- "):
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().strip("\"'")
        value = value.strip()
        while stack and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if not value:
            child: dict[str, Any] = {}
            parent[key] = child
            stack.append((indent, child))
        else:
            if value.startswith(("\"", "'")) and value.endswith(("\"", "'")):
                value = value[1:-1]
            parent[key] = value
    return root


# ---------------------------------------------------------------------------
# Models: quality, price, classification
# ---------------------------------------------------------------------------

QUALITY_IDEAL = "Идеальное"
QUALITY_GREAT = "Отличное"
QUALITY_FAST = "Хорошее (Быстро)"
QUALITY_BASIC = "Базовое"

QUALITY_ORDER = {QUALITY_IDEAL: 0, QUALITY_GREAT: 1, QUALITY_FAST: 2, QUALITY_BASIC: 3}

_QUALITY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (QUALITY_IDEAL, ("pro", "ultra", "max", "veo", "sora", "gen-4", "kling-2")),
    (QUALITY_FAST, ("schnell", "turbo", "flash", "fast", "lite", "mini", "klein")),
    (QUALITY_IDEAL, ("flux-2", "imagen-3", "imagen-4", "gpt-image")),
    (
        QUALITY_GREAT,
        ("dev", "plus", "hd", "standard", "sd3.5-large", "recraft", "ideogram", "luma", "hailuo"),
    ),
)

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

_FAMILY_RULES: tuple[tuple[str, str], ...] = (
    (r"flux", "FLUX"),
    (r"imagen", "Imagen"),
    (r"gemini|nano.?banana", "Gemini"),
    (r"dall.?e", "DALL·E"),
    (r"gpt-image", "GPT Image"),
    (r"sora", "Sora"),
    (r"veo", "Veo"),
    (r"kling", "Kling"),
    (r"runway|gen-?[34]", "Runway"),
    (r"\bwan\b|wanx", "Wan"),
    (r"luma|ray-?2", "Luma"),
    (r"seedance|seedream", "Seedance"),
    (r"midjourney|\bmj\b", "Midjourney"),
    (r"ideogram", "Ideogram"),
    (r"recraft", "Recraft"),
    (r"sdxl|stable.?diffusion|sd3", "Stable Diffusion"),
    (r"hailuo|minimax", "Hailuo"),
    (r"pika", "Pika"),
    (r"hunyuan", "Hunyuan"),
    (r"qwen", "Qwen"),
)

_IMAGE_RE = re.compile(
    r"(?i)\b(image|images|t2i|text-to-image|img2img|inpaint|photoreal|flux|imagen|dall|sdxl|"
    r"stable.?diffusion|midjourney|ideogram|recraft|nano.?banana|seedream|qwen-image)\b"
)
_VIDEO_RE = re.compile(
    r"(?i)\b(video|videos|t2v|i2v|text-to-video|image-to-video|veo|sora|kling|runway|wan|"
    r"luma|ray-?2|seedance|hailuo|pika|hunyuan.?video|minimax.?video)\b"
)
_TEXT_RE = re.compile(r"(?i)\b(chat|instruct|llm|language|completion|reasoning)\b")


@dataclass
class ModelInfo:
    id: str
    name: str
    category: str = "image"
    provider: str = ""
    family: str = ""
    quality: str = ""
    price: str = ""
    price_unit: str = ""
    description: str = ""
    engine: str = ""
    supports_reference: bool = False
    supports_negative: bool = False
    created: int = 0
    tags: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.name or self.id

    @property
    def is_video(self) -> bool:
        return self.category == "video"

    @property
    def is_image(self) -> bool:
        return self.category == "image"

    @property
    def is_text(self) -> bool:
        return self.category == "text"

    @property
    def quality_label(self) -> str:
        if not self.quality:
            self.quality = quality_tier(self.id, self.name, self.family)
        return self.quality

    @property
    def price_label(self) -> str:
        if not self.price:
            self.price, self.price_unit = price_for(
                self.id, self.name, self.family, self.category, self.raw
            )
        return self.price

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "provider": self.provider,
            "family": self.family,
            "quality": self.quality_label,
            "price": self.price_label,
            "price_unit": self.price_unit,
            "description": self.description,
            "engine": self.engine,
            "supports_reference": self.supports_reference,
            "supports_negative": self.supports_negative,
            "created": self.created,
            "tags": list(self.tags),
            "raw": {k: v for k, v in self.raw.items() if isinstance(v, (str, int, float, bool, list))},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ModelInfo":
        return cls(
            id=str(data.get("id", "")),
            name=str(data.get("name", "")),
            category=str(data.get("category", "image")),
            provider=str(data.get("provider", "")),
            family=str(data.get("family", "")),
            quality=str(data.get("quality", "")),
            price=str(data.get("price", "")),
            price_unit=str(data.get("price_unit", "")),
            description=str(data.get("description", "")),
            engine=str(data.get("engine", "")),
            supports_reference=bool(data.get("supports_reference", False)),
            supports_negative=bool(data.get("supports_negative", False)),
            created=int(data.get("created", 0) or 0),
            tags=list(data.get("tags") or []),
            raw=dict(data.get("raw") or {}),
        )


def pretty_name(model_id: str) -> str:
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
    return " ".join(
        part if part.isupper() or any(ch.isdigit() for ch in part) else part.title()
        for part in parts
    )


def family_for(model_id: str, name: str, description: str, category: str) -> str:
    haystack = f"{model_id} {name} {description}"
    for pattern, family in _FAMILY_RULES:
        if re.search(pattern, haystack, re.IGNORECASE):
            return family
    if category in {"image", "video"} and "/" in model_id:
        prefix = model_id.split("/")[0].split(":")[0]
        return pretty_name(prefix)
    return ""


def quality_tier(model_id: str, name: str = "", family: str = "") -> str:
    haystack = f"{model_id} {name} {family}".replace("_", "-")
    for label, tokens in _QUALITY_RULES:
        for token in tokens:
            parts = [re.escape(part) for part in token.split("-")]
            pattern = r"(?<![a-z0-9])" + r"[-_. ]?".join(parts) + r"(?![a-z0-9])"
            if re.search(pattern, haystack, re.IGNORECASE):
                return label
    return QUALITY_BASIC


def classify(item: dict[str, Any], model_id: str) -> str:
    name = str(item.get("name") or item.get("title") or item.get("display_name") or "")
    description = str(item.get("description") or item.get("summary") or "")
    type_text = " ".join(
        str(item.get(key) or "")
        for key in ("type", "category", "task", "model_type", "output_type", "pipeline_tag")
    )
    methods = str(
        item.get("supportedGenerationMethods") or item.get("supported_generation_methods") or ""
    )
    outputs = _modalities(item, output=True)
    haystack = f"{model_id} {name} {description} {type_text} {methods} {' '.join(outputs)}"
    declared = str(item.get("type") or "").strip().lower()
    if declared in {"image", "images", "image-generation", "text-to-image"}:
        return "image"
    if declared in {"video", "videos", "video-generation", "text-to-video", "image-to-video"}:
        return "video"
    if declared in {"chat", "text", "completion", "language", "llm"}:
        if "image" in outputs and "text" not in outputs:
            return "image"
        if "video" in outputs and "text" not in outputs:
            return "video"
        return "text"
    if "video" in outputs:
        return "video"
    if "image" in outputs:
        return "image"
    if "text" in outputs:
        return "text"
    if "predictLongRunning" in methods:
        return "video"
    if _VIDEO_RE.search(haystack):
        return "video"
    if _IMAGE_RE.search(haystack):
        return "image"
    if "generateContent" in methods or _TEXT_RE.search(haystack):
        return "text"
    return "unknown"


def _modalities(item: dict[str, Any], output: bool) -> set[str]:
    found: set[str] = set()
    keys = (
        ("output_modalities", "outputModalities", "outputs", "output")
        if output
        else ("input_modalities", "inputModalities", "inputs", "input")
    )

    def visit(node: Any, depth: int = 0) -> None:
        if depth > 4:
            return
        if isinstance(node, str):
            low = node.lower()
            for token in ("image", "video", "text", "audio"):
                if token in low:
                    found.add(token)
        elif isinstance(node, list):
            for value in node:
                visit(value, depth + 1)
        elif isinstance(node, dict):
            for key, value in node.items():
                if key.lower() in {"type", "modality", "mime_type", "mimetype", "format"}:
                    visit(value, depth + 1)

    for key in keys:
        if key in item:
            visit(item[key])
    architecture = item.get("architecture")
    if isinstance(architecture, dict):
        for key in ("output_modalities", "output", "modality"):
            if key in architecture and output:
                visit(architecture[key])
    return found


def price_for(
    model_id: str,
    name: str,
    family: str,
    category: str,
    raw: dict[str, Any],
) -> tuple[str, str]:
    if _is_free(model_id, name):
        return "Бесплатно", ""
    entry = _find_price_entry(raw)
    if entry is not None:
        amount, currency, hint, duration = entry
        usd, converted = _to_usd(amount, currency)
        unit = "image"
        approximate = converted
        if category == "video":
            if hint == "second" and duration:
                usd = usd / max(1, duration)
                approximate = True
            elif hint == "second":
                pass
            elif duration:
                usd = usd / max(1, duration)
                approximate = True
            elif hint == "video":
                pass
            else:
                hint = "video"
            unit = "second" if hint == "second" or duration else "video"
        if usd > 0:
            return _format_price(usd, approximate=approximate, unit=unit), unit
    haystack = f"{model_id} {name} {family}".replace("_", "-")
    for tokens, value in _PRICE_FALLBACK:
        for token in tokens:
            parts = [re.escape(part) for part in token.split("-")]
            pattern = r"(?<![a-z0-9])" + r"[-_. ]?".join(parts) + r"(?![a-z0-9])"
            if re.search(pattern, haystack, re.IGNORECASE):
                unit = "second" if category == "video" else "image"
                return _format_price(value, approximate=True, unit=unit), unit
    return "По тарифу API", ""


_CURRENCY_RATES = {
    "USD": 1.0,
    "RUB": 0.0125,
    "EUR": 1.08,
    "GBP": 1.27,
    "CNY": 0.14,
    "JPY": 0.0065,
    "KZT": 0.002,
    "UAH": 0.024,
    "BYN": 0.31,
    "TRY": 0.028,
    "INR": 0.012,
    "BRL": 0.18,
}


def _to_usd(amount: float, currency: str) -> tuple[float, bool]:
    code = (currency or "USD").upper()
    rate = _CURRENCY_RATES.get(code)
    if rate is None:
        return amount, False
    return amount * rate, code != "USD"


def _find_price_entry(
    node: Any,
    depth: int = 0,
    currency: str = "",
) -> tuple[float, str, str, int] | None:
    if depth > 8:
        return None
    if isinstance(node, dict):
        current_currency = str(node.get("currency") or currency or "").upper()
        for key, value in node.items():
            norm = re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")
            if norm in {"currency", "conditions"}:
                continue
            if any(bad in norm for bad in ("token", "million", "context", "prompt", "completion")):
                continue
            if not (
                "price" in norm
                or norm.endswith("_cost")
                or norm.startswith("cost_")
                or norm in {"cost", "amount", "per_request", "per_image", "per_second"}
            ):
                continue
            number = _number(value)
            if number is None or not (0 < number < 1_000_000):
                continue
            key_currency = _currency_from_key(norm) or current_currency or "USD"
            hint = ""
            if "second" in norm or norm.endswith("_sec"):
                hint = "second"
            elif "request" in norm or "generation" in norm or "video" in norm:
                hint = "video"
            duration = _duration_from_node(node)
            return number, key_currency, hint, duration
        for value in node.values():
            found = _find_price_entry(value, depth + 1, current_currency)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node[:20]:
            found = _find_price_entry(item, depth + 1, currency)
            if found is not None:
                return found
    return None


def _duration_from_node(node: dict[str, Any]) -> int:
    conditions = node.get("conditions")
    if isinstance(conditions, list):
        for condition in conditions:
            match = re.search(r"duration\s*[=:]\s*(\d+)", str(condition), re.IGNORECASE)
            if match:
                return int(match.group(1))
    for key in ("duration", "duration_seconds", "seconds"):
        value = node.get(key)
        if isinstance(value, (int, float, str)):
            number = _number(value)
            if number:
                return int(number)
    return 0


def _currency_from_key(key: str) -> str:
    for code in ("usd", "rub", "eur", "gbp", "cny", "jpy", "kzt", "uah", "byn", "try", "inr", "brl"):
        if key == code or key.endswith("_" + code) or f"_{code}_" in key:
            return code.upper()
    return ""


def _is_free(model_id: str, name: str) -> bool:
    return bool(re.search(r"(?i)(^|[/:_\- ])(free|gratis|бесплат)", f"{model_id} {name}"))


def _number(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        match = re.search(r"\d+(?:[.,]\d+)?", value)
        if match:
            try:
                return float(match.group(0).replace(",", "."))
            except ValueError:
                return None
    return None


def _format_price(value: float, approximate: bool, unit: str) -> str:
    prefix = "~$" if approximate else "$"
    if value >= 1:
        amount = f"{value:.2f}".rstrip("0").rstrip(".")
    elif value >= 0.1:
        amount = f"{value:.2f}"
    elif value >= 0.01:
        amount = f"{value:.3f}".rstrip("0").rstrip(".")
    else:
        amount = f"{value:.4f}".rstrip("0").rstrip(".")
    suffix = "/сек" if unit == "second" else "/видео" if unit == "video" else ""
    return f"{prefix}{amount}{suffix}"


def build_model(
    item: dict[str, Any],
    provider: str,
    fallback_id: str = "",
) -> ModelInfo | None:
    model_id = str(item.get("id") or item.get("model") or item.get("slug") or fallback_id or "").strip()
    if not model_id:
        owner = str(item.get("owner") or "").strip()
        name = str(item.get("name") or "").strip()
        if owner and name:
            model_id = f"{owner}/{name}"
    if not model_id:
        return None
    if model_id.startswith("models/"):
        model_id = model_id[7:]
    name = str(item.get("name") or item.get("title") or item.get("display_name") or "").strip()
    if not name or name.startswith("models/"):
        name = pretty_name(model_id)
    if name.startswith("models/"):
        name = name[7:]
    description = str(item.get("description") or item.get("summary") or "").strip()
    category = classify(item, model_id)
    family = family_for(model_id, name, description, category)
    quality = quality_tier(model_id, name, family)
    price, unit = price_for(model_id, name, family, category, item)
    reference = bool(
        re.search(
            r"(?i)(kontext|edit|img2img|image-to-image|i2v|reference|redux|controlnet|nano.?banana|gemini)",
            f"{model_id} {name} {description}",
        )
    )
    negative = bool(re.search(r"(?i)(flux|sdxl|stable|dev|schnell)", model_id))
    return ModelInfo(
        id=model_id,
        name=name[:120],
        category=category,
        provider=provider,
        family=family,
        quality=quality,
        price=price,
        price_unit=unit,
        description=description[:600],
        engine=provider,
        supports_reference=reference,
        supports_negative=negative,
        created=int(_number(item.get("created") or item.get("created_at") or 0) or 0),
        raw=item,
    )


# ---------------------------------------------------------------------------
# Fallback catalogue (used when a gateway hides /models or rejects the key)
# ---------------------------------------------------------------------------

_FALLBACK_SPECS: dict[str, list[tuple[str, str, str, bool]]] = {
    "openrouter": [
        ("google/gemini-2.5-flash-image", "image", "Gemini", True),
        ("google/gemini-2.5-flash-image-preview", "image", "Gemini", True),
        ("black-forest-labs/flux-1.1-pro", "image", "FLUX", True),
        ("black-forest-labs/flux-schnell", "image", "FLUX", False),
        ("google/veo-3.0-fast-generate", "video", "Veo", True),
    ],
    "polza": [
        ("google/gemini-2.5-flash-image", "image", "Gemini", True),
        ("black-forest-labs/flux-schnell", "image", "FLUX", False),
        ("black-forest-labs/flux-dev", "image", "FLUX", True),
        ("black-forest-labs/flux-1.1-pro", "image", "FLUX", True),
        ("kling/v2.1-standard", "video", "Kling", True),
        ("kling/v2.1-pro", "video", "Kling", True),
        ("bytedance/seedance-1-lite", "video", "Seedance", True),
        ("google/veo-3.0-fast", "video", "Veo", True),
    ],
    "fal": [
        ("fal-ai/flux/schnell", "image", "FLUX", False),
        ("fal-ai/flux/dev", "image", "FLUX", True),
        ("fal-ai/flux-pro/v1.1", "image", "FLUX", True),
        ("fal-ai/flux-pro/kontext", "image", "FLUX", True),
        ("fal-ai/kling-video/v2/master/text-to-video", "video", "Kling", True),
        ("fal-ai/minimax/video-01", "video", "Hailuo", True),
    ],
    "replicate": [
        ("black-forest-labs/flux-schnell", "image", "FLUX", False),
        ("black-forest-labs/flux-dev", "image", "FLUX", True),
        ("black-forest-labs/flux-1.1-pro", "image", "FLUX", True),
        ("minimax/video-01", "video", "Hailuo", True),
    ],
    "bfl": [
        ("flux-schnell", "image", "FLUX", False),
        ("flux-dev", "image", "FLUX", True),
        ("flux-pro-1.1", "image", "FLUX", True),
        ("flux-kontext-pro", "image", "FLUX", True),
    ],
    "google": [
        ("imagen-4.0-generate-001", "image", "Imagen", False),
        ("imagen-3.0-generate-002", "image", "Imagen", False),
        ("gemini-2.5-flash-image", "image", "Gemini", True),
        ("veo-3.0-fast-generate-001", "video", "Veo", True),
        ("veo-2.0-generate-001", "video", "Veo", True),
    ],
    "openai": [
        ("gpt-image-1", "image", "GPT Image", True),
        ("dall-e-3", "image", "DALL·E", False),
        ("sora-2", "video", "Sora", True),
    ],
    "custom": [
        ("flux-schnell", "image", "FLUX", False),
        ("flux-dev", "image", "FLUX", True),
        ("sdxl", "image", "Stable Diffusion", True),
        ("gpt-image-1", "image", "GPT Image", True),
    ],
}

_TEXT_FALLBACKS = {
    "openrouter": "google/gemini-2.0-flash-001",
    "polza": "openai/gpt-4o-mini",
    "openai": "gpt-4o-mini",
    "google": "gemini-2.0-flash",
    "groq": "llama-3.3-70b-versatile",
    "deepseek": "deepseek-chat",
    "custom": "gpt-4o-mini",
}


def fallback_models(provider: str) -> list[ModelInfo]:
    specs = _FALLBACK_SPECS.get(provider) or _FALLBACK_SPECS["custom"]
    result: list[ModelInfo] = []
    for model_id, category, family, reference in specs:
        result.append(
            ModelInfo(
                id=model_id,
                name=pretty_name(model_id),
                category=category,
                provider=provider,
                family=family,
                quality=quality_tier(model_id, family=family),
                price=price_for(model_id, family, family, category, {})[0],
                price_unit="second" if category == "video" else "image",
                engine=provider,
                supports_reference=reference,
                supports_negative=family in {"FLUX", "Stable Diffusion"},
            )
        )
    return result


# ---------------------------------------------------------------------------
# Model discovery
# ---------------------------------------------------------------------------


@dataclass
class DiscoveryResult:
    credential_id: str
    models: list[ModelInfo]
    errors: list[str] = field(default_factory=list)
    endpoint: str = ""
    from_fallback: bool = False

    @property
    def image_models(self) -> list[ModelInfo]:
        return [item for item in self.models if item.is_image]

    @property
    def video_models(self) -> list[ModelInfo]:
        return [item for item in self.models if item.is_video]

    @property
    def text_models(self) -> list[ModelInfo]:
        return [item for item in self.models if item.is_text]


def auth_headers(cred: Credential) -> dict[str, str]:
    style = cred.auth_style or auth_style_for(cred.provider)
    if style == "fal":
        return {"Authorization": f"Key {cred.key}"}
    if style == "bfl":
        return {"x-key": cred.key}
    if style == "google":
        return {"x-goog-api-key": cred.key}
    return {"Authorization": f"Bearer {cred.key}"}


def _base_headers(cred: Credential) -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
        **auth_headers(cred),
    }
    if cred.provider == "openrouter":
        headers["HTTP-Referer"] = "https://aetherforge.app"
        headers["X-Title"] = "AetherForge Mobile"
    return headers


def model_endpoints(cred: Credential) -> list[str]:
    base = cred.base_url.rstrip("/")
    if not base:
        return []
    provider = cred.provider
    if provider == "google":
        return [f"{base}/models?pageSize=1000"]
    if provider == "fal":
        return ["https://api.fal.ai/v1/models", f"{base}/models"]
    if provider == "replicate":
        return [f"{base}/models"]
    endpoints = [f"{base}/models"]
    if not base.endswith("/v1"):
        host = _host(base)
        if host:
            endpoints.append(f"https://{host}/v1/models")
    if provider == "openrouter":
        endpoints.append(f"{base}/models?category=image")
    return list(dict.fromkeys(endpoints))


def _extract_items(payload: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def visit(node: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(node, list):
            for item in node:
                if isinstance(item, dict) and (
                    item.get("id") or item.get("model") or (item.get("name") and item.get("owner"))
                ):
                    found.append(item)
                elif isinstance(item, (dict, list)):
                    visit(item, depth + 1)
        elif isinstance(node, dict):
            for key, value in node.items():
                if key.lower() in {"data", "models", "items", "results", "objects", "model_list"}:
                    visit(value, depth + 1)

    visit(payload)
    # De-duplicate by id.
    unique: dict[str, dict[str, Any]] = {}
    for item in found:
        model_id = str(item.get("id") or item.get("model") or "")
        if not model_id and item.get("owner") and item.get("name"):
            model_id = f"{item['owner']}/{item['name']}"
        if model_id:
            unique.setdefault(model_id, item)
    return list(unique.values())


async def discover_models(
    cred: Credential,
    timeout: float = 40.0,
    allow_fallback: bool = True,
) -> DiscoveryResult:
    errors: list[str] = []
    models: list[ModelInfo] = []
    endpoint_used = ""
    headers = _base_headers(cred)
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout, connect=20.0),
            follow_redirects=True,
        ) as client:
            for endpoint in model_endpoints(cred):
                try:
                    response = await client.get(endpoint, headers=headers)
                except httpx.HTTPError as exc:
                    errors.append(f"{endpoint}: {type(exc).__name__}")
                    continue
                if response.status_code >= 400:
                    errors.append(f"{endpoint}: HTTP {response.status_code}")
                    continue
                try:
                    payload = response.json()
                except ValueError:
                    errors.append(f"{endpoint}: ответ не JSON")
                    continue
                items = _extract_items(payload)
                for item in items:
                    model = build_model(item, cred.provider)
                    if model and model.category in {"image", "video", "text"}:
                        models.append(model)
                if models:
                    endpoint_used = endpoint
                    break
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{type(exc).__name__}: {exc}")

    if not models and allow_fallback:
        models = fallback_models(cred.provider)
        endpoint_used = "встроенный каталог"

    models = _dedupe_models(models)
    models.sort(
        key=lambda item: (
            0 if item.category == "image" else 1 if item.category == "video" else 2,
            QUALITY_ORDER.get(item.quality_label, 9),
            0 if item.price_label == "Бесплатно" else 1,
            item.name.lower(),
        )
    )
    return DiscoveryResult(
        credential_id=cred.id,
        models=models,
        errors=errors,
        endpoint=endpoint_used,
        from_fallback=not models or endpoint_used == "встроенный каталог",
    )


def _dedupe_models(models: Iterable[ModelInfo]) -> list[ModelInfo]:
    unique: dict[str, ModelInfo] = {}
    for model in models:
        key = model.id
        if key not in unique:
            unique[key] = model
        else:
            previous = unique[key]
            if len(model.description) > len(previous.description):
                unique[key] = model
    return list(unique.values())


def best_text_model(models: Iterable[ModelInfo]) -> ModelInfo | None:
    candidates = [item for item in models if item.is_text]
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
        ):
            if token in text:
                value += weight
        if model.created:
            value += min(10, max(0, (model.created - 1700000000) / 20000000))
        return value

    return max(candidates, key=score)


def text_model_for(cred: Credential, models: Iterable[ModelInfo]) -> str:
    found = best_text_model(models)
    if found:
        return found.id
    return _TEXT_FALLBACKS.get(cred.provider, "")


# ---------------------------------------------------------------------------
# Generation plumbing
# ---------------------------------------------------------------------------

ASPECT_DIMENSIONS = {
    "1:1": (1024, 1024),
    "16:9": (1344, 768),
    "9:16": (768, 1344),
    "4:3": (1152, 864),
    "3:4": (864, 1152),
}
FAL_IMAGE_SIZE = {
    "1:1": "square_hd",
    "16:9": "landscape_16_9",
    "9:16": "portrait_16_9",
    "4:3": "landscape_4_3",
    "3:4": "portrait_4_3",
}
OPENAI_SIZES = {
    "1:1": "1024x1024",
    "16:9": "1536x1024",
    "9:16": "1024x1536",
    "4:3": "1536x1024",
    "3:4": "1024x1536",
}

SUCCESS_STATES = {
    "completed",
    "complete",
    "succeeded",
    "success",
    "ready",
    "done",
    "finished",
    "completed_successfully",
}
FAILURE_STATES = {"failed", "failure", "error", "canceled", "cancelled", "timeout", "rejected"}

_IMAGE_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", ".png", "image/png"),
    (b"\xff\xd8\xff", ".jpg", "image/jpeg"),
    (b"GIF8", ".gif", "image/gif"),
    (b"BM", ".bmp", "image/bmp"),
)
_VIDEO_MAGIC = (
    (b"\x1aE\xdf\xa3", ".webm", "video/webm"),
)


class GenerationError(RuntimeError):
    pass


class GenerationCancelled(GenerationError):
    pass


@dataclass
class GenerationResult:
    files: list[str]
    kind: str
    provider: str
    endpoint: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def path(self) -> str:
        return self.files[0] if self.files else ""


class Generator:
    def __init__(
        self,
        cred: Credential,
        output_dir: str | Path | None = None,
        progress: ProgressCallback | None = None,
        cancel: CancelCheck | None = None,
    ) -> None:
        self.cred = cred
        self.provider = normalize_provider(cred.provider) or provider_from_url(cred.base_url) or "custom"
        self.output_dir = Path(output_dir) if output_dir else gallery_dir()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.progress = progress
        self.cancel = cancel or (lambda: False)

    # -- utilities ------------------------------------------------------
    def _emit(self, message: str, value: int) -> None:
        if self.progress:
            try:
                self.progress(message, max(0, min(100, int(value))))
            except Exception:  # noqa: BLE001
                pass

    def _check_cancel(self) -> None:
        if self.cancel():
            raise GenerationCancelled("Генерация отменена.")

    async def _sleep(self, seconds: float) -> None:
        waited = 0.0
        while waited < seconds:
            self._check_cancel()
            chunk = min(0.25, seconds - waited)
            await asyncio.sleep(chunk)
            waited += chunk

    def _headers(self) -> dict[str, str]:
        return _base_headers(self.cred)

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
        if headers_extra:
            headers.update(headers_extra)
        try:
            response = await client.request(
                method, url, json=json_body, data=data, files=files, headers=headers
            )
        except httpx.HTTPError as exc:
            raise GenerationError(f"Сетевая ошибка: {type(exc).__name__}: {exc}") from exc
        if response.status_code >= 400:
            text = response.text[:700] if response.text else "пустой ответ"
            raise GenerationError(f"HTTP {response.status_code}: {_short_error(text)}")
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError:
            return {"_text": response.text}

    async def _post_with_fallback(
        self,
        client: httpx.AsyncClient,
        url: str,
        body: dict[str, Any],
        minimal: dict[str, Any] | None = None,
    ) -> Any:
        try:
            return await self._request_json(client, "POST", url, json_body=body)
        except GenerationError as exc:
            if minimal is None or "HTTP 400" not in str(exc) and "HTTP 422" not in str(exc):
                raise
            return await self._request_json(client, "POST", url, json_body=minimal)

    # -- public ---------------------------------------------------------
    async def generate(
        self,
        model: ModelInfo,
        prompt: str,
        kind: str | None = None,
        aspect: str = "1:1",
        reference: str | Path | None = None,
        count: int = 1,
        negative: str = "",
        duration: int = 5,
        resolution: str = "720p",
        text_model: str = "",
    ) -> GenerationResult:
        prompt = (prompt or "").strip()
        if not prompt:
            raise GenerationError("Введите описание изображения или видео.")
        kind = kind or ("video" if model.is_video else "image")
        ref_path = Path(reference) if reference else None
        if ref_path and not ref_path.exists():
            raise GenerationError("Файл-референс не найден.")
        self._emit("Подключение к провайдеру…", 4)
        timeout = httpx.Timeout(REQUEST_TIMEOUT, connect=30.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            media = await self._dispatch(
                client,
                model,
                prompt,
                kind,
                aspect,
                ref_path,
                max(1, count),
                negative,
                duration,
                resolution,
                text_model,
            )
            self._check_cancel()
            if not media:
                raise GenerationError("Провайдер не вернул изображение или видео.")
            self._emit("Скачивание результата…", 88)
            files = await self._download_all(client, media, kind, count)
            if not files:
                raise GenerationError("Не удалось сохранить результат. Попробуйте ещё раз.")
            self._emit("Готово", 100)
            return GenerationResult(files=files, kind=kind, provider=self.provider)

    async def enhance(self, prompt: str, model_id: str = "") -> str:
        prompt = (prompt or "").strip()
        if not prompt:
            raise GenerationError("Сначала введите описание.")
        model_id = model_id or _TEXT_FALLBACKS.get(self.provider, "")
        if not model_id:
            raise GenerationError("Для этого провайдера не найден текстовый модель для улучшения промпта.")
        base = self.cred.base_url.rstrip("/")
        system = (
            "You are a prompt engineer for AI image and video generators. "
            "Rewrite the user's idea as one vivid, concrete prompt in English. "
            "Include subject, composition, lighting, lens, style and mood. "
            "Keep it under 120 words. Return only the prompt."
        )
        body = {
            "model": model_id,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.8,
            "max_tokens": 400,
        }
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(90.0, connect=20.0), follow_redirects=True
        ) as client:
            payload = await self._request_json(
                client, "POST", f"{base}/chat/completions", json_body=body
            )
        text = _assistant_text(payload)
        if not text:
            raise GenerationError("Модель не вернула улучшенный промпт.")
        return text.strip().strip('"')

    # -- dispatch -------------------------------------------------------
    async def _dispatch(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        kind: str,
        aspect: str,
        reference: Path | None,
        count: int,
        negative: str,
        duration: int,
        resolution: str,
        text_model: str,
    ) -> list[MediaItem]:
        provider = self.provider
        if provider == "polza":
            return await self._polza(client, model, prompt, kind, aspect, reference, count, negative, duration, resolution)
        if provider == "fal":
            return await self._fal(client, model, prompt, kind, aspect, reference, count, negative, duration)
        if provider == "replicate":
            return await self._replicate(client, model, prompt, kind, aspect, reference, count, negative, duration)
        if provider == "bfl" and kind == "image":
            return await self._bfl(client, model, prompt, aspect, reference, count, negative)
        if provider == "google":
            return await self._google(client, model, prompt, kind, aspect, reference, count, negative, duration)
        if provider == "openrouter" and kind == "image":
            return await self._chat_image(client, model, prompt, aspect, reference, count)
        if provider == "openai" and kind == "image":
            return await self._openai_image(client, model, prompt, aspect, reference, count, negative)
        if kind == "video":
            return await self._generic_video(
                client, model, prompt, aspect, reference, duration, resolution, negative
            )
        return await self._compatible_image(
            client, model, prompt, aspect, reference, count, negative
        )

    # -- OpenAI-compatible images --------------------------------------
    async def _openai_image(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        aspect: str,
        reference: Path | None,
        count: int,
        negative: str,
    ) -> list[MediaItem]:
        base = self.cred.base_url.rstrip("/")
        size = OPENAI_SIZES.get(aspect, "1024x1024")
        is_gpt = "gpt-image" in model.id.lower()
        full_prompt = _with_negative(prompt, negative, model.supports_negative)
        if reference:
            self._emit("Передача референса…", 12)
            mime = mimetypes.guess_type(reference.name)[0] or "image/png"
            data = reference.read_bytes()
            try:
                payload = await self._request_json(
                    client,
                    "POST",
                    f"{base}/images/edits",
                    data={
                        "model": model.id,
                        "prompt": full_prompt,
                        "n": str(max(1, count)),
                        "size": size,
                    },
                    files={"image": (reference.name, data, mime)},
                )
                found = extract_media(payload, "image")
                if found:
                    return found
            except GenerationError:
                pass
            data_url = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
            payload = await self._post_with_fallback(
                client,
                f"{base}/images/edits",
                {"model": model.id, "prompt": full_prompt, "image": data_url, "n": count},
                minimal={"model": model.id, "prompt": full_prompt, "image": data_url},
            )
            found = extract_media(payload, "image")
            if found:
                return found
        body: dict[str, Any] = {
            "model": model.id,
            "prompt": full_prompt,
            "n": max(1, count),
            "size": size,
        }
        if not is_gpt:
            body["response_format"] = "b64_json"
        self._emit("OpenAI · генерация изображения…", 18)
        payload = await self._post_with_fallback(
            client,
            f"{base}/images/generations",
            body,
            minimal={"model": model.id, "prompt": full_prompt},
        )
        return extract_media(payload, "image")

    async def _compatible_image(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        aspect: str,
        reference: Path | None,
        count: int,
        negative: str,
    ) -> list[MediaItem]:
        base = self.cred.base_url.rstrip("/")
        width, height = ASPECT_DIMENSIONS.get(aspect, (1024, 1024))
        size = f"{width}x{height}"
        full_prompt = _with_negative(prompt, negative, model.supports_negative)
        body: dict[str, Any] = {
            "model": model.id,
            "prompt": full_prompt,
            "n": max(1, count),
            "size": size,
            "aspect_ratio": aspect,
            "response_format": "b64_json",
        }
        if model.supports_negative and negative:
            body["negative_prompt"] = negative
        if reference:
            mime = mimetypes.guess_type(reference.name)[0] or "image/png"
            encoded = base64.b64encode(reference.read_bytes()).decode("ascii")
            body["image"] = f"data:{mime};base64,{encoded}"
        self._emit("Отправка запроса…", 12)
        try:
            payload = await self._post_with_fallback(
                client,
                f"{base}/images/generations",
                body,
                minimal={"model": model.id, "prompt": full_prompt},
            )
            found = extract_media(payload, "image")
            if found:
                return found
        except GenerationError:
            found = []
        # Some compatible gateways expose image models only through chat.
        for _ in range(max(1, count)):
            try:
                payload = await self._chat_payload(
                    client, model, _aspect_prompt(full_prompt, aspect), aspect, reference, with_config=True
                )
            except GenerationError:
                break
            found = extract_media(payload, "image")
            if found:
                return found
        raise GenerationError(f"Шлюз {base} не вернул изображение. Проверьте модель и ключ.")

    async def _chat_image(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        aspect: str,
        reference: Path | None,
        count: int,
    ) -> list[MediaItem]:
        collected: list[MediaItem] = []
        for index in range(max(1, count)):
            self._emit(f"OpenRouter · изображение {index + 1}/{count}…", 12 + index * 8)
            supports_config = bool(
                re.search(r"(?i)(gemini|nano.?banana|image)", f"{model.id} {model.name}")
            )
            payload = await self._chat_payload(
                client,
                model,
                _aspect_prompt(prompt, aspect),
                aspect,
                reference,
                with_config=supports_config,
            )
            found = extract_media(payload, "image")
            if not found:
                text = _assistant_text(payload)
                raise GenerationError(
                    "Модель ответила текстом вместо изображения" + (f": {text[:200]}" if text else ".")
                )
            collected.extend(found)
        return collected

    async def _chat_payload(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        aspect: str,
        reference: Path | None,
        *,
        with_config: bool,
    ) -> Any:
        base = self.cred.base_url.rstrip("/")
        content: Any = prompt
        if reference:
            mime = mimetypes.guess_type(reference.name)[0] or "image/png"
            encoded = base64.b64encode(reference.read_bytes()).decode("ascii")
            content = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}},
            ]
        variants: list[dict[str, Any]] = []
        if with_config:
            variants.append(
                {
                    "model": model.id,
                    "messages": [{"role": "user", "content": content}],
                    "modalities": ["image", "text"],
                    "image_config": {"aspect_ratio": aspect},
                }
            )
        variants.append(
            {
                "model": model.id,
                "messages": [{"role": "user", "content": content}],
                "modalities": ["image", "text"],
            }
        )
        variants.append({"model": model.id, "messages": [{"role": "user", "content": content}]})
        last_error = ""
        for body in variants:
            try:
                return await self._request_json(
                    client, "POST", f"{base}/chat/completions", json_body=body
                )
            except GenerationError as exc:
                last_error = str(exc)
                if "HTTP 400" in last_error or "HTTP 404" in last_error or "HTTP 422" in last_error:
                    continue
                raise
        raise GenerationError(last_error or "Chat-модель не вернула изображение.")

    # -- Polza Media API ------------------------------------------------
    async def _polza(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        kind: str,
        aspect: str,
        reference: Path | None,
        count: int,
        negative: str,
        duration: int,
        resolution: str,
    ) -> list[MediaItem]:
        base = self.cred.base_url.rstrip("/")
        full_prompt = _with_negative(prompt, negative, False)
        payload: dict[str, Any] = {"prompt": full_prompt, "aspect_ratio": aspect}
        if reference:
            mime = mimetypes.guess_type(reference.name)[0] or "image/png"
            encoded = base64.b64encode(reference.read_bytes()).decode("ascii")
            payload["images"] = [{"type": "base64", "data": f"data:{mime};base64,{encoded}"}]
        if kind == "video":
            payload["duration"] = str(max(1, duration))
            payload["resolution"] = resolution
        else:
            payload["max_images"] = max(1, min(4, count))
        body = {"model": model.id, "input": payload}
        self._emit("Polza · постановка задачи…", 12)
        try:
            response = await self._post_with_fallback(
                client, f"{base}/media", body, minimal={"model": model.id, "input": {"prompt": full_prompt}}
            )
        except GenerationError:
            response = await self._post_with_fallback(
                client,
                f"{base}/media",
                {"model": model.id, "prompt": full_prompt, "aspect_ratio": aspect},
                minimal={"model": model.id, "prompt": full_prompt},
            )
        direct = extract_media(response, kind)
        if direct:
            return direct
        task_id = _find_value(response, {"id", "task_id", "media_id", "generation_id"})
        if not task_id:
            raise GenerationError("Polza не вернула идентификатор задачи.")
        poll_url = f"{base}/media/{task_id}"
        final = await self._poll(client, poll_url, kind, "Polza · рендер")
        return extract_media(final, kind)

    # -- fal queue ------------------------------------------------------
    async def _fal(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        kind: str,
        aspect: str,
        reference: Path | None,
        count: int,
        negative: str,
        duration: int,
    ) -> list[MediaItem]:
        queue = "https://queue.fal.run"
        host = _host(self.cred.base_url)
        if host and "fal.run" in host:
            queue = f"https://{host}"
        endpoint = f"{queue}/{model.id.lstrip('/')}"
        full_prompt = _with_negative(prompt, negative, model.supports_negative)
        body: dict[str, Any] = {"prompt": full_prompt}
        if kind == "image":
            body["num_images"] = max(1, count)
            if model.family == "FLUX":
                body["image_size"] = FAL_IMAGE_SIZE.get(aspect, "square_hd")
            else:
                body["aspect_ratio"] = aspect
        else:
            body["aspect_ratio"] = aspect
            body["duration"] = str(max(1, duration))
        if reference:
            mime = mimetypes.guess_type(reference.name)[0] or "image/png"
            encoded = base64.b64encode(reference.read_bytes()).decode("ascii")
            body["image_url"] = f"data:{mime};base64,{encoded}"
        self._emit("fal · постановка в очередь…", 12)
        response = await self._post_with_fallback(
            client, endpoint, body, minimal={"prompt": full_prompt}
        )
        direct = extract_media(response, kind)
        if direct:
            return direct
        request_id = response.get("request_id") if isinstance(response, dict) else None
        status_url = response.get("status_url") if isinstance(response, dict) else None
        response_url = response.get("response_url") if isinstance(response, dict) else None
        if not status_url and request_id:
            status_url = f"{endpoint}/requests/{request_id}/status"
        if not response_url and request_id:
            response_url = f"{endpoint}/requests/{request_id}"
        if not status_url:
            return extract_media(response, kind)
        started = time.time()
        while True:
            self._check_cancel()
            if time.time() - started > MAX_POLL_SECONDS:
                raise GenerationError("fal: превышено время ожидания.")
            status_payload = await self._request_json(client, "GET", str(status_url))
            state = _status_of(status_payload)
            self._emit(
                f"fal · {_queue_label(state)}",
                20 + min(60, int((time.time() - started) / MAX_POLL_SECONDS * 60)),
            )
            if state in FAILURE_STATES:
                raise GenerationError(_payload_error(status_payload) or "fal: задача завершилась с ошибкой.")
            if state in SUCCESS_STATES:
                final_url = status_payload.get("response_url") if isinstance(status_payload, dict) else None
                final = await self._request_json(client, "GET", str(final_url or response_url or status_url))
                found = extract_media(final, kind)
                if not found and response_url and final_url != response_url:
                    final = await self._request_json(client, "GET", str(response_url))
                    found = extract_media(final, kind)
                if not found:
                    raise GenerationError("fal завершил задачу без медиафайла.")
                return found
            await self._sleep(POLL_INTERVAL)

    # -- Replicate ------------------------------------------------------
    async def _replicate(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        kind: str,
        aspect: str,
        reference: Path | None,
        count: int,
        negative: str,
        duration: int,
    ) -> list[MediaItem]:
        base = self.cred.base_url.rstrip("/")
        payload: dict[str, Any] = {"prompt": _with_negative(prompt, negative, False)}
        payload["num_outputs" if kind == "image" else "num_frames"] = max(1, count) if kind == "image" else 1
        payload["aspect_ratio"] = aspect
        if kind == "video":
            payload["duration"] = max(1, duration)
        if reference:
            image_url = await self._replicate_upload(client, reference)
            payload["image"] = image_url
        version = str(model.raw.get("version") or "")
        self._emit("Replicate · запуск…", 12)
        if version:
            endpoint = f"{base}/predictions"
            body = {"version": version, "input": payload}
        else:
            endpoint = f"{base}/models/{model.id.split(':', 1)[0]}/predictions"
            body = {"input": payload}
        response = await self._request_json(
            client, "POST", endpoint, json_body=body, headers_extra={"Prefer": "wait=60"}
        )
        direct = extract_media(response, kind)
        if direct:
            return direct
        urls = response.get("urls") if isinstance(response, dict) else None
        poll_url = (urls or {}).get("get") if isinstance(urls, dict) else None
        if not poll_url:
            task_id = response.get("id") if isinstance(response, dict) else None
            if task_id:
                poll_url = f"{base}/predictions/{task_id}"
        if not poll_url:
            raise GenerationError("Replicate не вернул ссылку на задачу.")
        final = await self._poll(client, str(poll_url), kind, "Replicate · рендер")
        return extract_media(final, kind)

    async def _replicate_upload(self, client: httpx.AsyncClient, path: Path) -> str:
        mime = mimetypes.guess_type(path.name)[0] or "image/png"
        payload = await self._request_json(
            client,
            "POST",
            f"{self.cred.base_url.rstrip('/')}/files",
            files={"file": (path.name, path.read_bytes(), mime)},
        )
        urls = payload.get("urls") if isinstance(payload, dict) else None
        url = urls.get("get") if isinstance(urls, dict) else None
        if not url:
            raise GenerationError("Replicate не принял референс.")
        return str(url)

    # -- Black Forest Labs ---------------------------------------------
    async def _bfl(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        aspect: str,
        reference: Path | None,
        count: int,
        negative: str,
    ) -> list[MediaItem]:
        base = self.cred.base_url.rstrip("/")
        host = _host(base)
        if host in {"bfl.ai", "www.bfl.ai"}:
            base = "https://api.bfl.ai/v1"
        elif host == "api.bfl.ai" and not base.endswith("/v1"):
            base = f"{base}/v1"
        width, height = ASPECT_DIMENSIONS.get(aspect, (1024, 1024))
        width = max(256, min(1920, (width // 16) * 16))
        height = max(256, min(1920, (height // 16) * 16))
        model_id = model.id.split("/", 1)[-1]
        endpoint = f"{base}/{model_id}"
        collected: list[MediaItem] = []
        for index in range(max(1, count)):
            body: dict[str, Any] = {
                "prompt": _with_negative(prompt, negative, model.supports_negative),
                "width": width,
                "height": height,
                "output_format": "png",
            }
            if reference:
                mime = mimetypes.guess_type(reference.name)[0] or "image/png"
                body["input_image"] = base64.b64encode(reference.read_bytes()).decode("ascii")
                body["input_image_mime"] = mime
            self._emit(f"BFL · изображение {index + 1}/{count}…", 12 + index * 8)
            response = await self._post_with_fallback(
                client,
                endpoint,
                body,
                minimal={"prompt": body["prompt"], "width": width, "height": height},
            )
            poll_url = response.get("polling_url") or response.get("pollingUrl") if isinstance(response, dict) else None
            if not poll_url and isinstance(response, dict):
                task_id = response.get("id") or response.get("task_id")
                if task_id:
                    poll_url = f"{base}/get_result?id={task_id}"
            if not poll_url:
                found = extract_media(response, "image")
                if found:
                    collected.extend(found)
                    continue
                raise GenerationError("BFL не вернул polling URL.")
            final = await self._poll(client, str(poll_url), "image", f"BFL · ожидание {index + 1}/{count}")
            found = extract_media(final, "image")
            if found:
                collected.extend(found)
        return collected

    # -- Google ---------------------------------------------------------
    async def _google(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        kind: str,
        aspect: str,
        reference: Path | None,
        count: int,
        negative: str,
        duration: int,
    ) -> list[MediaItem]:
        base = self.cred.base_url.rstrip("/")
        model_id = model.id
        full_prompt = _with_negative(prompt, negative, model.supports_negative)
        if kind == "video" or "veo" in model_id.lower() or model.category == "video":
            endpoint = f"{base}/models/{model_id}:predictLongRunning"
            body = {
                "instances": [{"prompt": full_prompt}],
                "parameters": {
                    "aspectRatio": aspect,
                    "durationSeconds": max(1, duration),
                    "resolution": "720p",
                },
            }
            self._emit("Google Veo · запуск рендера…", 12)
            response = await self._post_with_fallback(
                client, endpoint, body, minimal={"instances": [{"prompt": full_prompt}]}
            )
            operation = response.get("name") if isinstance(response, dict) else None
            if operation:
                final = await self._poll(client, f"{base}/{operation}", "video", "Veo · рендер")
            else:
                final = response
            return extract_media(final, "video")

        methods = " ".join(str(x) for x in (model.raw.get("supportedGenerationMethods") or [])).lower()
        is_imagen = "imagen" in model_id.lower() or "predict" in methods
        if is_imagen:
            endpoint = f"{base}/models/{model_id}:predict"
            body = {
                "instances": [{"prompt": full_prompt}],
                "parameters": {
                    "sampleCount": max(1, min(4, count)),
                    "aspectRatio": aspect,
                    "personGeneration": "allow_adult",
                },
            }
            if reference:
                mime = mimetypes.guess_type(reference.name)[0] or "image/png"
                body["instances"][0]["image"] = {
                    "bytesBase64Encoded": base64.b64encode(reference.read_bytes()).decode("ascii"),
                    "mimeType": mime,
                }
            self._emit("Google Imagen · запрос…", 14)
            payload = await self._post_with_fallback(
                client,
                endpoint,
                body,
                minimal={"instances": [{"prompt": full_prompt}], "parameters": {"aspectRatio": aspect}},
            )
            return extract_media(payload, "image")

        endpoint = f"{base}/models/{model_id}:generateContent"
        parts: list[dict[str, Any]] = [{"text": _aspect_prompt(full_prompt, aspect)}]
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
        self._emit("Google Gemini · запрос…", 14)
        try:
            payload = await self._request_json(client, "POST", endpoint, json_body=body)
        except GenerationError as exc:
            if "HTTP 400" not in str(exc) and "HTTP 422" not in str(exc):
                raise
            body["generationConfig"].pop("imageConfig", None)
            payload = await self._request_json(client, "POST", endpoint, json_body=body)
        return extract_media(payload, "image")

    # -- generic video --------------------------------------------------
    async def _generic_video(
        self,
        client: httpx.AsyncClient,
        model: ModelInfo,
        prompt: str,
        aspect: str,
        reference: Path | None,
        duration: int,
        resolution: str,
        negative: str,
    ) -> list[MediaItem]:
        base = self.cred.base_url.rstrip("/")
        body: dict[str, Any] = {
            "model": model.id,
            "prompt": _with_negative(prompt, negative, False),
            "aspect_ratio": aspect,
            "duration": max(1, duration),
            "resolution": resolution,
        }
        if reference:
            mime = mimetypes.guess_type(reference.name)[0] or "image/png"
            body["image"] = f"data:{mime};base64,{base64.b64encode(reference.read_bytes()).decode('ascii')}"
        endpoints = [
            f"{base}/videos/generations",
            f"{base}/video/generations",
            f"{base}/videos",
            f"{base}/generate/video",
            f"{base}/video/generate",
        ]
        last_error = ""
        for endpoint in endpoints:
            self._emit(f"Запуск видео · {endpoint.rsplit('/', 1)[-1]}…", 12)
            try:
                response = await self._post_with_fallback(
                    client,
                    endpoint,
                    body,
                    minimal={"model": model.id, "prompt": body["prompt"]},
                )
            except GenerationError as exc:
                last_error = str(exc)
                continue
            direct = extract_media(response, "video")
            if direct:
                return direct
            poll_url = _poll_url_for(response, endpoint)
            if poll_url:
                final = await self._poll(client, poll_url, "video", "Видео · рендер")
                found = extract_media(final, "video")
                if found:
                    return found
        # Last resort: video through chat completions.
        try:
            payload = await self._request_json(
                client,
                "POST",
                f"{base}/chat/completions",
                json_body={
                    "model": model.id,
                    "messages": [{"role": "user", "content": _aspect_prompt(prompt, aspect)}],
                },
            )
            found = extract_media(payload, "video")
            if found:
                return found
        except GenerationError as exc:
            last_error = str(exc)
        raise GenerationError(
            last_error or "Не найден endpoint генерации видео. Проверьте модель и Base URL."
        )

    # -- polling --------------------------------------------------------
    async def _poll(
        self,
        client: httpx.AsyncClient,
        url: str,
        kind: str,
        label: str,
    ) -> Any:
        started = time.time()
        last: Any = {}
        while True:
            self._check_cancel()
            if time.time() - started > MAX_POLL_SECONDS:
                raise GenerationError(f"{label}: превышено время ожидания.")
            payload = await self._request_json(client, "GET", url)
            last = payload
            state = _status_of(payload)
            self._emit(
                f"{label} · {_queue_label(state)}",
                20 + min(60, int((time.time() - started) / MAX_POLL_SECONDS * 60)),
            )
            if state in FAILURE_STATES:
                raise GenerationError(_payload_error(payload) or f"{label}: задача завершилась с ошибкой.")
            media = extract_media(payload, kind)
            if state in SUCCESS_STATES or (media and not state):
                if media:
                    return payload
                if state in SUCCESS_STATES:
                    raise GenerationError(f"{label}: готово, но медиафайл не найден.")
            next_url = _next_poll_url(payload)
            if next_url and next_url != url:
                url = next_url
            await self._sleep(POLL_INTERVAL)
            if time.time() - started > MAX_POLL_SECONDS:
                raise GenerationError(f"{label}: превышено время ожидания. Последний статус: {last}")

    # -- downloading ----------------------------------------------------
    async def _download_all(
        self,
        client: httpx.AsyncClient,
        items: list["MediaItem"],
        kind: str,
        count: int,
    ) -> list[str]:
        files: list[str] = []
        for index, item in enumerate(items[: max(1, count)]):
            self._check_cancel()
            data: bytes | None = item.data
            if data is None and item.url:
                data = await self._download(client, item.url)
            if not data:
                continue
            ext = item.extension or _extension_for(data, kind)
            name = f"{time.strftime('%Y%m%d-%H%M%S')}-{index + 1}{ext}"
            path = self.output_dir / name
            try:
                path.write_bytes(data)
            except OSError as exc:
                raise GenerationError(f"Не удалось сохранить файл: {exc}") from exc
            files.append(str(path))
        return files

    async def _download(self, client: httpx.AsyncClient, url: str) -> bytes | None:
        headers = {"User-Agent": USER_AGENT}
        url_host = _host(url)
        if url_host and url_host == _host(self.cred.base_url):
            headers.update(auth_headers(self.cred))
        elif self.provider == "google" and url_host and "googleapis.com" in url_host:
            headers.update(auth_headers(self.cred))
        try:
            response = await client.get(url, headers=headers, follow_redirects=True, timeout=DOWNLOAD_TIMEOUT)
        except httpx.HTTPError:
            return None
        if response.status_code >= 400:
            return None
        if len(response.content) > 250 * 1024 * 1024:
            raise GenerationError("Файл больше 250 МБ.")
        return response.content


# ---------------------------------------------------------------------------
# Media extraction
# ---------------------------------------------------------------------------

@dataclass
class MediaItem:
    url: str = ""
    data: bytes | None = None
    mime: str = ""
    extension: str = ""


_SKIP_KEYS = {
    "pollingurl",
    "statusurl",
    "responseurl",
    "webhook",
    "webhookurl",
    "prompt",
    "negativeprompt",
    "text",
    "message",
    "error",
    "input",
    "imageurlinput",
}
_MEDIA_KEYS = {
    "url",
    "uri",
    "image",
    "images",
    "imageurl",
    "video",
    "videos",
    "videourl",
    "sample",
    "output",
    "outputs",
    "result",
    "results",
    "file",
    "files",
    "b64json",
    "base64",
    "bytesbase64encoded",
    "data",
    "src",
    "media",
    "gallery",
}
_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif")
_VIDEO_EXT = (".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v")


def extract_media(payload: Any, kind: str = "image") -> list[MediaItem]:
    found: list[MediaItem] = []
    seen: set[str] = set()

    def add(item: MediaItem) -> None:
        signature = item.url or (hashlib.sha1(item.data or b"").hexdigest() if item.data else "")
        if not signature or signature in seen:
            return
        seen.add(signature)
        found.append(item)

    def visit(node: Any, key: str = "", depth: int = 0) -> None:
        if depth > 14:
            return
        if isinstance(node, dict):
            for child_key, value in node.items():
                visit(value, str(child_key), depth + 1)
            return
        if isinstance(node, list):
            for value in node:
                visit(value, key, depth + 1)
            return
        if not isinstance(node, str):
            return
        text = node.strip()
        if not text:
            return
        norm_key = _norm_key_name(key)
        if norm_key in _SKIP_KEYS:
            return
        if text.startswith("data:"):
            match = re.match(r"data:([^;,]+);base64,(.+)", text, re.DOTALL)
            if match:
                try:
                    raw = base64.b64decode(match.group(2), validate=False)
                except ValueError:
                    return
                detected = _detect(raw)
                if detected and detected[0] == kind:
                    add(MediaItem(data=raw, mime=detected[1], extension=detected[2]))
            return
        if text.startswith(("http://", "https://")):
            lower = text.lower().split("?")[0]
            is_video = lower.endswith(_VIDEO_EXT)
            is_image = lower.endswith(_IMAGE_EXT)
            hinted = norm_key in _MEDIA_KEYS or norm_key.endswith("url") or norm_key.endswith("uri")
            if kind == "video":
                if is_image and not is_video:
                    return
                if is_video or hinted:
                    add(MediaItem(url=text))
            else:
                if is_video and not is_image:
                    return
                if is_image or hinted:
                    add(MediaItem(url=text))
            return
        if norm_key in {"b64json", "base64", "bytesbase64encoded", "data"} or (
            len(text) > 400 and _looks_base64(text)
        ):
            try:
                raw = base64.b64decode(text, validate=False)
            except ValueError:
                return
            detected = _detect(raw)
            if detected and detected[0] == kind:
                add(MediaItem(data=raw, mime=detected[1], extension=detected[2]))
            return
        # Some chat models put a markdown image in the assistant text.
        for match in re.finditer(r"!\[[^\]]*\]\((https?://[^)\s]+)\)", text):
            visit(match.group(1), "image_url", depth + 1)

    visit(payload)
    return found


def _detect(data: bytes) -> tuple[str, str, str] | None:
    for magic, ext, mime in _IMAGE_MAGIC:
        if data.startswith(magic):
            return "image", mime, ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image", "image/webp", ".webp"
    if data[:4] in {b"ftyp", b"moov", b"mdat", b"wide", b"free"}:
        return "video", "video/mp4", ".mp4"
    if len(data) > 12 and data[4:8] == b"ftyp":
        return "video", "video/mp4", ".mp4"
    for magic, ext, mime in _VIDEO_MAGIC:
        if data.startswith(magic):
            return "video", mime, ext
    if data[:4] == b"\x1aE\xdf\xa3":
        return "video", "video/webm", ".webm"
    return None


def _extension_for(data: bytes, kind: str) -> str:
    detected = _detect(data)
    if detected:
        return detected[2]
    return ".mp4" if kind == "video" else ".png"


def _looks_base64(text: str) -> bool:
    sample = text[:400]
    return bool(re.fullmatch(r"[A-Za-z0-9+/=\s]+", sample or "x"))


def _find_value(node: Any, names: set[str], depth: int = 0) -> Any:
    if depth > 6:
        return None
    if isinstance(node, dict):
        for key, value in node.items():
            if key.lower() in names and isinstance(value, (str, int)):
                return value
        for value in node.values():
            found = _find_value(value, names, depth + 1)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node[:20]:
            found = _find_value(item, names, depth + 1)
            if found is not None:
                return found
    return None


def _status_of(payload: Any, depth: int = 0) -> str:
    if depth > 6:
        return ""
    if isinstance(payload, dict):
        for key in ("status", "state", "request_status", "job_status", "task_status"):
            value = payload.get(key)
            if isinstance(value, str):
                return value.strip().lower()
        for value in payload.values():
            found = _status_of(value, depth + 1)
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload[:10]:
            found = _status_of(item, depth + 1)
            if found:
                return found
    return ""


def _queue_label(status: str) -> str:
    mapping = {
        "in_queue": "в очереди",
        "queued": "в очереди",
        "pending": "в очереди",
        "processing": "рендер",
        "running": "рендер",
        "in_progress": "рендер",
        "starting": "запуск",
        "completed": "готово",
        "succeeded": "готово",
        "success": "готово",
        "ready": "готово",
        "failed": "ошибка",
        "error": "ошибка",
    }
    return mapping.get(status, status or "ожидание")


def _payload_error(payload: Any) -> str:
    if isinstance(payload, dict):
        for key in ("error", "message", "detail", "reason"):
            value = payload.get(key)
            if isinstance(value, str):
                return value[:500]
            if isinstance(value, dict):
                nested = value.get("message") or value.get("detail")
                if isinstance(nested, str):
                    return nested[:500]
    return ""


def _next_poll_url(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in ("poll_url", "polling_url", "status_url", "urls"):
        value = payload.get(key)
        if isinstance(value, str) and value.startswith("http"):
            return value
        if isinstance(value, dict):
            for nested in ("get", "poll", "status"):
                if isinstance(value.get(nested), str):
                    return value[nested]
    return ""


def _poll_url_for(payload: Any, endpoint: str) -> str:
    direct = _next_poll_url(payload)
    if direct:
        return direct
    task_id = _find_value(payload, {"id", "task_id", "job_id", "generation_id", "request_id"})
    if not task_id:
        return ""
    return f"{endpoint.rstrip('/')}/{task_id}"


def _assistant_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if isinstance(message, dict):
            content = message.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                chunks = [
                    part.get("text", "")
                    for part in content
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                ]
                return " ".join(chunks).strip()
    candidates = payload.get("candidates")
    if isinstance(candidates, list) and candidates:
        parts = (
            candidates[0].get("content", {}).get("parts", [])
            if isinstance(candidates[0], dict)
            else []
        )
        return " ".join(part.get("text", "") for part in parts if isinstance(part, dict)).strip()
    text = payload.get("_text")
    return text if isinstance(text, str) else ""


def _short_error(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text[:500] + ("…" if len(text) > 500 else "")


def _with_negative(prompt: str, negative: str, supported: bool) -> str:
    prompt = prompt.strip()
    if supported and negative.strip():
        return f"{prompt}. Avoid: {negative.strip()}"
    return prompt


def _aspect_prompt(prompt: str, aspect: str) -> str:
    clean = prompt.strip()
    if not aspect or aspect == "1:1":
        return clean
    return f"{clean}. Composition with {aspect} aspect ratio."


# ---------------------------------------------------------------------------
# Prompt enhancement convenience
# ---------------------------------------------------------------------------


async def enhance_prompt(cred: Credential, prompt: str, model_id: str = "") -> str:
    return await Generator(cred).enhance(prompt, model_id)


# ---------------------------------------------------------------------------
# Android gallery / sharing helpers
# ---------------------------------------------------------------------------


def _android_activity():
    try:
        from jnius import autoclass  # type: ignore

        host = os.environ.get("MAIN_ACTIVITY_HOST_CLASS_NAME", "")
        if host:
            return autoclass(host).mActivity
        # Fallback used by some Flet/serious_python builds.
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        return PythonActivity.mActivity
    except Exception:  # noqa: BLE001 - desktop / unsupported runtime
        return None


def _android_sdk() -> int:
    try:
        from jnius import autoclass  # type: ignore

        return int(autoclass("android.os.Build$VERSION").SDK_INT)
    except Exception:  # noqa: BLE001
        return 0


def _android_permission_granted(permission: str) -> bool:
    activity = _android_activity()
    if activity is None:
        return True
    try:
        # PackageManager.PERMISSION_GRANTED == 0
        return int(activity.checkSelfPermission(permission)) == 0
    except Exception:  # noqa: BLE001 - assume granted and let the write decide
        return True


def android_runtime_permissions() -> list[str]:
    """Dangerous permissions that must be requested at runtime on this device.

    Android 10+ saves through MediaStore and needs none; Android 8-9 needs
    WRITE_EXTERNAL_STORAGE to publish into Pictures/Movies.
    """
    if _android_activity() is None:
        return []
    sdk = _android_sdk()
    if sdk and sdk <= 28:
        write = "android.permission.WRITE_EXTERNAL_STORAGE"
        if not _android_permission_granted(write):
            return [write]
    return []


def request_android_permissions() -> None:
    """Ask for the legacy storage permission (no-op on desktop / Android 10+)."""
    activity = _android_activity()
    missing = android_runtime_permissions()
    if activity is None or not missing:
        return
    try:
        activity.requestPermissions(missing, 1001)
    except Exception:  # noqa: BLE001 - the save action will show the error
        pass


def android_all_files_access() -> bool:
    """Whether the app can read arbitrary files in shared storage.

    Android 11 (API 30) scoped storage hides Download/Documents/Termux from
    apps that did not receive MANAGE_EXTERNAL_STORAGE, so key harvesting can
    only see them after the user enables "All files access" in the system
    settings.
    """
    if _android_activity() is None:
        return True
    if _android_sdk() < 30:
        return True
    try:
        from jnius import autoclass  # type: ignore

        Environment = autoclass("android.os.Environment")
        return bool(Environment.isExternalStorageManager())
    except Exception:  # noqa: BLE001 - assume granted and let the scan decide
        return True


def request_all_files_access() -> bool:
    """Open the system screen where the user grants "All files access"."""
    activity = _android_activity()
    if activity is None or _android_sdk() < 30:
        return False
    try:
        from jnius import autoclass  # type: ignore

        Intent = autoclass("android.content.Intent")
        Settings = autoclass("android.provider.Settings")
        Uri = autoclass("android.net.Uri")
        intent = Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION)
        intent.setData(Uri.parse("package:" + str(activity.getPackageName())))
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        activity.startActivity(intent)
        return True
    except Exception:  # noqa: BLE001 - settings screen may not exist
        return False


def _public_dir(kind: str) -> Path:
    base = Path("/storage/emulated/0")
    if not base.exists():
        base = Path(os.path.expanduser("~"))
    folder = "Movies" if kind == "video" else "Pictures"
    target = base / folder / "AetherForge"
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        target = app_data_dir() / folder / "AetherForge"
        target.mkdir(parents=True, exist_ok=True)
    return target


def save_to_gallery(path: str | Path, kind: str = "image") -> str:
    """Publish a generated file to the phone gallery.

    Returns a human readable location. Raises OSError on failure.
    """
    source = Path(path)
    if not source.exists():
        raise OSError("Файл результата не найден.")
    kind = "video" if kind == "video" or source.suffix.lower() in _VIDEO_EXT else "image"
    mime = mimetypes.guess_type(source.name)[0] or ("video/mp4" if kind == "video" else "image/png")
    activity = _android_activity()
    if activity is None:
        target = _public_dir(kind)
        destination = target / f"{time.strftime('%Y%m%d-%H%M%S')}_{source.name}"
        shutil.copy2(source, destination)
        return str(destination)

    missing = android_runtime_permissions()
    if missing:
        request_android_permissions()
        raise OSError(
            "Разрешите доступ к файлам (Files and media) в настройках "
            "приложения и повторите сохранение."
        )

    try:
        from jnius import autoclass  # type: ignore

        ContentValues = autoclass("android.content.ContentValues")
        MediaColumns = autoclass("android.provider.MediaStore$MediaColumns")
        collection_class = autoclass(
            "android.provider.MediaStore$Video$Media"
            if kind == "video"
            else "android.provider.MediaStore$Images$Media"
        )
        collection = collection_class.EXTERNAL_CONTENT_URI
        relative = "Movies/AetherForge" if kind == "video" else "Pictures/AetherForge"
        resolver = activity.getContentResolver()
        values = ContentValues()
        display_name = f"AetherForge_{time.strftime('%Y%m%d_%H%M%S')}{source.suffix or ('.mp4' if kind == 'video' else '.png')}"
        values.put(MediaColumns.DISPLAY_NAME, display_name)
        values.put(MediaColumns.MIME_TYPE, mime)
        if _android_sdk() >= 29:
            values.put(MediaColumns.RELATIVE_PATH, relative)
            values.put(MediaColumns.IS_PENDING, 1)
            uri = resolver.insert(collection, values)
            if uri is None:
                raise OSError("MediaStore отклонил создание файла.")
            stream = resolver.openOutputStream(uri)
            with open(source, "rb") as handle:
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    stream.write(bytearray(chunk))
            stream.flush()
            stream.close()
            values.clear()
            values.put(MediaColumns.IS_PENDING, 0)
            resolver.update(uri, values, None, None)
            return f"{relative}/{display_name}"

        # Android 8-9: write to public storage, then index it in MediaStore.
        target = _public_dir(kind)
        destination = target / display_name
        shutil.copy2(source, destination)
        values.put("_data", str(destination))
        uri = resolver.insert(collection, values)
        if uri is None:
            raise OSError("MediaStore отклонил регистрацию файла.")
        return f"{relative}/{display_name}"
    except OSError:
        raise
    except Exception:  # noqa: BLE001 - fall back to direct copy
        target = _public_dir(kind)
        destination = target / f"{time.strftime('%Y%m%d-%H%M%S')}_{source.name}"
        shutil.copy2(source, destination)
        return str(destination)


def gallery_files() -> list[dict[str, Any]]:
    folder = gallery_dir()
    items: list[dict[str, Any]] = []
    try:
        entries = sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return items
    for path in entries:
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix in _IMAGE_EXT:
            kind = "image"
        elif suffix in _VIDEO_EXT:
            kind = "video"
        else:
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        items.append(
            {
                "path": str(path),
                "kind": kind,
                "size": stat.st_size,
                "modified": stat.st_mtime,
            }
        )
    return items


def clear_gallery() -> int:
    removed = 0
    for item in gallery_files():
        try:
            Path(item["path"]).unlink()
            removed += 1
        except OSError:
            continue
    return removed


def mime_for(path: str | Path) -> str:
    path = Path(path)
    kind = "video" if path.suffix.lower() in _VIDEO_EXT else "image"
    return mimetypes.guess_type(path.name)[0] or ("video/mp4" if kind == "video" else "image/png")


# ---------------------------------------------------------------------------
# Reference image helper (Android content:// URIs)
# ---------------------------------------------------------------------------


def materialize_reference(path: str | Path | None = None, data: bytes | None = None,
                          name: str = "reference.png") -> Path | None:
    """Return a real local file for a picked reference.

    Flet normally delivers a cached path or bytes. Android ``content://``
    URIs are resolved through the ContentResolver when possible.
    """
    if data:
        suffix = Path(name).suffix or ".png"
        target = cache_dir() / f"ref_{int(time.time() * 1000)}{suffix}"
        target.write_bytes(data)
        return target
    if not path:
        return None
    text = str(path)
    local = Path(text)
    if local.exists() and local.is_file():
        suffix = local.suffix or ".png"
        target = cache_dir() / f"ref_{int(time.time() * 1000)}{suffix}"
        try:
            if local.resolve() == target.resolve():
                return local
        except OSError:
            pass
        shutil.copy2(local, target)
        return target
    activity = _android_activity()
    if activity is not None and text.startswith("content://"):
        try:
            from jnius import autoclass  # type: ignore

            Uri = autoclass("android.net.Uri")
            resolver = activity.getContentResolver()
            stream = resolver.openInputStream(Uri.parse(text))
            if stream is not None:
                target = cache_dir() / f"ref_{int(time.time() * 1000)}.png"
                out = open(target, "wb")
                buffer = bytearray(65536)
                chunk = stream.read(buffer)
                while chunk != -1:
                    out.write(bytes(buffer[:chunk]))
                    chunk = stream.read(buffer)
                out.close()
                stream.close()
                return target
        except Exception:  # noqa: BLE001
            return None
    return None
