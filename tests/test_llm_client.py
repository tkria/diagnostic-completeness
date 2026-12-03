"""The LLM client is cache-first and key-gated, and needs no SDK to import.

No network, no key, no ``anthropic`` package: a fake SDK stands in for every
call that would otherwise reach the API.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import llm_client  # noqa: E402

SCHEMA = {"type": "object", "properties": {"x": {"type": "string"}},
          "required": ["x"], "additionalProperties": False}


class FakeStream:
    def __init__(self, message):
        self.message = message

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.message


class FakeSDK:
    """Records every request; answers with a fixed message."""

    def __init__(self, text='{"x": "ok"}', stop_reason="end_turn"):
        self.requests = []
        message = SimpleNamespace(
            content=[SimpleNamespace(type="text", text=text)], stop_reason=stop_reason,
            model="claude-sonnet-5-5", usage=SimpleNamespace(input_tokens=10, output_tokens=5))
        self.messages = SimpleNamespace(stream=self._stream(message))
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream(message)))

    def _stream(self, message):
        def stream(**request):
            self.requests.append(request)
            return FakeStream(message)
        return stream


def never_called():
    raise AssertionError("the SDK must not be constructed on a cache hit")


class LLMClientTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = Path(self.tmp.name) / "cache"

    def tearDown(self):
        self.tmp.cleanup()

    def test_import_is_stdlib_only(self):
        code = ("import sys; sys.modules['anthropic'] = None; "
                f"sys.path.insert(0, {str(REPO / 'scripts')!r}); import llm_client; print('ok')")
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(result.stdout.strip(), "ok", result.stderr)

    def test_require_key_reads_only_anthropic_api_key(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "", "OPENAI_API_KEY": "x"}, clear=False):
            with self.assertRaises(llm_client.MissingKeyError) as raised:
                llm_client.require_key()
        self.assertIn(".env.example", str(raised.exception))
        self.assertIn("pip install", str(raised.exception))
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-test"}):
            self.assertEqual(llm_client.require_key(), "sk-test")

    def test_model_resolution_order(self):
        with mock.patch.dict(os.environ, {"MLB_EXTRACT_MODEL": ""}):
            self.assertEqual(llm_client.resolve_model(), "claude-sonnet-5-5")
        with mock.patch.dict(os.environ, {"MLB_EXTRACT_MODEL": "claude-opus-5-5"}):
            self.assertEqual(llm_client.resolve_model(), "claude-opus-5-5")
            self.assertEqual(llm_client.resolve_model("claude-haiku-5-5"), "claude-haiku-5-5")

    def test_cache_key_is_stable_and_binds_all_three_inputs(self):
        key = llm_client.cache_key("m", "p" * 64, "s" * 64)
        self.assertEqual(key, llm_client.cache_key("m", "p" * 64, "s" * 64))
        self.assertEqual(key, llm_client.sha256_text("m\n" + "p" * 64 + "\n" + "s" * 64))
        self.assertEqual(len({key, llm_client.cache_key("m2", "p" * 64, "s" * 64),
                              llm_client.cache_key("m", "q" * 64, "s" * 64),
                              llm_client.cache_key("m", "p" * 64, "t" * 64)}), 4)

    def test_miss_calls_sdk_once_then_hit_makes_no_call(self):
        sdk = FakeSDK()
        client = llm_client.ExtractionClient("claude-sonnet-5-5", cache_dir=self.cache,
                                             run_log=Path(self.tmp.name) / "log.jsonl",
                                             sdk_factory=lambda: sdk)
        output, meta = client.call(system="s", user="u", schema=SCHEMA, key="k1")
        self.assertEqual((output, meta["cache"]), ({"x": "ok"}, "miss"))
        self.assertEqual(len(sdk.requests), 1)
        request = sdk.requests[0]
        self.assertEqual(request["output_config"]["format"], {"type": "json_schema", "schema": SCHEMA})
        self.assertNotIn("temperature", request)
        self.assertEqual(request["fallbacks"], "default")

        fresh = llm_client.ExtractionClient("claude-sonnet-5-5", cache_dir=self.cache,
                                            sdk_factory=never_called)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            output, meta = fresh.call(system="s", user="u", schema=SCHEMA, key="k1")
        self.assertEqual((output, meta["cache"]), ({"x": "ok"}, "hit"))
        log = [json.loads(line) for line in (Path(self.tmp.name) / "log.jsonl").read_text().splitlines()]
        self.assertEqual([(r["input_tokens"], r["output_tokens"]) for r in log], [(10, 5)])

    def test_no_fallback_uses_plain_endpoint(self):
        sdk = FakeSDK()
        client = llm_client.ExtractionClient("m", cache_dir=self.cache, fallback=False,
                                             sdk_factory=lambda: sdk)
        client.call(system="s", user="u", schema=SCHEMA, key="k2")
        self.assertNotIn("fallbacks", sdk.requests[0])

    def test_refusal_and_truncation_are_not_cached(self):
        for stop_reason in ("refusal", "max_tokens"):
            client = llm_client.ExtractionClient("m", cache_dir=self.cache,
                                                 sdk_factory=lambda: FakeSDK(stop_reason=stop_reason))
            with self.assertRaises(llm_client.ExtractionError):
                client.call(system="s", user="u", schema=SCHEMA, key=stop_reason)
            self.assertFalse(client.cache_path(stop_reason).exists())


if __name__ == "__main__":
    unittest.main()
