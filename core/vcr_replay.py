"""Offline $0 VCR Cassette Recorder & Replayer for AI Agent Testing (100% Python Stdlib).

Records LLM / tool responses once with automatic secret redaction and replays them
deterministically offline in < 1 ms with zero network calls and $0 API cost.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

VCRMode = Literal["replay", "record", "auto"]

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"sk-[A-Za-z0-9_\-]{12,}"), "[REDACTED_API_KEY]"),
    (re.compile(r"ghp_[A-Za-z0-9]{20,}"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"pypi-[A-Za-z0-9_\-]{20,}"), "[REDACTED_PYPI_TOKEN]"),
    (re.compile(r"Bearer\s+[A-Za-z0-9._\-]{12,}", re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
)


class VCRCacheMissError(KeyError):
    """Raised in strict replay mode when no recorded interaction matches the request."""


_SECRET_KEY_EXACT = {"token", "api_key", "apikey", "secret", "password", "passwd", "authorization", "auth"}
_SECRET_KEY_CONTAINS = ("api_key", "secret", "password", "passwd", "authorization")


def _is_secret_key(key: str) -> bool:
    kl = key.strip().lower()
    if kl in _SECRET_KEY_EXACT or kl.endswith("_token"):
        return True
    return any(part in kl for part in _SECRET_KEY_CONTAINS)


def redact_vcr_secrets(value: Any) -> Any:
    """Recursively redact API keys and bearer tokens before writing to cassette JSON."""
    if isinstance(value, str):
        cleaned = value
        for pat, repl in _SECRET_PATTERNS:
            cleaned = pat.sub(repl, cleaned)
        return cleaned
    if isinstance(value, list):
        return [redact_vcr_secrets(item) for item in value]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if _is_secret_key(str(k)):
                out[k] = "[REDACTED]"
            else:
                out[k] = redact_vcr_secrets(v)
        return out
    return value


def compute_request_fingerprint(
    provider: str,
    model: str,
    request_payload: Any,
) -> str:
    """Compute a deterministic SHA-256 fingerprint for a normalized AI/tool request."""
    canonical = json.dumps(
        {
            "provider": provider.strip().lower(),
            "model": model.strip().lower(),
            "request": redact_vcr_secrets(request_payload),
        },
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


@dataclass
class VCRInteraction:
    fingerprint: str
    provider: str
    model: str
    request: Any
    response: Any
    recorded_at_utc: str
    estimated_tokens_saved: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VCRInteraction:
        return cls(
            fingerprint=str(data["fingerprint"]),
            provider=str(data.get("provider", "unknown")),
            model=str(data.get("model", "unknown")),
            request=data.get("request"),
            response=data.get("response"),
            recorded_at_utc=str(data.get("recorded_at_utc", "")),
            estimated_tokens_saved=int(data.get("estimated_tokens_saved", 0) or 0),
        )


class VCRCassette:
    """File-backed JSON cassette for deterministic $0 offline AI test replay."""

    SCHEMA_VERSION = "1.0"

    def __init__(self, path: Path | str, *, mode: VCRMode = "auto") -> None:
        if mode not in ("replay", "record", "auto"):
            raise ValueError(f"Unsupported VCR mode: {mode!r}")
        self.path = Path(path)
        self.mode: VCRMode = mode
        self._interactions: dict[str, VCRInteraction] = {}
        self.hits = 0
        self.misses = 0
        self.recordings = 0
        if self.path.exists():
            self.load()

    def load(self) -> int:
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        items = raw.get("interactions", []) if isinstance(raw, dict) else []
        self._interactions = {}
        for item in items:
            inter = VCRInteraction.from_dict(item)
            self._interactions[inter.fingerprint] = inter
        return len(self._interactions)

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        ordered = [self._interactions[k].to_dict() for k in sorted(self._interactions.keys())]
        doc = {
            "schema_version": self.SCHEMA_VERSION,
            "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            "interaction_count": len(ordered),
            "interactions": ordered,
        }
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.path)
        return self.path

    def count(self) -> int:
        return len(self._interactions)

    def lookup(self, provider: str, model: str, request_payload: Any) -> VCRInteraction | None:
        fp = compute_request_fingerprint(provider, model, request_payload)
        return self._interactions.get(fp)

    def record(
        self,
        provider: str,
        model: str,
        request_payload: Any,
        response_payload: Any,
        *,
        estimated_tokens_saved: int = 0,
        auto_save: bool = True,
    ) -> VCRInteraction:
        fp = compute_request_fingerprint(provider, model, request_payload)
        inter = VCRInteraction(
            fingerprint=fp,
            provider=provider,
            model=model,
            request=redact_vcr_secrets(request_payload),
            response=redact_vcr_secrets(response_payload),
            recorded_at_utc=datetime.now(timezone.utc).isoformat(),
            estimated_tokens_saved=max(0, int(estimated_tokens_saved)),
        )
        self._interactions[fp] = inter
        self.recordings += 1
        if auto_save:
            self.save()
        return inter

    def call(
        self,
        provider: str,
        model: str,
        request_payload: Any,
        live_fn: Callable[[Any], Any] | None = None,
        *,
        estimated_tokens_saved: int = 0,
    ) -> Any:
        """Execute through VCR: replay offline if cached, record if allowed, or raise on miss."""
        cached = self.lookup(provider, model, request_payload)
        if cached is not None and self.mode in ("replay", "auto"):
            self.hits += 1
            return cached.response

        if self.mode == "replay":
            self.misses += 1
            fp = compute_request_fingerprint(provider, model, request_payload)
            raise VCRCacheMissError(
                f"VCR strict replay miss for {provider}/{model} (fp={fp}) in '{self.path}'."
            )

        if live_fn is None:
            self.misses += 1
            raise VCRCacheMissError(
                f"No live_fn provided to record uncached {provider}/{model} interaction."
            )

        self.misses += 1
        response = live_fn(request_payload)
        self.record(
            provider,
            model,
            request_payload,
            response,
            estimated_tokens_saved=estimated_tokens_saved,
            auto_save=True,
        )
        return response

    def wrap(
        self,
        live_fn: Callable[[Any], Any],
        *,
        provider: str = "local",
        model: str = "qwen2.5:7b",
        estimated_tokens_saved: int = 0,
    ) -> Callable[[Any], Any]:
        """Return a drop-in callable backed by this VCR cassette."""

        def _wrapped(request_payload: Any) -> Any:
            return self.call(
                provider,
                model,
                request_payload,
                live_fn=live_fn,
                estimated_tokens_saved=estimated_tokens_saved,
            )

        return _wrapped

    def stats(self) -> dict[str, Any]:
        total_saved = sum(i.estimated_tokens_saved for i in self._interactions.values())
        return {
            "cassette_path": str(self.path),
            "mode": self.mode,
            "interactions": len(self._interactions),
            "hits": self.hits,
            "misses": self.misses,
            "recordings": self.recordings,
            "estimated_tokens_saved_per_replay": total_saved,
        }


def verify_cassette_file(path: Path | str) -> dict[str, Any]:
    """Validate cassette JSON schema and ensure no raw secrets leaked inside."""
    cpath = Path(path)
    if not cpath.exists():
        return {"passed": False, "error": f"Cassette not found: {cpath}"}
    raw_text = cpath.read_text(encoding="utf-8")
    leaked = [pat.pattern for pat, _ in _SECRET_PATTERNS if pat.search(raw_text)]
    cassette = VCRCassette(cpath, mode="replay")
    return {
        "passed": len(leaked) == 0,
        "cassette_path": str(cpath),
        "interaction_count": cassette.count(),
        "secret_leaks_detected": leaked,
    }
