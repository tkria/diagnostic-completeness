"""The pointer encoding: exact round trip, no prose in the encoding, and a
refusal to return anything but the original text.

Uses a synthetic source written by the test, never a real article.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
from prose_locator import decode, encode, load_parts, split_words  # noqa: E402

SOURCE_XML = """<article><body><sec><title>Case report</title>
<p>The proband, a 7&#8209;year&#8209;old boy, presented with <italic>global developmental delay</italic>,
hypotonia and recurrent seizures. MRI showed cerebellar hypoplasia.</p>
<table-wrap><table><tr><td>Microcephaly</td><td>Yes</td></tr></table></table-wrap>
</sec></body></article>"""


class ProseLocator(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        corpus = Path(self.tmp.name)
        (corpus / "fulltext").mkdir()
        (corpus / "fulltext" / "PMC0000001.xml").write_text(SOURCE_XML, encoding="utf-8")
        self.corpus = corpus
        self.parts = load_parts("PMC0000001", corpus)

    def tearDown(self):
        self.tmp.cleanup()

    def test_verbatim_round_trip(self):
        fragment = "The proband, a 7-year-old boy, presented with global developmental delay, hypotonia and recurrent seizures"
        encoding = encode(fragment, self.parts)
        literals = [entry["w"] for entry in encoding["layout"] if isinstance(entry, dict)]
        self.assertEqual(literals, ["a", "7"])  # short words and numbers are kept by design
        self.assertEqual(decode(encoding, self.parts), fragment)

    def test_fragments_joined_across_the_source(self):
        fragment = "MRI showed cerebellar hypoplasia. || Microcephaly: Yes"
        encoding = encode(fragment, self.parts)
        self.assertEqual(decode(encoding, self.parts), fragment)

    def test_word_missing_from_source_is_kept_alone(self):
        fragment = "Table 1: Microcephaly"
        encoding = encode(fragment, self.parts)
        literals = [entry["w"] for entry in encoding["layout"] if isinstance(entry, dict)]
        self.assertEqual(literals, ["Table", "1"])  # absent from the source; a number
        self.assertEqual(decode(encoding, self.parts), fragment)

    def test_encoding_carries_no_source_wording(self):
        fragment = "presented with global developmental delay, hypotonia and recurrent seizures"
        serialized = json.dumps(encode(fragment, self.parts))
        for word in ("presented", "global", "developmental", "hypotonia", "seizures"):
            self.assertNotIn(word, serialized)

    def test_case_is_preserved(self):
        fragment = "MRI showed"
        self.assertEqual(decode(encode(fragment, self.parts), self.parts), fragment)

    def test_changed_source_is_refused(self):
        fragment = "presented with global developmental delay"
        encoding = encode(fragment, self.parts)
        (self.corpus / "fulltext" / "PMC0000001.xml").write_text(
            SOURCE_XML.replace("global developmental", "severe developmental"), encoding="utf-8")
        self.assertIsNone(decode(encoding, load_parts("PMC0000001", self.corpus)))

    def test_rerendered_paragraph_is_recovered(self):
        """A service re-renders the article: a label moves into the paragraph
        and the front matter changes.  The paragraph's ID changes, but its
        words are found again at a shifted offset and checked."""
        fragment = "hypotonia and recurrent seizures. MRI showed cerebellar hypoplasia"
        encoding = encode(fragment, self.parts)
        rerendered = SOURCE_XML.replace("<p>The proband", "<p>Case 1. The proband").replace(
            "<article>", "<article><front><article-meta><pub-date>2031</pub-date></article-meta></front>")
        (self.corpus / "fulltext" / "PMC0000001.xml").write_text(rerendered, encoding="utf-8")
        self.assertEqual(decode(encoding, load_parts("PMC0000001", self.corpus)), fragment)

    def test_missing_part_is_refused(self):
        encoding = encode("hypotonia and recurrent seizures", self.parts)
        self.assertIsNone(decode(encoding, []))

    def test_split_words_alternates(self):
        self.assertEqual(split_words("a-b, c"), ["", "a", "-", "b", ", ", "c", ""])


class ReleasedEncodings(unittest.TestCase):
    """Every released extraction record withholds its phenotype text."""

    def test_all_records_encoded(self):
        records = sorted((REPO / "data" / "public_multilocus_v2" / "extraction").glob("PMC*.json"))
        self.assertEqual(len(records), 87)
        longest_literal_run = 0
        for path in records:
            for patient in json.loads(path.read_text(encoding="utf-8")).get("patients") or []:
                self.assertIsNone(patient["phenotype_text_verbatim"], path.name)
                run = 0
                for entry in patient["phenotype_text_encoding"]["layout"]:
                    if isinstance(entry, dict) and not (entry["w"].isdigit() or len(entry["w"]) <= 2):
                        run += 1
                        longest_literal_run = max(longest_literal_run, run)
                    elif isinstance(entry, list):
                        run = 0
        # Numbers and words of one or two letters are kept literally by design;
        # no run of more than four longer literal words may appear.
        self.assertLessEqual(longest_literal_run, 4)


if __name__ == "__main__":
    unittest.main()
