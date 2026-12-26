"""Multi-Provider LLM Router (Ollama + OpenAI-compatible + Anthropic Claude) with VRAM Hygiene & SSE Streaming.

Thin public Facade delegating provider presets (`core._llm.providers`), request/cache helpers
(`core._llm.transport`), and SSE/NDJSON streaming (`core._llm.streaming`) with 100% compatibility.
"""

from __future__ import annotations

import json
import os
import random
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

from core._llm.providers import (
    _LOCAL_DISCOVERY_ORDER,
    _LOCAL_OPENAI_PORTS,
    _OPENAI_COMPAT_HOSTS,
    _PROVIDER_ALIASES,
    _REASONING_MODEL_PREFIXES,
    CODE_FENCE_RE,
    PROVIDER_PRESETS,
    THINK_BLOCK_RE,
    VALID_API_STYLES,
    ProviderPreset,
    _extract_json_text,
    _is_reasoning_model,
    _normalize_anthropic_base,
    _normalize_openai_base,
    _resolve_api_style,
    extract_usage_metrics,
    list_providers,
    resolve_provider_preset,
)
from core._llm.providers import (
    discover_local_llm as _discover_local_llm_impl,
)
from core._llm.streaming import (
    StreamChunk,
    parse_anthropic_sse_stream,
    parse_ollama_ndjson_stream,
    parse_openai_sse_stream,
)
from core._llm.transport import (
    append_genai_trace,
    build_anthropic_request,
    build_openai_request,
    compute_cache_key,
    init_llm_cache_db,
    read_llm_cache,
    write_llm_cache,
)
from core.concurrency import OllamaLeaseManager
from core.paths import urlopen_loopback_safe
from core.vcr_replay import VCRCassette, VCRMode
from core.vram_manager import unload_ollama_model

_RETRYABLE_HTTP_CODES = frozenset({429, 500, 502, 503, 504})
_ZERO_USAGE: dict[str, int] = {
    "input_tokens": 0,
    "output_tokens": 0,
    "cache_read_tokens": 0,
    "cache_creation_tokens": 0,
}

__all__ = [
    "CODE_FENCE_RE",
    "LLMResponse",
    "LLMRouter",
    "PROVIDER_PRESETS",
    "ProviderPreset",
    "StreamChunk",
    "THINK_BLOCK_RE",
    "VALID_API_STYLES",
    "_LOCAL_DISCOVERY_ORDER",
    "_LOCAL_OPENAI_PORTS",
    "_OPENAI_COMPAT_HOSTS",
    "_PROVIDER_ALIASES",
    "_REASONING_MODEL_PREFIXES",
    "_extract_json_text",
    "_is_reasoning_model",
    "_normalize_anthropic_base",
    "_normalize_openai_base",
    "_resolve_api_style",
    "discover_local_llm",
    "extract_usage_metrics",
    "list_providers",
    "resolve_provider_preset",
]


def discover_local_llm(
    timeout: float = 0.8,
    candidates: tuple[str, ...] = _LOCAL_DISCOVERY_ORDER,
) -> dict[str, Any] | None:
    """Facade wrapper respecting monkeypatches to `core.llm_router.PROVIDER_PRESETS`."""
    return _discover_local_llm_impl(timeout=timeout, candidates=candidates, presets=PROVIDER_PRESETS)


@dataclass
class LLMResponse:
    text: str
    model: str
    parsed_json: dict[str, Any] | list[Any] | None = None
    attempts: int = 1
    mocked: bool = False
    cache_hit: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0


