"""The live-extraction CLI fails closed without a key, never writes under
data/, and asks the API for exactly the shape of the frozen extraction records.

No network and no key: the article used here is a synthetic placeholder, not
published text.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import extract_phenotypes  # noqa: E402
import llm_client  # noqa: E402

PLACEHOLDER_XML = ("<article><front><article-title>Placeholder</article-title></front>"
                   "<body><sec><title>Case</title><p>Synthetic placeholder sentence one.</p>"
                   "</sec></body></article>")


def schema_keys(schema: dict, path: str = "") -> set[str]:
    keys = set()
    for name, sub in schema.get("properties", {}).items():
        keys.add(path + name)
        if sub.get("type") == "object":
            keys |= schema_keys(sub, f"{path}{name}.")
        elif sub.get("type") == "array" and sub["items"].get("type") == "object":
            keys |= schema_keys(sub["items"], f"{path}{name}[].")
    return keys


def all_objects_closed(schema: dict) -> bool:
    if schema.get("type") == "object":
        if schema.get("additionalProperties") is not False or set(schema["required"]) != set(schema["properties"]):
            return False
        return all(all_objects_closed(sub) for sub in schema["properties"].values())
    if schema.get("type") == "array":
        return all_objects_closed(schema["items"])
    return True


class ExtractPhenotypesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sources = self.root / "sources"
        self.sources.mkdir()
        (self.sources / "PMC0000001.xml").write_text(PLACEHOLDER_XML)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *argv):
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            try:
                status = extract_phenotypes.main(list(argv))
            except SystemExit as exit_:
                status = exit_.code
        return status, out.getvalue(), err.getvalue()

    def test_missing_key_exits_2_and_writes_nothing(self):
        out = self.root / "out"
        cache = self.root / "cache"
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            status, _, err = self.run_cli("--source-dir", str(self.sources), "--pmcids", "PMC0000001",
                                          "--out", str(out), "--cache-dir", str(cache))
        self.assertEqual(status, 2)
        self.assertIn("ANTHROPIC_API_KEY", err)
        self.assertFalse(out.exists())
        self.assertFalse(cache.exists())

    def test_dry_run_needs_no_key_and_writes_nothing(self):
        out = self.root / "out"
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            status, stdout, _ = self.run_cli("--source-dir", str(self.sources), "--pmcids", "PMC0000001",
                                             "--out", str(out), "--cache-dir", str(self.root / "c"),
                                             "--dry-run")
        self.assertEqual(status, 0)
        report = json.loads(stdout)
        self.assertEqual(report["calls"][0]["pmcid"], "PMC0000001")
        self.assertFalse(report["calls"][0]["cached"])
        self.assertFalse(out.exists())

    def test_refuses_to_write_under_data(self):
        for flag in ("--out", "--cache-dir"):
            with self.subTest(flag=flag):
                target = REPO / "data" / "public_multilocus_v2" / "extraction_live"
                status, _, err = self.run_cli("--source-dir", str(self.sources), "--pmcids", "PMC0000001",
                                              flag, str(target), "--dry-run")
                self.assertNotEqual(status, 0)
                self.assertIn("data/", str(status) + err)
                self.assertFalse(target.exists())

    def test_cache_hit_runs_without_key_and_adds_provenance(self):
        cache = self.root / "cache"
        system, prompt_sha = extract_phenotypes.load_prompt()
        source = extract_phenotypes.build_source_text("PMC0000001", self.sources)
        model = llm_client.resolve_model()
        key = llm_client.cache_key(model, prompt_sha, llm_client.sha256_text(source))
        record = {"pmcid": "PMC0000001", "title": "Placeholder", "doi": "", "license_as_stated": "",
                  "verdict": "not_relevant", "notes": "", "patients": [], "excluded_within_source": []}
        cache.mkdir()
        (cache / f"{key}.json").write_text(json.dumps(
            {"output": record, "meta": {"requested_model": model, "served_by_model": model, "utc": "t"}}))
        out = self.root / "out"
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}), \
                mock.patch.object(llm_client, "_default_sdk_factory",
                                  side_effect=AssertionError("no SDK on a cache hit")):
            status, _, err = self.run_cli("--source-dir", str(self.sources), "--pmcids", "PMC0000001",
                                          "--out", str(out), "--cache-dir", str(cache))
        self.assertEqual(status, 0, err)
        written = json.loads((out / "PMC0000001.json").read_text())
        provenance = written.pop("extraction_provenance")
        self.assertEqual(written, record)
        self.assertEqual(provenance["cache_key"], key)
        self.assertEqual(provenance["prompt_sha256"], prompt_sha)
        self.assertEqual(provenance["prompt_file"], "prompts/extraction_v1.md")

    def test_schema_matches_frozen_extraction_shape(self):
        """Every field the protocol defines, and that the frozen records carry,
        is requested; nothing undocumented is."""
        expected = {
            "pmcid", "title", "doi", "license_as_stated", "verdict", "notes", "patients",
            "excluded_within_source", "excluded_within_source[].patient_id_as_published",
            "excluded_within_source[].reason",
            "patients[].patient_id_as_published", "patients[].location", "patients[].diagnoses",
            "patients[].phenotype_text_verbatim", "patients[].phenotype_text_locations",
            "patients[].eligibility_concerns", "patients[].explicit_hpo_ids",
            "patients[].explicit_hpo_ids_location",
            "patients[].diagnoses[].label_verbatim", "patients[].diagnoses[].gene",
            "patients[].diagnoses[].variant", "patients[].diagnoses[].zygosity_inheritance",
            "patients[].diagnoses[].pathogenicity_as_stated", "patients[].diagnoses[].phenotype_relevant",
        }
        self.assertEqual(schema_keys(extract_phenotypes.EXTRACTION_SCHEMA), expected)
        self.assertTrue(all_objects_closed(extract_phenotypes.EXTRACTION_SCHEMA))

    def test_schema_matches_shipped_records_when_present(self):
        """Cross-check against whatever frozen extraction records the repo ships.

        Only the article-level and diagnosis-level fields are compared: those
        carry identifiers and short labels, which survive prose stripping
        unchanged, whereas the phenotype-text fields may be replaced by hash
        stubs in a released checkout.
        """
        records = sorted((REPO / "data" / "public_multilocus_v2" / "extraction").glob("PMC*.json"))
        if not records:
            self.skipTest("no frozen extraction records in this checkout")
        requested = schema_keys(extract_phenotypes.EXTRACTION_SCHEMA)
        top, diagnosis = set(), set()
        for path in records:
            record = json.loads(path.read_text())
            top |= set(record)
            for patient in record.get("patients", []):
                for item in patient.get("diagnoses", []):
                    diagnosis |= {f"patients[].diagnoses[].{key}" for key in item}
        self.assertEqual(diagnosis, {key for key in requested if key.startswith("patients[].diagnoses[].")})
        core = {"pmcid", "title", "doi", "license_as_stated", "verdict", "notes", "patients"}
        self.assertLessEqual(core, top)
        self.assertLessEqual(core, requested)

if __name__ == "__main__":
    unittest.main()
