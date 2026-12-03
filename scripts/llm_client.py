#!/usr/bin/env python3
"""Cache-first Anthropic client for the one LLM step in dataset construction.

Phenotype extraction from case reports is the only step of the literature
pipeline that needs a language model.  Everything else -- and every offline
reconstruction -- must run without this module's SDK, without a key and
without the network, so:

  * importing this module needs only the standard library; ``anthropic`` is
    imported lazily, inside the call path, on a cache miss;
  * the key is read ONLY from ``ANTHROPIC_API_KEY`` and only when a call is
    actually about to be made (``require_key``);
  * every response is cached on disk under a key that binds the model, the
    exact prompt and the exact source text:

        sha256(model + "\\n" + prompt_sha256 + "\\n" + source_sha256)

    so a re-run over unchanged inputs makes no API call and needs no key.
    This mirrors the cache rule of the original GPT-4o scorer
    (``paper_call``, key = sha256(model + prompt)), extended so that a prompt
    edit and a source edit each invalidate independently.

Structured output is enforced by the API (``output_config.format`` with a JSON
schema), not by parsing free text.  No sampling parameters are sent: current
models reject non-default ``temperature``, so run-to-run variation is bounded
by the cache, not by a temperature setting.  Transient failures (429, 5xx,
connection errors) are retried by the SDK's own exponential backoff
(``max_retries``).  Per-call token usage is appended to a JSONL run log.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]

ENV_KEY = "ANTHROPIC_API_KEY"
ENV_MODEL = "MLB_EXTRACT_MODEL"
DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_CACHE_DIR = REPO / "work" / "llm_cache"
DEFAULT_MAX_TOKENS = 64000
SDK_MAX_RETRIES = 5
# Server-side refusal fallback (Claude API only).  The model that actually
# served each response is recorded, so a fallback is never silent.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class MissingKeyError(RuntimeError):
    """No API key is available for a call that is not served from cache."""


class ExtractionError(RuntimeError):
    """The model returned no usable structured output (refusal, truncation)."""


def require_key() -> str:
    key = os.environ.get(ENV_KEY, "").strip()
    if not key:
        raise MissingKeyError(
            f"{ENV_KEY} is not set. Live extraction calls the Anthropic API with your own key:\n"
            f"  1. pip install '.[llm]'\n"
            f"  2. cp .env.example .env, fill in {ENV_KEY}, then export it "
            f"(e.g. `set -a; . ./.env; set +a`)\n"
            f"Offline targets (make verify, make regenerate) never need a key.")
    return key


def resolve_model(cli_value: str | None = None) -> str:
    return cli_value or os.environ.get(ENV_MODEL, "").strip() or DEFAULT_MODEL


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def cache_key(model: str, prompt_sha256: str, source_sha256: str) -> str:
    return sha256_text(f"{model}\n{prompt_sha256}\n{source_sha256}")


def _default_sdk_factory() -> Any:
    try:
        import anthropic  # lazy: only a cache miss needs the SDK
    except ImportError as error:
        raise MissingKeyError(
            "the 'anthropic' package is not installed; run: pip install '.[llm]'") from error
    return anthropic.Anthropic(api_key=require_key(), max_retries=SDK_MAX_RETRIES)


class ExtractionClient:
    """One model, one cache directory, one run log.

    ``sdk_factory`` exists for tests: it is called at most once, and only on
    the first cache miss.
    """

    def __init__(self, model: str, cache_dir: Path = DEFAULT_CACHE_DIR,
                 run_log: Path | None = None, max_tokens: int = DEFAULT_MAX_TOKENS,
                 fallback: bool = True,
                 sdk_factory: Callable[[], Any] = _default_sdk_factory) -> None:
        self.model = model
        self.cache_dir = Path(cache_dir)
        self.run_log = Path(run_log) if run_log else None
        self.max_tokens = max_tokens
        self.fallback = fallback
        self._sdk_factory = sdk_factory
        self._sdk: Any = None

    def cache_path(self, key: str) -> Path:
        return self.cache_dir / f"{key}.json"

    def cached(self, key: str) -> dict | None:
        path = self.cache_path(key)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def call(self, *, system: str, user: str, schema: dict, key: str) -> tuple[dict, dict]:
        """Return (parsed_output, meta). Cache first; the SDK only on a miss."""
        hit = self.cached(key)
        if hit is not None:
            return hit["output"], {**hit["meta"], "cache": "hit"}

        if self._sdk is None:
            self._sdk = self._sdk_factory()
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": {"format": {"type": "json_schema", "schema": schema}},
        }
        # Long article in, long JSON out: stream so the request cannot hit the
        # HTTP timeout, and take the accumulated final message.
        if self.fallback:
            with self._sdk.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default",
                                                **request) as stream:
                message = stream.get_final_message()
        else:
            with self._sdk.messages.stream(**request) as stream:
                message = stream.get_final_message()

        usage = getattr(message, "usage", None)
        meta = {
            "requested_model": self.model,
            "served_by_model": getattr(message, "model", self.model),
            "stop_reason": message.stop_reason,
            "request_id": getattr(message, "_request_id", None),
            "input_tokens": getattr(usage, "input_tokens", None),
            "output_tokens": getattr(usage, "output_tokens", None),
            "utc": datetime.now(timezone.utc).isoformat(),
        }
        self._log({"cache_key": key, **meta})
        if message.stop_reason == "refusal":
            details = getattr(message, "stop_details", None)
            raise ExtractionError(f"model refused (category={getattr(details, 'category', None)})")
        if message.stop_reason == "max_tokens":
            raise ExtractionError(f"output truncated at max_tokens={self.max_tokens}")
        text = next((block.text for block in message.content if block.type == "text"), None)
        if text is None:
            raise ExtractionError(f"no text block in response (stop_reason={message.stop_reason})")
        output = json.loads(text)

        # Only a complete, parsed response is cached; a failure is retried next run.
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path(key).with_suffix(".tmp")
        tmp.write_text(json.dumps({"output": output, "meta": meta}, indent=1, sort_keys=True) + "\n",
                       encoding="utf-8")
        tmp.replace(self.cache_path(key))
        return output, {**meta, "cache": "miss"}

    def _log(self, record: dict) -> None:
        if self.run_log is None:
            return
        self.run_log.parent.mkdir(parents=True, exist_ok=True)
        with self.run_log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