class LLMRouter:
    """Stdlib-only multi-provider LLM router (Ollama, OpenAI-compatible, Anthropic Claude)."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        timeout_sec: float | None = None,
        default_keep_alive: int | str = 0,
        api_style: str | None = None,
        mock: bool = False,
        mock_handler: Callable[[str, str], str] | None = None,
        cache_db_path: Path | str | None = None,
        provider: str | None = None,
        auto_discover: bool = False,
        max_network_retries: int | None = None,
        backoff_base_sec: float = 0.25,
        vcr_cassette: VCRCassette | Path | str | None = None,
        vcr_mode: VCRMode = "auto",
        trace_log_path: Path | str | None = None,
        _sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        raw_provider = (provider or os.getenv("TIERFORGE_LLM_PROVIDER") or "").strip().lower()
        preset: ProviderPreset | None = None
        discovered: dict[str, Any] | None = None

        explicit_url = base_url or os.getenv("TIERFORGE_LLM_BASE_URL")
        if raw_provider == "auto" or (auto_discover and not explicit_url and not raw_provider):
            if not mock:
                discovered = discover_local_llm()
        elif raw_provider:
            preset = resolve_provider_preset(raw_provider)

        if explicit_url:
            raw_url = explicit_url.strip().rstrip("/")
        elif discovered is not None:
            raw_url = str(discovered["base_url"]).strip().rstrip("/")
        elif preset is not None:
            raw_url = preset.base_url
        else:
            raw_url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").strip().rstrip("/")

        req_style = (
            api_style
            or os.getenv("TIERFORGE_LLM_API_STYLE")
            or (str(discovered["api_style"]) if discovered is not None else "")
            or (preset.api_style if preset is not None else "auto")
        )
        self.api_style, self.base_url = _resolve_api_style(raw_url, req_style)
        self.provider: str = (
            preset.name
            if preset is not None
            else (str(discovered["provider"]) if discovered is not None else self.api_style)
        )
        default_model = (
            str(discovered["default_model"])
            if discovered is not None
            else (preset.default_model if preset is not None else os.getenv("OLLAMA_MODEL", "qwen2.5:7b"))
        )
        self.model = model or os.getenv("TIERFORGE_LLM_MODEL") or default_model

        if api_key is not None:
            self.api_key = api_key
        else:
            env_key = os.getenv("TIERFORGE_LLM_API_KEY", "").strip()
            if not env_key and preset is not None:
                for env_name in preset.api_key_envs:
                    val = os.getenv(env_name, "").strip()
                    if val:
                        env_key = val
                        break
            if not env_key and self.api_style == "anthropic":
                env_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
            self.api_key = env_key if env_key else ("ollama" if self.api_style == "ollama" else "")

        self.timeout_sec = (
            timeout_sec if timeout_sec is not None else float(os.getenv("TIERFORGE_LLM_TIMEOUT_SEC", "120"))
        )
        self.default_keep_alive: int | str = default_keep_alive
        self._active_keep_alive: int | str | None = None
        self._last_usage: dict[str, int] = dict(_ZERO_USAGE)
        self.mock = mock
        self.mock_handler = mock_handler
        self.max_network_retries = max(
            0,
            int(max_network_retries if max_network_retries is not None else os.getenv("TIERFORGE_LLM_NETWORK_RETRIES", "2")),
        )
        self.backoff_base_sec = max(0.0, float(backoff_base_sec))
        self._sleeper = _sleeper
        if isinstance(vcr_cassette, VCRCassette):
            self.vcr_cassette: VCRCassette | None = vcr_cassette
        elif vcr_cassette is not None:
            self.vcr_cassette = VCRCassette(vcr_cassette, mode=vcr_mode)
        else:
            env_vcr = os.getenv("TIERFORGE_VCR_CASSETTE", "").strip()
            self.vcr_cassette = VCRCassette(env_vcr, mode=vcr_mode) if env_vcr else None
        raw_trace = trace_log_path or os.getenv("TIERFORGE_GENAI_TRACE_LOG")
        self.trace_log_path: Path | None = Path(raw_trace).expanduser() if raw_trace else None
        raw_cache = cache_db_path or os.getenv("TIERFORGE_LLM_CACHE_DB")
        self.cache_db_path: Path | None = Path(raw_cache).expanduser() if raw_cache else None
        if self.cache_db_path is not None:
            init_llm_cache_db(self.cache_db_path)

    @property
    def chat_endpoint(self) -> str:
        if self.api_style == "openai":
            return f"{self.base_url}/chat/completions"
        if self.api_style == "anthropic":
            return f"{self.base_url}/messages"
        return f"{self.base_url}/api/chat"

    @contextmanager
    def batch_session(
        self,
        keep_alive: str | int = "2m",
        unload_on_exit: bool = True,
        lease_manager: OllamaLeaseManager | None = None,
    ) -> Iterator[LLMRouter]:
        """Keep Ollama model loaded across a batch, then unload when the last lease exits."""
        prev = self._active_keep_alive
        self._active_keep_alive = keep_alive
        use_ollama_lease = self.api_style == "ollama" and not self.mock
        leases = lease_manager if use_ollama_lease else None
        if use_ollama_lease and leases is None:
            leases = OllamaLeaseManager()
        lease_id = f"{os.getpid()}-{uuid.uuid4().hex[:8]}"
        if leases is not None:
            leases.acquire(lease_id, model=self.model)
        try:
            yield self
        finally:
            self._active_keep_alive = prev
            safe_to_unload = True
            if leases is not None:
                safe_to_unload = leases.release(lease_id)
            if unload_on_exit and safe_to_unload and use_ollama_lease:
                unload_ollama_model(model=self.model, base_url=self.base_url, timeout=10.0, settle_sec=0.5)

    def _effective_keep_alive(self, override: int | str | None) -> int | str:
        if override is not None:
            return override
        if self._active_keep_alive is not None:
            return self._active_keep_alive
        return self.default_keep_alive

    def _retry_delay_sec(self, attempt: int, retry_after_header: str | None = None) -> float:
        if retry_after_header:
            try:
                parsed = float(retry_after_header.strip())
                if parsed >= 0:
                    return min(parsed, 10.0)
            except ValueError:
                pass
        cap = min(10.0, self.backoff_base_sec * (2**attempt))
        return random.uniform(0.0, cap) if cap > 0 else 0.0  # noqa: S311

    def _post_json_http(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        encoded = json.dumps(payload).encode("utf-8")
        last_exc: Exception | None = None
        for attempt in range(self.max_network_retries + 1):
            req = urllib.request.Request(url, data=encoded, headers=headers, method="POST")
            try:
                with urlopen_loopback_safe(req, timeout=self.timeout_sec) as resp:
                    return json.loads(resp.read().decode("utf-8", errors="replace"))
            except urllib.error.HTTPError as exc:
                if exc.code in _RETRYABLE_HTTP_CODES and attempt < self.max_network_retries:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    delay = self._retry_delay_sec(attempt, retry_after)
                    if delay > 0:
                        self._sleeper(delay)
                    last_exc = exc
                    continue
                raise
            except TimeoutError as exc:
                if attempt < self.max_network_retries:
                    delay = self._retry_delay_sec(attempt)
                    if delay > 0:
                        self._sleeper(delay)
                    last_exc = exc
                    continue
                raise urllib.error.URLError(str(exc)) from exc
            except urllib.error.URLError as exc:
                if isinstance(exc.reason, TimeoutError) and attempt < self.max_network_retries:
                    delay = self._retry_delay_sec(attempt)
                    if delay > 0:
                        self._sleeper(delay)
                    last_exc = exc
                    continue
                raise
        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"Unexpected empty retry loop for {url}")

    def _post_json(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        if self.vcr_cassette is not None:
            return self.vcr_cassette.call(
                provider=self.provider,
                model=self.model,
                request_payload={"url": url, "payload": payload},
                live_fn=lambda _req: self._post_json_http(url, payload, headers),
            )
        return self._post_json_http(url, payload, headers)

    def _record_usage_trace(self, usage: dict[str, int], *, cache_hit: bool = False, streamed: bool = False) -> None:
        if self.trace_log_path is not None:
            append_genai_trace(
                self.trace_log_path,
                provider=self.provider,
                model=self.model,
                usage=usage,
                cache_hit=cache_hit,
                streamed=streamed,
            )

    def _generate_openai(self, messages: list[dict[str, str]], *, json_mode: bool, temperature: float) -> str:
        headers, payload = build_openai_request(
            model=self.model,
            api_key=self.api_key,
            endpoint=self.chat_endpoint,
            messages=messages,
            json_mode=json_mode,
            temperature=temperature,
        )
        try:
            data = self._post_json(self.chat_endpoint, payload, headers)
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 422) and (
                "response_format" in payload or "temperature" in payload or "prompt_cache_key" in payload
            ):
                payload.pop("prompt_cache_key", None)
                if json_mode and "response_format" in payload:
                    payload.pop("response_format", None)
                else:
                    payload.pop("temperature", None)
                try:
                    data = self._post_json(self.chat_endpoint, payload, headers)
                except urllib.error.HTTPError as retry_http:
                    if retry_http.code in (400, 422) and "temperature" in payload:
                        payload.pop("temperature", None)
                        try:
                            data = self._post_json(self.chat_endpoint, payload, headers)
                        except urllib.error.URLError as retry_exc:
                            raise RuntimeError(
                                f"OpenAI-compatible LLM request failed ({self.chat_endpoint}): {retry_exc}"
                            ) from retry_exc
                    else:
                        raise RuntimeError(
                            f"OpenAI-compatible LLM request failed ({self.chat_endpoint}): HTTP {retry_http.code}"
                        ) from retry_http
                except urllib.error.URLError as retry_exc:
                    raise RuntimeError(
                        f"OpenAI-compatible LLM request failed ({self.chat_endpoint}): {retry_exc}"
                    ) from retry_exc
            else:
                raise RuntimeError(
                    f"OpenAI-compatible LLM request failed ({self.chat_endpoint}): HTTP {exc.code}"
                ) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"OpenAI-compatible LLM request failed ({self.chat_endpoint}): {exc}") from exc

        choices = data.get("choices") or []
        if not choices or not isinstance(choices, list):
            raise RuntimeError(f"OpenAI-compatible response missing 'choices': {data}")
        msg = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
        self._last_usage = extract_usage_metrics("openai", data)
        return str(msg.get("content") or "").strip()

    def _generate_anthropic(self, prompt: str, *, system: str, temperature: float) -> str:
        headers, payload = build_anthropic_request(
            model=self.model, api_key=self.api_key, prompt=prompt, system=system, temperature=temperature
        )
        try:
            data = self._post_json(self.chat_endpoint, payload, headers)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Anthropic Messages API request failed ({self.chat_endpoint}): HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Anthropic Messages API request failed ({self.chat_endpoint}): {exc}") from exc

        blocks = data.get("content") or []
        if not isinstance(blocks, list) or not blocks:
            raise RuntimeError(f"Anthropic response missing 'content' blocks: {data}")
        texts = [str(b.get("text", "")) for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
        self._last_usage = extract_usage_metrics("anthropic", data)
        return "\n".join(t for t in texts if t).strip()

    def _make_response(self, content: str, usage: dict[str, int]) -> LLMResponse:
        return LLMResponse(
            text=content,
            model=self.model,
            mocked=False,
            input_tokens=usage["input_tokens"],
            output_tokens=usage["output_tokens"],
            cache_read_tokens=usage["cache_read_tokens"],
            cache_creation_tokens=usage["cache_creation_tokens"],
        )

    def generate(
        self,
        prompt: str,
        *,
        system: str = "",
        json_mode: bool = False,
        temperature: float = 0.2,
        keep_alive: int | str | None = None,
        use_cache: bool = True,
    ) -> LLMResponse:
        cache_key = (
            compute_cache_key(self.model, prompt, system, json_mode)
            if (use_cache and self.cache_db_path is not None)
            else None
        )
        if cache_key is not None and self.cache_db_path is not None:
            cached = read_llm_cache(self.cache_db_path, cache_key)
            if cached is not None:
                return LLMResponse(text=cached, model=self.model, mocked=self.mock, cache_hit=True)

        if self.mock:
            if self.mock_handler is not None:
                text = self.mock_handler(prompt, system)
            elif json_mode:
                text = json.dumps({"summary": prompt[:80], "status": "ok", "mock": True})
            else:
                text = f"[mock:{self.model}] {prompt[:120]}"
            if cache_key is not None and self.cache_db_path is not None:
                write_llm_cache(self.cache_db_path, cache_key, self.model, text)
            return LLMResponse(text=text, model=self.model, mocked=True)

        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        self._last_usage = dict(_ZERO_USAGE)

        if self.api_style == "openai":
            content = self._generate_openai(messages, json_mode=json_mode, temperature=temperature)
            self._record_usage_trace(self._last_usage)
            if cache_key is not None and self.cache_db_path is not None:
                write_llm_cache(self.cache_db_path, cache_key, self.model, content)
            return self._make_response(content, self._last_usage)

        if self.api_style == "anthropic":
            content = self._generate_anthropic(prompt, system=system, temperature=temperature)
            self._record_usage_trace(self._last_usage)
            if cache_key is not None and self.cache_db_path is not None:
                write_llm_cache(self.cache_db_path, cache_key, self.model, content)
            return self._make_response(content, self._last_usage)

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "keep_alive": self._effective_keep_alive(keep_alive),
            "options": {"temperature": temperature},
        }
        env_num_ctx = os.getenv("TIERFORGE_OLLAMA_NUM_CTX", "").strip()
        if env_num_ctx.isdigit() and int(env_num_ctx) > 0:
            payload["options"]["num_ctx"] = int(env_num_ctx)

        from core.local_llm_guard import apply_think_policy

        disable_think = os.getenv("TIERFORGE_DISABLE_THINKING", "1").strip().lower() not in {"0", "false", "no"}
        payload, _think_meta = apply_think_policy(
            payload, endpoint_style="ollama", disable_thinking=disable_think, adaptive_thinking=True
        )
        if json_mode:
            payload["format"] = "json"

        try:
            data = self._post_json(self.chat_endpoint, payload, {"Content-Type": "application/json"})
        except urllib.error.HTTPError as exc:
            if json_mode and exc.code >= 500 and "format" in payload:
                retry_payload = dict(payload)
                retry_payload.pop("format", None)
                try:
                    data = self._post_json(self.chat_endpoint, retry_payload, {"Content-Type": "application/json"})
                except urllib.error.URLError as retry_exc:
                    raise RuntimeError(f"Ollama request failed ({self.base_url}): {retry_exc}") from retry_exc
            else:
                raise RuntimeError(f"Ollama request failed ({self.base_url}): {exc}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Ollama request failed ({self.base_url}): {exc}") from exc

        content = str(data.get("message", {}).get("content", "")).strip()
        usage = extract_usage_metrics("ollama", data)
        self._last_usage = usage
        self._record_usage_trace(usage)
        if cache_key is not None and self.cache_db_path is not None:
            write_llm_cache(self.cache_db_path, cache_key, self.model, content)
        return self._make_response(content, usage)

    def generate_stream(
        self,
        prompt: str,
        *,
        system: str = "",
        temperature: float = 0.2,
        keep_alive: int | str | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> Iterator[StreamChunk]:
        """Stream incremental text deltas via real SSE (OpenAI/Anthropic) or NDJSON (Ollama)."""
        if self.mock:
            text = self.mock_handler(prompt, system) if self.mock_handler is not None else f"[mock:{self.model}] {prompt[:120]}"
            for idx, word in enumerate(text.split(" ")):
                piece = word if idx == 0 else " " + word
                if on_delta is not None:
                    on_delta(piece)
                yield StreamChunk(delta=piece, done=False)
            yield StreamChunk(delta="", done=True, input_tokens=max(1, len(prompt) // 4), output_tokens=max(1, len(text) // 4))
            return

        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        if self.api_style == "openai":
            headers, payload = build_openai_request(
                model=self.model,
                api_key=self.api_key,
                endpoint=self.chat_endpoint,
                messages=messages,
                json_mode=False,
                temperature=temperature,
                stream=True,
            )
            parser = parse_openai_sse_stream
        elif self.api_style == "anthropic":
            headers, payload = build_anthropic_request(
                model=self.model, api_key=self.api_key, prompt=prompt, system=system, temperature=temperature, stream=True
            )
            parser = parse_anthropic_sse_stream
        else:
            headers = {"Content-Type": "application/json"}
            payload = {
                "model": self.model,
                "messages": messages,
                "stream": True,
                "keep_alive": self._effective_keep_alive(keep_alive),
                "options": {"temperature": temperature},
            }
            parser = parse_ollama_ndjson_stream

        req = urllib.request.Request(self.chat_endpoint, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            resp_ctx = urlopen_loopback_safe(req, timeout=self.timeout_sec)
        except urllib.error.HTTPError as exc:
            if self.api_style == "openai" and exc.code in (400, 422) and ("stream_options" in payload or "prompt_cache_key" in payload):
                payload.pop("stream_options", None)
                payload.pop("prompt_cache_key", None)
                req = urllib.request.Request(
                    self.chat_endpoint, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
                )
                resp_ctx = urlopen_loopback_safe(req, timeout=self.timeout_sec)
            else:
                raise RuntimeError(f"Streaming LLM request failed ({self.chat_endpoint}): HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Streaming LLM request failed ({self.chat_endpoint}): {exc}") from exc

        with resp_ctx as resp:
            for chunk in parser(resp):
                if chunk.delta and on_delta is not None:
                    on_delta(chunk.delta)
                if chunk.done:
                    self._record_usage_trace(
                        {
                            "input_tokens": chunk.input_tokens,
                            "output_tokens": chunk.output_tokens,
                            "cache_read_tokens": chunk.cache_read_tokens,
                            "cache_creation_tokens": chunk.cache_creation_tokens,
                        },
                        streamed=True,
                    )
                yield chunk

    def generate_json(
        self,
        prompt: str,
        *,
        system: str = "",
        required_keys: list[str] | None = None,
        max_retries: int = 2,
        temperature: float = 0.1,
        reject_cjk_bleed: bool = False,
    ) -> LLMResponse:
        """Request strict JSON with up to `max_retries` local repair passes for 3B/7B models."""
        from core.output_trimmer import detect_cjk_bleed

        req_keys = required_keys or []
        cur_prompt = prompt
        last_err = ""
        attempts_allowed = max(1, min(max_retries, 2) + 1)

        for attempt in range(1, attempts_allowed + 1):
            resp = self.generate(
                cur_prompt, system=system, json_mode=True, temperature=temperature, use_cache=(attempt == 1)
            )
            candidate = _extract_json_text(resp.text)
            try:
                parsed = json.loads(candidate)
                if req_keys:
                    if not isinstance(parsed, dict):
                        raise ValueError("Expected a JSON object.")
                    missing = [k for k in req_keys if k not in parsed]
                    if missing:
                        raise ValueError(f"Missing required keys: {missing}")
                if reject_cjk_bleed:
                    bleed = detect_cjk_bleed(candidate)
                    if bleed["has_bleed"]:
                        raise ValueError(
                            f"CJK_BLEED detected ({bleed['samples']}); rewrite strictly without Chinese characters."
                        )
                resp.parsed_json = parsed
                resp.attempts = attempt
                return resp
            except (json.JSONDecodeError, ValueError) as exc:
                last_err = str(exc)
                cur_prompt = (
                    f"{prompt}\n\n"
                    f"PREVIOUS OUTPUT FAILED VALIDATION ({last_err}). "
                    f"Return ONLY valid JSON" + (f" containing keys {req_keys}." if req_keys else ".")
                )

        raise ValueError(f"Local LLM failed JSON validation after {attempts_allowed} attempts: {last_err}")
