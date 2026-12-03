#!/usr/bin/env python3
"""Freeze the v2 rbl370/dual185 benchmark: a perfect matching of all 370
RareBench-LIRICAL source cases into 185 disjoint unequal-disease duals.

Unlike scripts/build_rarebench_lirical_hpo_ladder.py (dual100's builder,
which selects a subset of 100 disjoint pairs via randomized-greedy trials),
this script computes an *exact* perfect matching -- every one of the 370
sources is used in exactly one pair -- via deterministic CP-SAT integer
programming (ortools), because dual100's random-trial approach is not
expected to reliably find a full 185-pair perfect matching under tier
quotas (it was designed for partial coverage).

No new similarity computation happens here. The Resnik symmetric-BMA
scores, tier assignment, and tercile cutpoints are read verbatim from the
already-frozen data/rarebench_lirical_dual100/{source_cases,candidate_pairs}.csv
(370 sources x 67,692 cross-disease candidate pairs, terciles computed on
2026-08-31 and unchanged since). This script deliberately does not touch
either of those files.

Two-stage CP-SAT objective (both linear, both deterministic):
  Stage 1: minimize the spread (max - min) of per-tier mean union-HPO-count,
           where quotas are fixed (62/62/61) so "mean" reduces to a linear
           function of "sum" -- see build_objective_terms().
  Stage 2: fix the stage-1 objective value; minimize the sum of candidate-
           pair-ID ranks among selected pairs (deterministic tie-break).

Refuses to overwrite frozen outputs, matching the project's established
freeze discipline.

In this repository the frozen outputs live in ``data/rbl370_dual185`` and are
never rewritten: ``make regenerate`` re-solves into ``work/rbl370_dual185``
and ``scripts/compare_synthetic_rebuild.py`` checks that the same 185 pairs
come back.  Needs the ``solver`` extra (``ortools==9.15.6755``).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from ortools.sat.python import cp_model

ROOT = Path(__file__).resolve().parents[1]
DUAL100 = ROOT / "data" / "rarebench_lirical_dual100"
OUT = ROOT / "work" / "rbl370_dual185"
SEED = 20260905
TIER_QUOTAS_BASE = {"low_overlap": 62, "moderate_overlap": 62, "high_overlap": 61}  # provisional; smallest-pool tier gets 61 (see assign_quotas)
SOLVE_TIME_LIMIT_SECONDS = 300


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


def load_sources() -> dict[str, dict]:
    with (DUAL100 / "source_cases.csv").open(encoding="utf-8", newline="") as handle:
        rows = [row for row in csv.DictReader(handle) if row["included"] == "true"]
    if len(rows) != 370:
        raise RuntimeError(f"Expected 370 eligible sources in dual100's source_cases.csv, found {len(rows)}")
    return {row["source_case_id"]: row for row in rows}


def load_candidate_pairs() -> list[dict]:
    with (DUAL100 / "candidate_pairs.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if len(rows) != 67692:
        raise RuntimeError(f"Expected 67,692 candidate pairs in dual100's candidate_pairs.csv, found {len(rows)}")
    return rows


def assign_quotas(pairs: list[dict]) -> dict[str, int]:
    """The 61-quota goes to the tier with the smallest raw candidate-pair
    pool; ties (all three tiers are terciles of the same 67,692-pair pool,
    so an exact tie is expected) are broken by ascending tier-name string,
    a rule fixed here rather than hand-picked."""
    pool_sizes = Counter(row["tier"] for row in pairs)
    tiers_by_pool = sorted(pool_sizes.items(), key=lambda kv: (kv[1], kv[0]))
    smallest_tier = tiers_by_pool[0][0]
    quotas = {"low_overlap": 62, "moderate_overlap": 62, "high_overlap": 62}
    quotas[smallest_tier] = 61
    return quotas, dict(pool_sizes)


def pair_rank(pair_candidate_id: str) -> int:
    match = re.match(r"RBLP(\d+)", pair_candidate_id)
    if not match:
        raise ValueError(f"Unexpected pair_candidate_id format: {pair_candidate_id!r}")
    return int(match.group(1))


def solve_matching(pairs: list[dict], quotas: dict[str, int], sources: dict[str, dict]) -> tuple[list[dict], dict]:
    node_index = {sid: i for i, sid in enumerate(sorted(sources))}
    n_nodes = len(node_index)

    union_count = []
    for row in pairs:
        n_a, n_b, inter = int(row["n_hpo_a"]), int(row["n_hpo_b"]), int(row["patient_hpo_intersection_count"])
        union_count.append(n_a + n_b - inter)

    tiers = ("low_overlap", "moderate_overlap", "high_overlap")
    tier_of = [row["tier"] for row in pairs]

    model = cp_model.CpModel()
    x = [model.NewBoolVar(f"x{i}") for i in range(len(pairs))]

    # Perfect matching: each of the 370 sources covered by exactly one selected pair.
    incident = defaultdict(list)
    for i, row in enumerate(pairs):
        incident[row["source_case_a"]].append(i)
        incident[row["source_case_b"]].append(i)
    for sid in sources:
        model.Add(sum(x[i] for i in incident[sid]) == 1)

    # Tier quotas.
    for tier in tiers:
        idx = [i for i in range(len(pairs)) if tier_of[i] == tier]
        model.Add(sum(x[i] for i in idx) == quotas[tier])

    # Stage 1 objective: minimize spread of per-tier mean union-HPO-count.
    # With quotas fixed, mean_T = sum_T / quota_T. Common integer scale:
    # M = lcm(quotas) computed generically below (quotas are 61,62,62 in
    # the expected case, lcm = 61*62 = 3782, but computed generally in
    # case a future relaxation changes them -- see assign_quotas fallback).
    import math
    lcm = 1
    for q in set(quotas.values()):
        lcm = lcm * q // math.gcd(lcm, q)
    scale = {tier: lcm // quotas[tier] for tier in tiers}

    tier_scaled_sum = {}
    tier_scaled_upper_bound = {}
    for tier in tiers:
        idx = [i for i in range(len(pairs)) if tier_of[i] == tier]
        max_possible = sum(union_count[i] for i in idx) * scale[tier]  # loose upper bound for domain
        var = model.NewIntVar(0, max_possible, f"scaled_sum_{tier}")
        model.Add(var == sum(union_count[i] * x[i] for i in idx) * scale[tier])
        tier_scaled_sum[tier] = var
        tier_scaled_upper_bound[tier] = max_possible

    overall_upper_bound = max(tier_scaled_upper_bound.values())
    max_var = model.NewIntVar(0, overall_upper_bound, "max_scaled")
    min_var = model.NewIntVar(0, overall_upper_bound, "min_scaled")
    model.AddMaxEquality(max_var, list(tier_scaled_sum.values()))
    model.AddMinEquality(min_var, list(tier_scaled_sum.values()))
    spread = model.NewIntVar(0, overall_upper_bound, "spread")
    model.Add(spread == max_var - min_var)
    model.Minimize(spread)

    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = SEED
    solver.parameters.max_time_in_seconds = SOLVE_TIME_LIMIT_SECONDS
    status1 = solver.Solve(model)
    if status1 not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError(f"Stage-1 CP-SAT solve failed: status={solver.StatusName(status1)}")
    stage1_status = solver.StatusName(status1)
    stage1_spread = solver.Value(spread)
    stage1_wall = solver.WallTime()

    # Stage 2: fix the stage-1 objective value, minimize sum of pair-ID
    # ranks among selected pairs (deterministic tie-break).
    model.Add(spread == stage1_spread)
    rank = [pair_rank(row["pair_candidate_id"]) for row in pairs]
    model.Minimize(sum(rank[i] * x[i] for i in range(len(pairs))))

    solver2 = cp_model.CpSolver()
    solver2.parameters.num_search_workers = 1
    solver2.parameters.random_seed = SEED
    solver2.parameters.max_time_in_seconds = SOLVE_TIME_LIMIT_SECONDS
    status2 = solver2.Solve(model)
    if status2 not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError(f"Stage-2 CP-SAT solve failed: status={solver2.StatusName(status2)}")

    selected = [pairs[i] for i in range(len(pairs)) if solver2.Value(x[i]) == 1]
    try:
        from importlib.metadata import version as pkg_version
        solver_version = f"ortools=={pkg_version('ortools')}"
    except Exception:
        solver_version = "unknown"
    solver_meta = {
        "solver_version": solver_version,
        "stage1_status": stage1_status, "stage1_objective_spread": stage1_spread, "stage1_wall_seconds": stage1_wall,
        "stage2_status": solver2.StatusName(status2), "stage2_objective_rank_sum": solver2.ObjectiveValue(),
        "stage2_wall_seconds": solver2.WallTime(),
        "num_search_workers": 1, "random_seed": SEED, "lcm_scale": lcm, "per_tier_scale": scale,
    }
    return selected, solver_meta


def build_frozen_records(selected: list[dict], sources: dict[str, dict], quotas: dict[str, int]) -> tuple[list[dict], list[dict]]:
    tier_count: Counter[str] = Counter()
    pairs_out: list[dict] = []
    for pair in sorted(selected, key=lambda row: (row["tier"], float(row["patient_profile_similarity_resnik_sbma"]), row["pair_candidate_id"])):
        tier_count[pair["tier"]] += 1
        width = max(2, len(str(max(quotas.values()))))
        pair_id = f"RBL185_{pair['tier'].replace('_overlap', '').upper()}_{tier_count[pair['tier']]:0{width}d}"
        left, right = sources[pair["source_case_a"]], sources[pair["source_case_b"]]
        left_terms, right_terms = set(left["hpo_terms"].split(";")), set(right["hpo_terms"].split(";"))
        union = sorted(left_terms | right_terms)
        subsumption_a_in_b = len(left_terms & right_terms) / len(left_terms) if left_terms else 0.0
        subsumption_b_in_a = len(left_terms & right_terms) / len(right_terms) if right_terms else 0.0
        pairs_out.append({
            "pair_id": pair_id, "tier": pair["tier"], "pair_candidate_id": pair["pair_candidate_id"],
            "source_case_a": left["source_case_id"], "source_case_b": right["source_case_id"],
            "truth": [
                {"disease_id": left["ground_truth_disease_id"], "disease_name": left["ground_truth_disease_name"]},
                {"disease_id": right["ground_truth_disease_id"], "disease_name": right["ground_truth_disease_name"]},
            ],
            "hpo_terms": union, "n_union_hpo": len(union),
            "patient_profile_similarity_resnik_sbma": float(pair["patient_profile_similarity_resnik_sbma"]),
            "patient_hpo_intersection_count": int(pair["patient_hpo_intersection_count"]),
            # Degenerate-pair covariates (frozen before any inference; plan section 4 / critique C-9):
            "min_member_hpo_count": min(len(left_terms), len(right_terms)),
            "subsumption_fraction_a_in_b": subsumption_a_in_b,
            "subsumption_fraction_b_in_a": subsumption_b_in_a,
            "max_subsumption_fraction": max(subsumption_a_in_b, subsumption_b_in_a),
        })
    singles_out = [
        {"case_id": sid, "source_case_id": sid,
         "truth": [{"disease_id": row["ground_truth_disease_id"], "disease_name": row["ground_truth_disease_name"]}],
         "hpo_terms": row["hpo_terms"].split(";"), "n_hpo": int(row["hpo_count"]),
         "rarebench_truth_ids": row["rarebench_truth_ids"], "department": row["department"]}
        for sid, row in sorted(sources.items())
    ]
    return singles_out, pairs_out


def run_qc(singles_out: list[dict], pairs_out: list[dict], quotas: dict[str, int]) -> dict:
    all_source_ids_in_pairs = []
    for p in pairs_out:
        all_source_ids_in_pairs.extend([p["source_case_a"], p["source_case_b"]])
    counts = Counter(all_source_ids_in_pairs)
    duplicate_pair_ids = Counter(p["pair_id"] for p in pairs_out)
    same_disease = sum(1 for p in pairs_out if p["truth"][0]["disease_id"] == p["truth"][1]["disease_id"])
    tier_counts = Counter(p["tier"] for p in pairs_out)
    union_error = sum(1 for p in pairs_out if p["n_union_hpo"] != len(set(p["hpo_terms"])))
    degenerate_threshold_subsumption = 0.8  # frozen threshold: one member's HPO set is >=80% contained in the other's
    degenerate_threshold_min_hpo = 4  # frozen threshold: smaller member has <4 HPO terms
    degenerate_pairs = [
        p["pair_id"] for p in pairs_out
        if p["max_subsumption_fraction"] >= degenerate_threshold_subsumption or p["min_member_hpo_count"] < degenerate_threshold_min_hpo
    ]
    qc = {
        "passed": None,  # set below
        "n_singles": len(singles_out), "n_pairs": len(pairs_out),
        "n_sources_used_exactly_once": sum(1 for c in counts.values() if c == 1),
        "n_sources_used_zero_or_multiple_times": sum(1 for c in counts.values() if c != 1),
        "n_distinct_sources_in_pairs": len(counts),
        "perfect_matching_holds": len(counts) == 370 and all(c == 1 for c in counts.values()),
        "duplicate_pair_id_count": sum(1 for c in duplicate_pair_ids.values() if c > 1),
        "same_disease_pair_count": same_disease,
        "union_error_count": union_error,
        "tier_counts": dict(tier_counts),
        "tier_counts_match_quota": dict(tier_counts) == quotas,
        "degenerate_pair_count": len(degenerate_pairs),
        "degenerate_pair_ids": degenerate_pairs,
        "degenerate_thresholds": {"max_subsumption_fraction_gte": degenerate_threshold_subsumption, "min_member_hpo_count_lt": degenerate_threshold_min_hpo},
    }
    qc["passed"] = (
        qc["perfect_matching_holds"] and qc["duplicate_pair_id_count"] == 0
        and qc["same_disease_pair_count"] == 0 and qc["union_error_count"] == 0 and qc["tier_counts_match_quota"]
    )
    return qc


def main() -> None:
    global DUAL100, OUT
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--candidates-dir", default=str(DUAL100),
                        help="directory holding source_cases.csv and candidate_pairs.csv")
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args()
    DUAL100, OUT = Path(args.candidates_dir).resolve(), Path(args.out).resolve()
    if OUT == ROOT / "data" or (ROOT / "data") in OUT.parents:
        raise SystemExit("refusing to write under data/: the frozen release is never overwritten")

    frozen_outputs = [OUT / "source_cases.csv", OUT / "matched_pairs.csv", OUT / "frozen_singles.jsonl",
                       OUT / "frozen_pairs.jsonl", OUT / "manifest.json", OUT / "hashes.txt", OUT / "quality_control.json"]
    if not args.dry_run and any(path.exists() for path in frozen_outputs):
        present = next(path for path in frozen_outputs if path.exists())
        raise RuntimeError(f"Refusing to overwrite frozen cohort artifact: {present}")

    sources = load_sources()
    candidate_pairs = load_candidate_pairs()
    quotas, tier_pool_sizes = assign_quotas(candidate_pairs)

    selected, solver_meta = solve_matching(candidate_pairs, quotas, sources)
    singles_out, pairs_out = build_frozen_records(selected, sources, quotas)
    qc = run_qc(singles_out, pairs_out, quotas)

    if args.dry_run:
        print(json.dumps({"quotas": quotas, "tier_pool_sizes": tier_pool_sizes, "solver_meta": solver_meta, "qc": qc}, indent=2))
        return
    if not qc["passed"]:
        raise RuntimeError(f"QC failed, refusing to freeze: {json.dumps(qc, indent=2)}")

    OUT.mkdir(parents=True, exist_ok=True)
    write_csv(OUT / "source_cases.csv", [
        {"source_case_id": sid, **{k: v for k, v in row.items() if k != "source_case_id"}}
        for sid, row in sorted(sources.items())
    ])
    write_csv(OUT / "matched_pairs.csv", [
        {"pair_id": p["pair_id"], "tier": p["tier"], "pair_candidate_id": p["pair_candidate_id"],
         "source_case_a": p["source_case_a"], "source_case_b": p["source_case_b"],
         "n_union_hpo": p["n_union_hpo"], "patient_profile_similarity_resnik_sbma": p["patient_profile_similarity_resnik_sbma"],
         "patient_hpo_intersection_count": p["patient_hpo_intersection_count"],
         "min_member_hpo_count": p["min_member_hpo_count"],
         "max_subsumption_fraction": p["max_subsumption_fraction"]}
        for p in pairs_out
    ])
    for path, rows in ((OUT / "frozen_singles.jsonl", singles_out), (OUT / "frozen_pairs.jsonl", pairs_out)):
        with path.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, sort_keys=True) + "\n")

    means = {tier: statistics.mean(p["n_union_hpo"] for p in pairs_out if p["tier"] == tier) for tier in quotas}
    manifest = {
        "experiment": "rbl370_dual185",
        "frozen_utc": datetime.now(timezone.utc).isoformat(),
        "source": {
            "reused_from": "data/rarebench_lirical_dual100/{source_cases,candidate_pairs}.csv",
            "reused_sha256": {"source_cases.csv": sha256(DUAL100 / "source_cases.csv"), "candidate_pairs.csv": sha256(DUAL100 / "candidate_pairs.csv")},
            "note": "No new similarity computation. All 370 sources and all 67,692 cross-disease candidate pairs (with Resnik-SBMA scores and tier assignment) are read verbatim from the frozen dual100 cohort.",
        },
        "build_command": "python scripts/build_rbl370_dual185.py",
        "construction": {
            "method": "deterministic CP-SAT perfect matching (ortools)",
            "solver_meta": solver_meta,
            "tier_quotas": quotas, "tier_pool_sizes_at_source": tier_pool_sizes,
            "quota_assignment_rule": "61 assigned to the tier with the smallest raw candidate-pair pool; ties (expected, since tiers are exact terciles of one pool) broken by ascending tier-name string",
            "objective_stage1": "minimize spread (max-min) of per-tier mean union-HPO-count, quotas fixed so mean reduces to a linear function of the per-tier weighted sum",
            "objective_stage2": "fix stage-1 optimal spread; minimize sum of candidate-pair-ID numeric rank among selected pairs (deterministic tie-break)",
            "per_tier_mean_union_hpo_count": means,
            "outcome_data_used": False,
            "same_disease_pairs_allowed": False,
        },
        "mixed_cardinality_view": "data/rbl370_dual185/mixed_cardinality (built separately by scripts/build_rbl370_dual185_mixed.py)",
        "cross_version_bridge": "the frozen dual100 100-dual benchmark remains the sole v1<->v2 numeric anchor (plan section 4); dual185 introduces no retroactive changes to dual100.",
        "quality_control_summary": {k: qc[k] for k in ("perfect_matching_holds", "duplicate_pair_id_count", "same_disease_pair_count", "union_error_count", "tier_counts_match_quota", "degenerate_pair_count")},
        "outputs": {"source_cases": "source_cases.csv", "matched_pairs": "matched_pairs.csv", "singles": "frozen_singles.jsonl", "pairs": "frozen_pairs.jsonl", "quality_control": "quality_control.json"},
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (OUT / "quality_control.json").write_text(json.dumps(qc, indent=2) + "\n", encoding="utf-8")

    hash_paths = [OUT / "source_cases.csv", OUT / "matched_pairs.csv", OUT / "frozen_singles.jsonl", OUT / "frozen_pairs.jsonl", OUT / "manifest.json", OUT / "quality_control.json"]
    hashes = {p.name: sha256(p) for p in hash_paths}
    (OUT / "hashes.txt").write_text("".join(f"{digest}  {name}\n" for name, digest in hashes.items()), encoding="utf-8")

    print(json.dumps({"n_singles": len(singles_out), "n_pairs": len(pairs_out), "quotas": quotas,
                       "solver_meta": solver_meta, "qc": qc, "hashes": hashes}, indent=2))


if __name__ == "__main__":
    main()
