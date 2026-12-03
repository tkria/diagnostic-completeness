#!/usr/bin/env python3
"""Freeze the model-blind mixed-cardinality view of rbl370_dual185 (555
cases: 370 singles + 185 duals). Same contract as
scripts/build_rarebench_lirical_dual100_mixed.py: public records carry only
case_id + hpo_terms; cardinality and diagnosis sets live in a separate
private truth file; direct-cardinality scoring never reinterprets a Top-5
differential as a cardinality prediction.
"""
from __future__ import annotations

import hashlib
import json
import random
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "rbl370_dual185"
OUT = DATA / "mixed_cardinality"
SEED = 20260905


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")


def main() -> None:
    import argparse

    global DATA, OUT
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(DATA), help="directory holding the frozen dual185 files")
    parser.add_argument("--out", default=None, help="default: <data-dir>/mixed_cardinality")
    args = parser.parse_args()
    DATA = Path(args.data_dir).resolve()
    OUT = Path(args.out).resolve() if args.out else DATA / "mixed_cardinality"
    public_path, truth_path = OUT / "cases_public.jsonl", OUT / "truth_private.jsonl"
    if public_path.exists() or truth_path.exists():
        raise RuntimeError("Refusing to overwrite frozen mixed_cardinality artifact")

    singles, duals = load_jsonl(DATA / "frozen_singles.jsonl"), load_jsonl(DATA / "frozen_pairs.jsonl")
    public, truth = [], []
    for row in singles:
        case_id = "MIX_" + row["case_id"]
        public.append({"case_id": case_id, "hpo_terms": row["hpo_terms"]})
        truth.append({"case_id": case_id, "cardinality": 1, "diagnosis_set": [row["truth"][0]["disease_id"]],
                      "source_case_ids": [row["source_case_id"]]})
    for row in duals:
        case_id = "MIX_" + row["pair_id"]
        public.append({"case_id": case_id, "hpo_terms": row["hpo_terms"]})
        truth.append({"case_id": case_id, "cardinality": 2,
                      "diagnosis_set": sorted(item["disease_id"] for item in row["truth"]),
                      "source_case_ids": [row["source_case_a"], row["source_case_b"]], "tier": row["tier"]})

    rng = random.Random(SEED)
    order = list(range(len(public)))
    rng.shuffle(order)
    public, truth = [public[i] for i in order], [truth[i] for i in order]

    if len(public) != 555 or len(truth) != 555:
        raise RuntimeError(f"Expected 555 cases (370 singles + 185 duals), got {len(public)}")
    case_ids_public = {row["case_id"] for row in public}
    case_ids_truth = {row["case_id"] for row in truth}
    if case_ids_public != case_ids_truth or len(case_ids_public) != 555:
        raise RuntimeError("Public/truth case_id sets mismatch or contain duplicates")

    OUT.mkdir(parents=True)
    write_jsonl(public_path, public)
    write_jsonl(truth_path, truth)
    manifest = {
        "experiment": "rbl370_dual185_mixed_cardinality", "frozen_utc": datetime.now(timezone.utc).isoformat(),
        "seed": SEED, "cases": len(public), "single_cases": len(singles), "dual_cases": len(duals),
        "public_representation": "case_id plus HPO terms only; no cardinality, disease IDs, source IDs, tier, or split label",
        "truth_representation": "separate private truth with cardinality and diagnosis_set",
        "evaluation_contract": "explicit cardinality and diagnosis_set are required; ranked Top-5 outputs must not be reinterpreted as cardinality predictions",
        "harness_guarantee": "case IDs (MIX_RareBench-LIRICAL-*, MIX_RBL185_*) are never included in any prompt sent to any model -- only case_id + hpo_terms reach the harness internally, and only hpo_terms/derived phenotype labels reach the model",
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    hashes = {path.name: sha256(path) for path in (public_path, truth_path, OUT / "manifest.json")}
    (OUT / "hashes.txt").write_text("".join(f"{value}  {name}\n" for name, value in hashes.items()), encoding="utf-8")
    print(json.dumps({"public": str(public_path), "truth": str(truth_path),
                       "cases": len(public), "hashes": hashes}, indent=2))


if __name__ == "__main__":
    main()
