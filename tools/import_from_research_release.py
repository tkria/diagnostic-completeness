#!/usr/bin/env python3
"""Populate data/ from the private research release, with publisher prose removed.

This is the one-off, re-runnable step that produced this repository's frozen
data.  It is kept so the derivation of every released file stays auditable:
nothing in data/ was edited by hand.

Two inputs, both local and private:

    --release   the research release candidate (tag research-release-v1.0.0-rc2):
                frozen cohorts, source-validation outputs, all23 and Codex-V2
                reference cohorts
    --corpus    the research repository's data/public_multilocus_v2 working
                directory: all 87 extraction records (the release ships 78) and
                the retrieved full texts and supplements the pointer encoding
                is computed against.  Never copied.

What is removed, and how it comes back:

    extraction/*.json  phenotype_text_verbatim -> pointer encoding
                       (scripts/prose_locator.py); restored exactly by
                       scripts/rehydrate_prose.py from the fetched sources
    included_cases.jsonl  original_phenotype_text -> withheld record
    phenotype_mapping.csv original_phrase, source_clause      -> "sha256:<hex>"
    verbatim_verification.csv fragment_preview                -> "sha256:<hex>"
    hpo_validation.tsv source_phrase                          -> "sha256:<hex>"
    manual_review_queue.tsv source_evidence                   -> "sha256:<hex>"
    tables_txt/        not copied (regenerated from the full text)

Each "sha256:" marker is the hash of the exact original string, so the
regenerated value can be checked against it.  prose_strip_manifest.json
records the sha256 of every rewritten file before and after.

Short attributed quotations inside curated diagnosis fields
(pathogenicity_as_stated, label_verbatim, variant) and curator notes are kept;
see THIRD_PARTY_NOTICES.md.

Usage::

    python3 tools/import_from_research_release.py --release ../private_release \
        --corpus ../research_repo/data/public_multilocus_v2
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
from prose_locator import load_parts, encode  # noqa: E402
from reuse_terms_public_multilocus_v2 import withhold  # noqa: E402

DATA = REPO / "data"

SYNTHETIC_FILES = {
    "rarebench_lirical_dual100": ["source_cases.csv", "candidate_pairs.csv"],
    "rbl370_dual185": ["source_cases.csv", "matched_pairs.csv", "frozen_singles.jsonl", "frozen_pairs.jsonl",
                       "quality_control.json", "manifest.json", "hashes.txt",
                       "mixed_cardinality/cases_public.jsonl", "mixed_cardinality/truth_private.jsonl",
                       "mixed_cardinality/manifest.json", "mixed_cardinality/hashes.txt"],
}
NATURAL_EVAL_FILES = [
    "README.md", "cohort_primary81.jsonl", "cohort_selection.json", "cohort_strict46.jsonl",
    "frozen_primary81.jsonl", "frozen_strict46.jsonl", "hashes.txt", "inclusion_audit.csv",
    "inference_input/frozen_pairs.jsonl", "inference_input/manifest.json", "leakage_audit.json",
    "primary81_manifest.csv", "provenance.json", "strict46_manifest.csv",
    "truth_normalization_natural81.csv", "truth_normalization_natural81.freeze.json",
    "truth_normalization_residuals.csv",
]
V2_COPIED = ["candidate_sources.csv", "excluded_cases.csv", "fetch_log.csv", "quality_control.json",
             "screening_triage.csv", "search_hits.csv", "source_provenance.csv"]


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def marker(value: str) -> str:
    return f"sha256:{sha256_bytes(value.encode('utf-8'))}" if value else ""


def copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)


def rewrite_delimited(src: Path, dest: Path, fields: tuple[str, ...], delimiter: str) -> None:
    """Replace the named columns with sha256 markers, preserving everything
    else, including column order and line terminators."""
    raw = src.read_text(encoding="utf-8")
    reader = csv.DictReader(io.StringIO(raw, newline=""), delimiter=delimiter)
    rows = list(reader)
    terminator = "\r\n" if "\r\n" in raw.split("\n", 1)[0] + "\n" else "\n"
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=reader.fieldnames, delimiter=delimiter, lineterminator=terminator)
    writer.writeheader()
    for row in rows:
        writer.writerow({key: marker(value) if key in fields else value for key, value in row.items()})
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(out.getvalue(), encoding="utf-8")


JSON_FORMATS = [{"indent": indent, "ensure_ascii": ascii_, "trailing_newline": newline}
                for indent in (2, 1) for ascii_ in (False, True) for newline in (True, False)]


def json_format(raw: str) -> dict | None:
    """How a record was serialized, so a restored record can be written back
    byte-identically; None for the few records edited by hand, which are
    checked by canonical-JSON hash only."""
    record = json.loads(raw)
    for fmt in JSON_FORMATS:
        text = json.dumps(record, indent=fmt["indent"], ensure_ascii=fmt["ensure_ascii"])
        if text + ("\n" if fmt["trailing_newline"] else "") == raw:
            return fmt
    return None


def canonical_sha256(raw: str) -> str:
    return sha256_bytes(json.dumps(json.loads(raw), sort_keys=True, ensure_ascii=False).encode("utf-8"))


def strip_extraction(src: Path, dest: Path, corpus: Path) -> dict:
    record = json.loads(src.read_text(encoding="utf-8"))
    pmcid = record.get("pmcid") or src.stem
    parts = load_parts(pmcid, corpus)
    stats = {"patients": 0, "literal_words": 0, "words": 0}
    for patient in record.get("patients") or []:
        text = patient.get("phenotype_text_verbatim") or ""
        encoding = encode(text, parts)
        patient["phenotype_text_verbatim"] = None
        patient["phenotype_text_encoding"] = encoding
        stats["patients"] += 1
        stats["words"] += encoding["n_words"]
        stats["literal_words"] += encoding["n_literal_words"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(record, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return stats


def strip_included(src: Path, dest: Path) -> None:
    lines = []
    for line in src.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        text = row["original_phenotype_text"]
        if isinstance(text, str):
            withheld = withhold(text)
            withheld["reason"] = ("publisher prose is not redistributed; restore it locally with "
                                  "scripts/rehydrate_prose.py")
            row["original_phenotype_text"] = withheld
        lines.append(json.dumps(row, ensure_ascii=False))
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")


def git_head(path: Path) -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, capture_output=True,
                              text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--release", required=True, type=Path)
    parser.add_argument("--corpus", required=True, type=Path)
    args = parser.parse_args()
    release, corpus = args.release.resolve(), args.corpus.resolve()
    manifest: dict = {"source_release_commit": git_head(release), "files": {}}

    def record(name: str, before: Path, after: Path) -> None:
        manifest["files"][name] = {"sha256_before": sha256_bytes(before.read_bytes()),
                                   "sha256_after": sha256_bytes(after.read_bytes())}

    # Synthetic cohort: copied unchanged.
    for directory, names in SYNTHETIC_FILES.items():
        for name in names:
            copy(release / "data" / directory / name, DATA / directory / name)
    dual100 = DATA / "rarebench_lirical_dual100"
    (dual100 / "hashes.txt").write_text("".join(
        f"{sha256_bytes((dual100 / name).read_bytes())}  {name}\n"
        for name in SYNTHETIC_FILES["rarebench_lirical_dual100"]), encoding="utf-8")

    # Natural evaluation cohort: copied unchanged (no phenotype prose in it).
    for name in NATURAL_EVAL_FILES:
        copy(release / "data" / "public_multilocus_natural_eval_v1" / name,
             DATA / "public_multilocus_natural_eval_v1" / name)

    # Released literature cohort: prose removed.
    v2_src, v2 = release / "data" / "public_multilocus_v2", DATA / "public_multilocus_v2"
    for name in V2_COPIED:
        copy(v2_src / name, v2 / name)
    copy(corpus / "extraction" / "CASE_PROTOCOL.md", v2 / "extraction" / "CASE_PROTOCOL.md")
    strip_included(v2_src / "included_cases.jsonl", v2 / "included_cases.jsonl")
    record("public_multilocus_v2/included_cases.jsonl", v2_src / "included_cases.jsonl", v2 / "included_cases.jsonl")
    rewrite_delimited(v2_src / "phenotype_mapping.csv", v2 / "phenotype_mapping.csv",
                      ("original_phrase", "source_clause"), ",")
    record("public_multilocus_v2/phenotype_mapping.csv", v2_src / "phenotype_mapping.csv", v2 / "phenotype_mapping.csv")
    rewrite_delimited(v2_src / "verbatim_verification.csv", v2 / "verbatim_verification.csv",
                      ("fragment_preview",), ",")
    record("public_multilocus_v2/verbatim_verification.csv", v2_src / "verbatim_verification.csv",
           v2 / "verbatim_verification.csv")
    totals = {"records": 0, "patients": 0, "words": 0, "literal_words": 0}
    for src in sorted((corpus / "extraction").glob("PMC*.json")):
        released = v2_src / "extraction" / src.name
        if released.exists() and released.read_bytes() != src.read_bytes():
            raise SystemExit(f"{src.name}: corpus and release extraction records differ")
        dest = v2 / "extraction" / src.name
        stats = strip_extraction(src, dest, corpus)
        record(f"public_multilocus_v2/extraction/{src.name}", src, dest)
        entry = manifest["files"][f"public_multilocus_v2/extraction/{src.name}"]
        entry["json_format_before"] = json_format(src.read_text(encoding="utf-8"))
        entry["canonical_json_sha256_before"] = canonical_sha256(src.read_text(encoding="utf-8"))
        totals["records"] += 1
        for key in ("patients", "words", "literal_words"):
            totals[key] += stats[key]
    manifest["extraction_encoding_totals"] = totals

    # Source-fidelity validation and its post-hoc subsets.
    validation_src = release / "reports" / "natural_source_validation"
    validation = DATA / "natural_source_validation"
    copy(validation_src / "case_validation.tsv", validation / "case_validation.tsv")
    copy(validation_src / "summary.md", validation / "summary.md")
    rewrite_delimited(validation_src / "hpo_validation.tsv", validation / "hpo_validation.tsv",
                      ("source_phrase",), "\t")
    record("natural_source_validation/hpo_validation.tsv", validation_src / "hpo_validation.tsv",
           validation / "hpo_validation.tsv")
    rewrite_delimited(validation_src / "manual_review_queue.tsv", validation / "manual_review_queue.tsv",
                      ("source_evidence",), "\t")
    record("natural_source_validation/manual_review_queue.tsv", validation_src / "manual_review_queue.tsv",
           validation / "manual_review_queue.tsv")
    copy(release / "results" / "natural_source_fidelity_sensitivity_v1" / "subset_membership.tsv",
         validation / "subset_membership.tsv")

    # Minimal references to the two cohorts the curation deduplicates against.
    reference = DATA / "reference"
    reference.mkdir(parents=True, exist_ok=True)
    all23 = [json.loads(line) for line in
             (release / "data" / "public_multidiagnosis_all23_eval" / "frozen_pairs.jsonl").read_text().splitlines()
             if line.strip()]
    (reference / "all23_leakage_reference.jsonl").write_text("".join(
        json.dumps({"pair_id": row["pair_id"], "source_id": row["source_id"], "hpo_terms": row["hpo_terms"]},
                   sort_keys=True) + "\n" for row in all23), encoding="utf-8")
    codex = [json.loads(line) for line in
             (release / "data" / "public_multilocus_v2_codex" / "included_cases.jsonl").read_text().splitlines()
             if line.strip()]
    (reference / "codex_v2_dedup_keys.jsonl").write_text("".join(
        json.dumps({"source_doi": row.get("source_doi", ""),
                    "source_patient_id_exactly_as_published": row.get("source_patient_id_exactly_as_published", "")},
                   ensure_ascii=False, sort_keys=True) + "\n" for row in codex), encoding="utf-8")

    # The 87 sources taken to extraction.  Choosing them from the 636 search
    # hits was a manual/agent screening step with no script; this records its
    # outcome as data.
    import importlib.util
    spec = importlib.util.spec_from_file_location("fetch", REPO / "scripts" / "fetch_public_multilocus_v2.py")
    fetch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fetch)
    pursued = {pmcid: (label, role) for pmcid, label, role in fetch.PURSUE}
    candidates = {row["pmcid"]: row for row in csv.DictReader((v2 / "candidate_sources.csv").open(encoding="utf-8"))
                  if row["pmcid"]}
    with (v2 / "source_selection.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["pmcid", "label", "role", "in_fetch_list", "triage_bucket",
                                                    "selection", "extraction_verdict"])
        writer.writeheader()
        for path in sorted((v2 / "extraction").glob("PMC*.json")):
            pmcid = path.stem
            label, role = pursued.get(pmcid, ("", ""))
            bucket = candidates.get(pmcid, {}).get("triage_bucket", "")
            writer.writerow({
                "pmcid": pmcid, "label": label, "role": role, "in_fetch_list": "yes" if pmcid in pursued else "no",
                "triage_bucket": bucket,
                "selection": ("added_outside_europepmc_hit_list" if bucket == "added_outside_europepmc_hit_list"
                              else "manual_or_agent_screen_of_search_hits"),
                "extraction_verdict": json.loads(path.read_text(encoding="utf-8")).get("verdict", ""),
            })

    # What the anti-fabrication gate read, so a regenerated corpus can be checked
    # file by file.  Hashes only; the files themselves are publisher material.
    layout = {
        "tables_txt_pmcids": sorted(path.name.split("_")[0] for path in (corpus / "tables_txt").glob("*_tables.txt")),
        "sha256": {
            str(path.relative_to(corpus)): sha256_bytes(path.read_bytes())
            for folder in ("fulltext", "supplements", "tables_txt")
            for path in sorted((corpus / folder).glob("*")) if path.is_file()
        },
    }
    (v2 / "corpus_layout.json").write_text(json.dumps(layout, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    (v2 / "prose_strip_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                                                  encoding="utf-8")
    # One checksum list over everything released, written last.
    released = sorted(path for path in DATA.rglob("*")
                      if path.is_file() and path.name != "SHA256SUMS" and not path.name.startswith("."))
    (DATA / "SHA256SUMS").write_text("".join(
        f"{sha256_bytes(path.read_bytes())}  {path.relative_to(DATA).as_posix()}\n" for path in released),
        encoding="utf-8")
    print(json.dumps({"files_rewritten": len(manifest["files"]), "files_released": len(released), **totals},
                     indent=2))


if __name__ == "__main__":
    main()
