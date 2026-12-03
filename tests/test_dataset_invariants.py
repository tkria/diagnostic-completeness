"""Invariants of the released datasets, checked from the files themselves.

Each count here is a published number.  If a file changes so that one of
them no longer holds, the release has changed and these tests must fail.
"""
from __future__ import annotations

import csv
import importlib.util
import json
import unittest
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def read_table(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t" if path.suffix == ".tsv" else ","))


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SyntheticCohort(unittest.TestCase):
    def setUp(self):
        self.singles = read_jsonl(DATA / "rbl370_dual185" / "frozen_singles.jsonl")
        self.pairs = read_jsonl(DATA / "rbl370_dual185" / "frozen_pairs.jsonl")

    def test_counts(self):
        self.assertEqual(len(self.singles), 370)
        self.assertEqual(len(self.pairs), 185)

    def test_perfect_matching(self):
        used = Counter(source for pair in self.pairs for source in (pair["source_case_a"], pair["source_case_b"]))
        self.assertEqual(set(used), {single["case_id"] for single in self.singles})
        self.assertTrue(all(count == 1 for count in used.values()))

    def test_two_distinct_truths_per_dual(self):
        for pair in self.pairs:
            self.assertEqual(len({truth["disease_id"] for truth in pair["truth"]}), 2, pair["pair_id"])

    def test_tier_quotas(self):
        self.assertEqual(sorted(Counter(pair["tier"] for pair in self.pairs).values()), [61, 62, 62])

    def test_union_profiles(self):
        singles = {single["case_id"]: set(single["hpo_terms"]) for single in self.singles}
        for pair in self.pairs:
            union = singles[pair["source_case_a"]] | singles[pair["source_case_b"]]
            self.assertEqual(pair["hpo_terms"], sorted(union), pair["pair_id"])

    def test_candidate_pool(self):
        pool = read_table(DATA / "rarebench_lirical_dual100" / "candidate_pairs.csv")
        self.assertEqual(len(pool), 67692)
        self.assertEqual(Counter(row["tier"] for row in pool),
                         {"low_overlap": 22564, "moderate_overlap": 22564, "high_overlap": 22564})

    def test_mixed_view_covers_every_case(self):
        public = read_jsonl(DATA / "rbl370_dual185" / "mixed_cardinality" / "cases_public.jsonl")
        self.assertEqual(len(public), 555)


class NaturalCohort(unittest.TestCase):
    def setUp(self):
        self.released = read_jsonl(DATA / "public_multilocus_v2" / "included_cases.jsonl")
        self.primary = read_jsonl(DATA / "public_multilocus_natural_eval_v1" / "frozen_primary81.jsonl")
        self.strict = read_jsonl(DATA / "public_multilocus_natural_eval_v1" / "frozen_strict46.jsonl")

    def test_counts(self):
        self.assertEqual(len(self.released), 109)
        self.assertEqual(len(self.primary), 81)
        self.assertEqual(len(self.strict), 46)

    def test_strata(self):
        cardinality = Counter(case["n_established_diagnoses"] == 2 for case in self.primary)
        self.assertEqual(cardinality[True], 71)
        self.assertEqual(cardinality[False], 10)

    def test_strict_is_nested(self):
        self.assertLessEqual({case["case_id"] for case in self.strict}, {case["case_id"] for case in self.primary})

    def test_primary_ids_are_canonical(self):
        self.assertEqual([case["case_id"] for case in self.primary], [f"NAT81_{i:03d}" for i in range(1, 82)])

    def test_primary_drawn_from_released(self):
        released = {row["case_id"] for row in self.released}
        self.assertTrue(all(case["upstream_case_id"] in released for case in self.primary))

    def test_model_facing_input_carries_no_truth(self):
        rows = read_jsonl(DATA / "public_multilocus_natural_eval_v1" / "inference_input" / "frozen_pairs.jsonl")
        self.assertEqual(len(rows), 81)
        self.assertTrue(all(set(row) == {"case_id", "hpo_terms", "n_union_hpo"} for row in rows))

    def test_extraction_records_cover_every_source(self):
        records = sorted(path.stem for path in (DATA / "public_multilocus_v2" / "extraction").glob("PMC*.json"))
        selection = [row["pmcid"] for row in read_table(DATA / "public_multilocus_v2" / "source_selection.csv")]
        self.assertEqual(len(records), 87)
        self.assertEqual(records, sorted(selection))
        self.assertLessEqual({row["source_pmcid"] for row in self.released}, set(records))


class SourceFidelity(unittest.TestCase):
    def setUp(self):
        self.cases = read_table(DATA / "natural_source_validation" / "case_validation.tsv")
        self.subsets = read_table(DATA / "natural_source_validation" / "subset_membership.tsv")

    def test_statuses(self):
        self.assertEqual(Counter(row["overall_status"] for row in self.cases),
                         {"CONFIRMED": 62, "AMBIGUOUS": 11, "UNSUPPORTED": 8})

    def test_subsets_nested(self):
        b = {row["canonical_case_id"] for row in self.subsets if row["in_B_EXCLUDE_UNSUPPORTED"] == "True"}
        c = {row["canonical_case_id"] for row in self.subsets if row["in_C_CONFIRMED_ONLY"] == "True"}
        self.assertEqual((len(self.subsets), len(b), len(c)), (81, 73, 62))
        self.assertLessEqual(c, b)

    def test_confirmed_62_is_not_the_molecular_62(self):
        released = read_jsonl(DATA / "public_multilocus_v2" / "included_cases.jsonl")
        molecular = {row["case_id"] for row in released
                     if row["n_diagnoses_with_stated_variant_class"] >= row["n_established_diagnoses"]}
        primary = read_jsonl(DATA / "public_multilocus_natural_eval_v1" / "frozen_primary81.jsonl")
        upstream = {case["case_id"]: case["upstream_case_id"] for case in primary}
        confirmed = {upstream[row["canonical_case_id"]] for row in self.subsets
                     if row["in_C_CONFIRMED_ONLY"] == "True"}
        self.assertEqual(len(molecular), 62)
        self.assertNotEqual(molecular, confirmed)


class SearchProtocol(unittest.TestCase):
    def test_sixteen_search_phrases(self):
        self.assertEqual(len(load_script("search_public_multilocus_v2").PHRASES), 16)

    def test_triage_bucket_follows_title_signals(self):
        """High iff a signal term is in the title; medium iff only in the
        title or abstract; low otherwise.  Rechecked from the released table."""
        terms = load_script("screen_public_multilocus_v2").SIGNAL_TERMS
        rows = read_table(DATA / "public_multilocus_v2" / "screening_triage.csv")
        self.assertEqual(len(rows), 636)
        for row in rows:
            title = [term for term in terms if term in row["title"].lower()]
            expected = "high" if title else "medium" if row["title_abstract_signals"] else "low"
            self.assertEqual(row["triage_bucket"], expected, row["epmc_id"])
        self.assertEqual(Counter(row["triage_bucket"] for row in rows), {"high": 100, "medium": 138, "low": 398})


if __name__ == "__main__":
    unittest.main()
