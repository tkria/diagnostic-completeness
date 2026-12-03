#!/usr/bin/env python3
"""Build the 370 RareBench-LIRICAL source cases and the 67,692-pair candidate pool.

This is stage 1 of the synthetic benchmark.  It is the source-case and
candidate-pool half of the research repository's
``build_rarebench_lirical_hpo_ladder.py``; that script's randomized-greedy
subset selection (the earlier 100-pair cohort) is not needed for the
185-pair perfect matching and is omitted.

Inputs (fetched and sha256-checked by ``scripts/fetch_upstream.py``):

    upstream/rarebench/data.zip      member data/LIRICAL.jsonl
    upstream/hpo/hp.json             HPO release 2026-06-23
    upstream/hpo/phenotype.hpoa      HPO annotation release 2026-06-23

Outputs (``--out``, default ``work/synthetic_candidates``):

    source_cases.csv      every RareBench-LIRICAL record, included or not, with
                          the eligibility decision
    candidate_pairs.csv   every unequal-disease pair of included sources, with
                          the Resnik symmetric best-match-average similarity
                          and its tercile tier

Eligibility: exactly one OMIM truth, at least one current HPO term, and the
truth disease annotated in the OMIM part of ``phenotype.hpoa``.

Determinism.  The frozen pool was computed by summing best-match maxima while
iterating Python sets, so three of the 67,692 scores differ in the 12th
decimal between two historical builds.  This script sums in sorted order with
``math.fsum``, which is order-independent.  Its scores therefore agree with
the frozen pool to within 1e-9, not necessarily byte-for-byte;
``scripts/compare_synthetic_candidates.py`` checks that every tier is
identical and every score is within tolerance.  The frozen
``data/rarebench_lirical_dual100/candidate_pairs.csv`` remains the canonical
input to the matching.

Standard library only.  No network, no API key, no model inference.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import zipfile
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
UPSTREAM = REPO / "upstream"
ARCHIVE_MEMBER = "data/LIRICAL.jsonl"
OBO_PREFIX = "http://purl.obolibrary.org/obo/HP_"
TIERS = ("low_overlap", "moderate_overlap", "high_overlap")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def quantile(values: list[float], q: float) -> float:
    values = sorted(values)
    point = (len(values) - 1) * q
    lower, upper = math.floor(point), math.ceil(point)
    if lower == upper:
        return values[lower]
    return values[lower] * (upper - point) + values[upper] * (point - lower)


def load_hpo(hpo_json: Path) -> tuple[set[str], dict[str, set[str]]]:
    graph = json.loads(hpo_json.read_text(encoding="utf-8"))["graphs"][0]
    current = {"HP:" + node["id"][len(OBO_PREFIX):] for node in graph["nodes"] if node["id"].startswith(OBO_PREFIX)}
    parents: dict[str, set[str]] = defaultdict(set)
    for edge in graph["edges"]:
        if edge["pred"] == "is_a" and edge["sub"].startswith(OBO_PREFIX) and edge["obj"].startswith(OBO_PREFIX):
            parents["HP:" + edge["sub"][len(OBO_PREFIX):]].add("HP:" + edge["obj"][len(OBO_PREFIX):])
    return current, parents


def load_omim_annotations(hpoa: Path, current: set[str]) -> tuple[dict[str, set[str]], dict[str, str]]:
    terms: dict[str, set[str]] = defaultdict(set)
    names: dict[str, str] = {}
    with hpoa.open(encoding="utf-8", newline="") as handle:
        rows = csv.DictReader((line for line in handle if not line.startswith("#")), delimiter="\t")
        for row in rows:
            if (row["database_id"].startswith("OMIM:") and row["aspect"] == "P"
                    and row["qualifier"].strip().upper() != "NOT" and row["hpo_id"] in current):
                terms[row["database_id"]].add(row["hpo_id"])
                names[row["database_id"]] = row["disease_name"]
    return terms, names


def audit_sources(archive: Path, current: set[str], disease_terms: dict, disease_names: dict) -> tuple[list[dict], Counter]:
    rejections: Counter[str] = Counter()
    rows: list[dict] = []
    with zipfile.ZipFile(archive) as handle:
        raw_lines = handle.read(ARCHIVE_MEMBER).decode("utf-8").splitlines()
    for index, line in enumerate(raw_lines, start=1):
        source_id = f"RareBench-LIRICAL-{index:04d}"
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            rejections["malformed_json"] += 1
            continue
        truths = item.get("RareDisease", [])
        omim_truth = [value for value in truths if isinstance(value, str) and value.startswith("OMIM:")]
        hpo_raw = item.get("Phenotype", [])
        hpo_terms = sorted({value for value in hpo_raw if isinstance(value, str) and value in current})
        exclusion = ""
        if len(omim_truth) != 1:
            exclusion = "not_exactly_one_omim_truth"
        elif not hpo_raw:
            exclusion = "missing_hpo"
        elif not hpo_terms:
            exclusion = "no_current_valid_hpo_terms"
        elif omim_truth[0] not in disease_terms:
            exclusion = "truth_absent_from_current_omim_hpoa"
        if exclusion:
            rejections[exclusion] += 1
        disease_id = omim_truth[0] if len(omim_truth) == 1 else ""
        rows.append({
            "source_case_id": source_id, "included": "false" if exclusion else "true", "exclusion_reason": exclusion,
            "ground_truth_disease_id": disease_id, "ground_truth_disease_name": disease_names.get(disease_id, ""),
            "hpo_terms": ";".join(hpo_terms), "hpo_count": len(hpo_terms),
            "rarebench_truth_ids": ";".join(map(str, truths)), "department": item.get("Department") or "",
        })
    return rows, rejections


def build_candidate_pairs(sources: list[dict], parents: dict, disease_terms: dict) -> tuple[list[dict], float, float]:
    @lru_cache(maxsize=None)
    def ancestors(term: str) -> frozenset[str]:
        result = {term}
        for parent in parents.get(term, ()):
            result.update(ancestors(parent))
        return frozenset(result)

    frequencies: Counter[str] = Counter()
    for terms in disease_terms.values():
        frequencies.update(set().union(*(ancestors(term) for term in terms)))
    information_content = {term: -math.log(count / len(disease_terms)) for term, count in frequencies.items() if count}

    @lru_cache(maxsize=None)
    def resnik(left: str, right: str) -> float:
        return max((information_content.get(term, 0.0) for term in ancestors(left) & ancestors(right)), default=0.0)

    def patient_similarity(left: list[str], right: list[str]) -> float:
        # Sorted inputs and fsum make the sum independent of iteration order.
        forward = math.fsum(max(resnik(a, b) for b in right) for a in left) / len(left)
        backward = math.fsum(max(resnik(b, a) for a in left) for b in right) / len(right)
        return (forward + backward) / 2

    pairs: list[dict] = []
    for offset, left in enumerate(sources):
        for right in sources[offset + 1:]:
            if left["ground_truth_disease_id"] == right["ground_truth_disease_id"]:
                continue
            left_terms = sorted(set(left["hpo_terms"].split(";")))
            right_terms = sorted(set(right["hpo_terms"].split(";")))
            pairs.append({
                "pair_candidate_id": f"RBLP{len(pairs) + 1:06d}",
                "source_case_a": left["source_case_id"], "source_case_b": right["source_case_id"],
                "disease_id_a": left["ground_truth_disease_id"], "disease_name_a": left["ground_truth_disease_name"],
                "disease_id_b": right["ground_truth_disease_id"], "disease_name_b": right["ground_truth_disease_name"],
                "n_hpo_a": left["hpo_count"], "n_hpo_b": right["hpo_count"],
                "patient_profile_similarity_resnik_sbma": f"{patient_similarity(left_terms, right_terms):.12f}",
                "patient_hpo_intersection_count": len(set(left_terms) & set(right_terms)),
                "same_department": str(left["department"] == right["department"]).lower(),
            })
    scores = [float(row["patient_profile_similarity_resnik_sbma"]) for row in pairs]
    lower_cut, upper_cut = quantile(scores, 1 / 3), quantile(scores, 2 / 3)
    for row in pairs:
        score = float(row["patient_profile_similarity_resnik_sbma"])
        row["tier"] = TIERS[0] if score <= lower_cut else TIERS[1] if score <= upper_cut else TIERS[2]
    return pairs, lower_cut, upper_cut


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--upstream-dir", default=str(UPSTREAM))
    parser.add_argument("--out", default=str(REPO / "work" / "synthetic_candidates"))
    args = parser.parse_args()
    upstream = Path(args.upstream_dir)
    archive, hpo_json, hpoa = upstream / "rarebench" / "data.zip", upstream / "hpo" / "hp.json", upstream / "hpo" / "phenotype.hpoa"
    for path in (archive, hpo_json, hpoa):
        if not path.exists():
            raise SystemExit(f"missing upstream input {path}; run `make fetch` first")
    out = Path(args.out).resolve()
    if (REPO / "data") in out.parents or out == REPO / "data":
        raise SystemExit("refusing to write under data/: the frozen release is never overwritten")

    current, parents = load_hpo(hpo_json)
    disease_terms, disease_names = load_omim_annotations(hpoa, current)
    audit_rows, rejections = audit_sources(archive, current, disease_terms, disease_names)
    sources = [row for row in audit_rows if row["included"] == "true"]
    pairs, lower_cut, upper_cut = build_candidate_pairs(sources, parents, disease_terms)

    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "source_cases.csv", audit_rows)
    write_csv(out / "candidate_pairs.csv", pairs)
    summary = {
        "raw_cases": len(audit_rows) + rejections["malformed_json"], "eligible_cases": len(sources),
        "exclusions": dict(rejections), "candidate_pairs": len(pairs),
        "tier_boundaries": [lower_cut, upper_cut], "tier_sizes": dict(Counter(row["tier"] for row in pairs)),
        "inputs_sha256": {path.name: sha256(path) for path in (archive, hpo_json, hpoa)},
        "outputs_sha256": {name: sha256(out / name) for name in ("source_cases.csv", "candidate_pairs.csv")},
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
