"""Release hygiene: offline paths stay offline, nothing private is shipped,
and the upstream lock pins every external input."""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"

# Scripts on the offline and no-key paths: none may import a model client.
NO_MODEL_CLIENT = [
    "rebuild_synthetic_dataset.py", "rebuild_natural_dataset.py", "validate_dataset_reproduction.py",
    "regenerate_synthetic.py", "regenerate_literature.py", "rehydrate_prose.py", "prose_locator.py",
    "fetch_upstream.py", "build_synthetic_candidates.py", "assemble_public_multilocus_v2.py",
    "verify_extraction_verbatim.py", "build_natural_source_validation.py",
]
CLIENT_IMPORT = re.compile(r"^\s*(import|from)\s+(anthropic|openai|boto3|botocore)\b", re.M)


class OfflinePaths(unittest.TestCase):
    def test_no_model_client_imports(self):
        for name in NO_MODEL_CLIENT:
            self.assertIsNone(CLIENT_IMPORT.search((SCRIPTS / name).read_text(encoding="utf-8")), name)

    def test_writers_refuse_data_dir(self):
        for script, args in (("build_synthetic_candidates.py", ["--out", str(REPO / "data" / "x")]),
                             ("rehydrate_prose.py", ["--corpus", "unused", "--out", str(REPO / "data" / "x")])):
            completed = subprocess.run([sys.executable, str(SCRIPTS / script), *args],
                                       cwd=REPO, capture_output=True, text=True)
            self.assertNotEqual(completed.returncode, 0, script)
            self.assertFalse((REPO / "data" / "x").exists())


class Sanitize(unittest.TestCase):
    def test_tree_is_clean(self):
        completed = subprocess.run([sys.executable, str(SCRIPTS / "sanitize_release.py"), "--check"],
                                   cwd=REPO, capture_output=True, text=True)
        self.assertEqual(completed.returncode, 0, completed.stdout[-2000:])

    def test_checker_catches_a_planted_key(self):
        sys.path.insert(0, str(SCRIPTS))
        import sanitize_release
        with tempfile.TemporaryDirectory() as tmp:
            planted = Path(tmp) / "leak.txt"
            planted.write_text("token = " + "sk-" + "ant-" + "x" * 30 + "\n", encoding="utf-8")
            original = sanitize_release.REPO
            sanitize_release.REPO = Path(tmp)
            try:
                problems = sanitize_release.scan_text([planted], [])
            finally:
                sanitize_release.REPO = original
        self.assertTrue(any("Anthropic API key" in problem for problem in problems))


class Checksums(unittest.TestCase):
    def test_every_released_file_matches_sha256sums(self):
        import hashlib
        data = REPO / "data"
        listed = {}
        for line in (data / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
            digest, name = line.split("  ", 1)
            listed[name] = digest
        on_disk = {path.relative_to(data).as_posix() for path in data.rglob("*")
                   if path.is_file() and path.name != "SHA256SUMS" and not path.name.startswith(".")
                   and "__pycache__" not in path.parts}
        self.assertEqual(set(listed), on_disk)
        for name, digest in listed.items():
            self.assertEqual(hashlib.sha256((data / name).read_bytes()).hexdigest(), digest, name)


class UpstreamLock(unittest.TestCase):
    def test_every_input_is_pinned_to_a_versioned_url(self):
        lock = json.loads((REPO / "upstream.lock.json").read_text(encoding="utf-8"))
        self.assertEqual({item["path"] for item in lock["files"]},
                         {"rarebench/data.zip", "hpo/hp.json", "hpo/hp.obo", "hpo/phenotype.hpoa"})
        for item in lock["files"]:
            self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
            if item["path"].startswith("hpo/"):
                self.assertIn("/releases/download/v2026-06-23/", item["url"])

    def test_hpo_pin_matches_the_curation_record(self):
        lock = {item["path"]: item for item in
                json.loads((REPO / "upstream.lock.json").read_text(encoding="utf-8"))["files"]}
        quality = json.loads((REPO / "data" / "public_multilocus_v2" / "quality_control.json").read_text(encoding="utf-8"))
        self.assertEqual(quality["hpo_obo_sha256"], lock["hpo/hp.obo"]["sha256"])


if __name__ == "__main__":
    unittest.main()
