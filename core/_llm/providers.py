"""Provider presets, local server discovery, API-style resolution & token/cache usage extraction."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from core.paths import urlopen_loopback_safe

CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
VALID_API_STYLES = ("auto", "ollama", "openai", "anthropic")

_OPENAI_COMPAT_HOSTS = frozenset(
    {
        "api.openai.com",
        "generativelanguage.googleapis.com",
        "api.deepseek.com",
        "api.groq.com",
        "openrouter.ai",
        "api.together.xyz",
        "api.fireworks.ai",
        "api.mistral.ai",
        "api.x.ai",
    }
)
_LOCAL_OPENAI_PORTS = frozenset({1234, 8080, 8000, 1337})
_REASONING_MODEL_PREFIXES = ("o1", "o3", "o4", "gpt-5")


@dataclass(frozen=True)
class ProviderPreset:
    name: str
    base_url: str
    api_style: str
    default_model: str
    api_key_envs: tuple[str, ...] = ()
    is_local: bool = False


PROVIDER_PRESETS: dict[str, ProviderPreset] = {
    "ollama": ProviderPreset(
        name="ollama",
        base_url="http://127.0.0.1:11434",
        api_style="ollama",
        default_model="qwen2.5:7b",
        is_local=True,
    ),
    "lmstudio": ProviderPreset(
        name="lmstudio",
        base_url="http://127.0.0.1:1234/v1",
        api_style="openai",
        default_model="local-model",
        is_local=True,
    ),
    "llamacpp": ProviderPreset(
        name="llamacpp",
        base_url="http://127.0.0.1:8080/v1",
        api_style="openai",
        default_model="local-model",
        is_local=True,
    ),
    "vllm": ProviderPreset(
        name="vllm",
        base_url="http://127.0.0.1:8000/v1",
        api_style="openai",
        default_model="local-model",
        is_local=True,
    ),
    "jan": ProviderPreset(
        name="jan",
        base_url="http://127.0.0.1:1337/v1",
        api_style="openai",
        default_model="local-model",
        is_local=True,
    ),
    "openai": ProviderPreset(
        name="openai",
        base_url="https://api.openai.com/v1",
        api_style="openai",
        default_model="gpt-4o-mini",
        api_key_envs=("OPENAI_API_KEY",),
    ),
    "anthropic": ProviderPreset(
        name="anthropic",
        base_url="https://api.anthropic.com/v1",
        api_style="anthropic",
        default_model="claude-3-5-haiku-latest",
        api_key_envs=("ANTHROPIC_API_KEY",),
    ),
    "gemini": ProviderPreset(
        name="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        api_style="openai",
        default_model="gemini-2.5-flash",
        api_key_envs=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    ),
    "deepseek": ProviderPreset(
        name="deepseek",
        base_url="https://api.deepseek.com/v1",
        api_style="openai",
        default_model="deepseek-chat",
        api_key_envs=("DEEPSEEK_API_KEY",),
    ),
    "groq": ProviderPreset(
        name="groq",
        base_url="https://api.groq.com/openai/v1",
        api_style="openai",
        default_model="llama-3.3-70b-versatile",
        api_key_envs=("GROQ_API_KEY",),
    ),
    "openrouter": ProviderPreset(
        name="openrouter",
        base_url="https://openrouter.ai/api/v1",
        api_style="openai",
        default_model="qwen/qwen-2.5-7b-instruct",
        api_key_envs=("OPENROUTER_API_KEY",),
    ),
}

_PROVIDER_ALIASES: dict[str, str] = {
    "claude": "anthropic",
    "google": "gemini",
    "lm-studio": "lmstudio",
    "lm_studio": "lmstudio",
    "llama.cpp": "llamacpp",
    "llama-cpp": "llamacpp",
    "llama_cpp": "llamacpp",
}

_LOCAL_DISCOVERY_ORDER: tuple[str, ...] = ("ollama", "lmstudio", "llamacpp", "vllm", "jan")


def list_providers() -> list[str]:
    """Return sorted canonical provider preset names."""
    return sorted(PROVIDER_PRESETS.keys())


def resolve_provider_preset(provider: str) -> ProviderPreset:
    """Resolve a canonical provider name or friendly alias to its ProviderPreset."""
    key = provider.strip().lower()
    canonical = _PROVIDER_ALIASES.get(key, key)
    preset = PROVIDER_PRESETS.get(canonical)
    if preset is None:
        supported = ", ".join(list_providers())
        raise ValueError(f"Unsupported provider '{provider}'. Expected one of: {supported} (or 'auto').")
    return preset


def discover_local_llm(
    timeout: float = 0.8,
    candidates: tuple[str, ...] = _LOCAL_DISCOVERY_ORDER,
    presets: dict[str, ProviderPreset] | None = None,
) -> dict[str, Any] | None:
    """Probe running local LLM servers (Ollama -> LM Studio -> llama.cpp -> vLLM -> Jan)."""
    active_presets = presets if presets is not None else PROVIDER_PRESETS
    for name in candidates:
        preset = active_presets.get(name)
        if preset is None or not preset.is_local:
            continue
        probe_url = f"{preset.base_url}/api/tags" if preset.api_style == "ollama" else f"{preset.base_url}/models"
        try:
            req = urllib.request.Request(probe_url, method="GET")
            with urlopen_loopback_safe(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            continue

        if preset.api_style == "ollama":
            raw_models = payload.get("models", []) if isinstance(payload, dict) else []
            models = [str(m.get("name", "")) for m in raw_models if isinstance(m, dict) and m.get("name")]
        else:
            raw_models = payload.get("data", []) if isinstance(payload, dict) else []
            models = [str(m.get("id", "")) for m in raw_models if isinstance(m, dict) and m.get("id")]

        return {
            "provider": preset.name,
            "api_style": preset.api_style,
            "base_url": preset.base_url,
            "models": models,
            "default_model": models[0] if models else preset.default_model,
        }
    return None


def _extract_json_text(raw: str) -> str:
    cleaned = THINK_BLOCK_RE.sub("", raw).strip()
    m = CODE_FENCE_RE.search(cleaned)
    if m:
        return m.group(1).strip()
    return cleaned


def _normalize_openai_base(cleaned: str) -> str:
    """Ensure an OpenAI-compatible base URL preserves custom prefixes like `/v1beta/openai`."""
    if cleaned.endswith("/chat/completions"):
        cleaned = cleaned[: -len("/chat/completions")].rstrip("/")
    if cleaned.endswith("/v1") or cleaned.endswith("/openai"):
        return cleaned
    return f"{cleaned}/v1"


def _normalize_anthropic_base(cleaned: str) -> str:
    if cleaned.endswith("/messages"):
        cleaned = cleaned[: -len("/messages")].rstrip("/")
    if cleaned.endswith("/v1"):
        return cleaned
    return f"{cleaned}/v1"


def _resolve_api_style(raw_url: str, requested_style: str) -> tuple[str, str]:
    """Resolve effective API style ('ollama', 'openai', or 'anthropic') and normalized base URL."""
    style = requested_style.strip().lower()
    if style not in VALID_API_STYLES:
        raise ValueError(f"Unsupported api_style '{requested_style}'. Expected one of {VALID_API_STYLES}.")

    cleaned = raw_url.strip().rstrip("/")
    parsed = urllib.parse.urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    is_ollama_port = parsed.port == 11434

    if style == "ollama":
        base = cleaned[:-3].rstrip("/") if cleaned.endswith("/v1") else cleaned
        return "ollama", base

    if style == "openai":
        return "openai", _normalize_openai_base(cleaned)

    if style == "anthropic":
        return "anthropic", _normalize_anthropic_base(cleaned)

    if host == "api.anthropic.com" or cleaned.endswith("/messages"):
        return "anthropic", _normalize_anthropic_base(cleaned)

    if (
        host in _OPENAI_COMPAT_HOSTS
        or (parsed.port in _LOCAL_OPENAI_PORTS and not is_ollama_port)
        or ((cleaned.endswith("/v1") or cleaned.endswith("/openai")) and not is_ollama_port)
    ):
        return "openai", _normalize_openai_base(cleaned)

    base = cleaned[:-3].rstrip("/") if cleaned.endswith("/v1") else cleaned
    return "ollama", base


def _is_reasoning_model(model: str) -> bool:
    leaf = model.strip().lower().split("/")[-1]
    return any(leaf == p or leaf.startswith(f"{p}-") or leaf.startswith(f"{p}.") for p in _REASONING_MODEL_PREFIXES)


def _safe_nonneg_int(val: Any) -> int:
    if isinstance(val, bool):
        return 0
    try:
        n = int(val or 0)
        return n if n > 0 else 0
    except (TypeError, ValueError):
        return 0


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def extract_usage_metrics(api_style: str, data: dict[str, Any]) -> dict[str, int]:
    """Extract normalized token & Prompt Cache metrics across OpenAI, Anthropic, and Ollama payloads."""
    if not isinstance(data, dict):
        return {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_creation_tokens": 0}

    if api_style == "anthropic":
        usage = _as_dict(data.get("usage"))
        return {
            "input_tokens": _safe_nonneg_int(usage.get("input_tokens")),
            "output_tokens": _safe_nonneg_int(usage.get("output_tokens")),
            "cache_read_tokens": _safe_nonneg_int(usage.get("cache_read_input_tokens")),
            "cache_creation_tokens": _safe_nonneg_int(usage.get("cache_creation_input_tokens")),
        }

    if api_style == "openai":
        usage = _as_dict(data.get("usage"))
        details = _as_dict(usage.get("prompt_tokens_details"))
        prompt_tok = _safe_nonneg_int(usage.get("prompt_tokens") or usage.get("input_tokens"))
        cached_tok = _safe_nonneg_int(details.get("cached_tokens") or usage.get("cached_input_tokens"))
        non_cached_in = max(0, prompt_tok - cached_tok) if cached_tok > 0 and prompt_tok >= cached_tok else prompt_tok
        return {
            "input_tokens": non_cached_in,
            "output_tokens": _safe_nonneg_int(usage.get("completion_tokens") or usage.get("output_tokens")),
            "cache_read_tokens": cached_tok,
            "cache_creation_tokens": _safe_nonneg_int(usage.get("cache_creation_input_tokens")),
        }

    # Ollama `/api/chat` response counts
    return {
        "input_tokens": _safe_nonneg_int(data.get("prompt_eval_count")),
        "output_tokens": _safe_nonneg_int(data.get("eval_count")),
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
    }
