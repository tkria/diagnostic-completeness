#!/usr/bin/env python3
"""Assemble the public multilocus v2 dataset from verified extractions.

Pipeline
  1. load every data/public_multilocus_v2/extraction/*.json
  2. apply the inclusion contract deterministically, per patient
  3. map phenotype text to HPO conservatively (exact matches only)
  4. assign a phenotype-quality tier (A/B/C), never merging tiers
  5. deduplicate against the frozen all23 cohort and the independent
     Codex v2 cohort
  6. emit the release artifacts

Nothing here infers clinical content: a case that fails the contract is
written to excluded_cases.csv with its reason, never repaired.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from hpo_match_public_multilocus_v2 import load_hpo  # noqa: E402
from map_phenotypes_public_multilocus_v2 import map_text  # noqa: E402
from reuse_terms_public_multilocus_v2 import classify, restrictions, withhold  # noqa: E402

ROOT = pathlib.Path("data/public_multilocus_v2")
EXTRACT = ROOT / "extraction"
OUT = ROOT
HPO_OBO = pathlib.Path("data/raw/rescue/hp.obo")

# ---------------------------------------------------------------- contract --

# Wordings that mean a diagnosis is NOT established at the asserted-causal bar.
VUS_PATTERNS = [
    r"\bvus\b", r"uncertain significance", r"\bnot reported\b",
    r"\bpredicted\b", r"\bcandidate\b", r"in.?silico", r"\bnovel disease gene\b",
    r"not previously reported", r"\bcontroversial\b", r"\bmodifier\b",
    r"\bsusceptibility\b(?!.*expressed)", r"\bunclassified\b",
    r"\bnot explicitly", r"\bnot stated\b", r"\bno classification\b",
]
VUS_RE = re.compile("|".join(VUS_PATTERNS), re.I)

# Phrases that explicitly DENY a stated classification. Checked first, because
# "No ACMG class" contains the token ACMG and would otherwise be misread as
# evidence that a classification was given.
NO_CLASS_RE = re.compile(
    r"\bno\s+acmg\b|\bno\s+classification\b|\bnot\s+classified\b|"
    r"\bno\s+per-?variant\b|\bwithout\s+(an\s+)?acmg\b|"
    r"\bclassifications?\s+(are|is|were|was)\s+not\b|\bno\s+clinvar\b|"
    r"\bare\s+not\s+printed\b|\bnot\s+printed\b", re.I)

# Strongest bar: the source states a variant classification.
VARIANT_CLASSIFIED_RE = re.compile(
    r"\b(likely\s+)?pathogenic\b|\bpathogenetic\b|\bp/lp\b|"
    r"\bacmg\b|\bclass\s*[45]\b", re.I)
# Weaker but still explicit: the source asserts the condition as a diagnosis
# of this patient without printing a per-variant class.
DIAGNOSIS_ASSERTED_RE = re.compile(
    r"molecular(ly)?\s+(diagnos|confirmed)|\bmolecular diagnos|"
    r"\bdisease-causing\b|\bcausal\b|\bconfirmed by\b|"
    r"\bkaryotyp|\bmethylation\b|\bconfirmed\b|\bdual diagnos|\bdiagnosis of\b|"
    r"\bcaus(e|es|ing|ed|al|ative)\b|\bexplain(s|ed)?\b|\baccounts? for\b", re.I)

USABLE_VERDICTS = {"has_usable_patients"}


def dx_status(dx: dict) -> tuple[str, str]:
    """Grade how firmly one diagnosis is established by its source.

    Returns one of:
      established_variant_classified  - a pathogenicity class is stated
      established_diagnosis_asserted  - asserted as a diagnosis, no class printed
      established_with_caveat         - an uncertainty cue coexists with a
                                        pathogenic assertion (e.g. a VUS the
                                        authors upgraded after functional work)
      established_not_relevant        - established but not phenotype-relevant
      not_established                 - VUS / candidate / predicted only
    """
    txt = " ".join(str(dx.get(k, "")) for k in
                   ("pathogenicity_as_stated", "label_verbatim", "variant"))
    rel = str(dx.get("phenotype_relevant", "")).strip().lower()
    has_uncertainty = bool(VUS_RE.search(txt))
    denies_class = bool(NO_CLASS_RE.search(txt))
    has_class = bool(VARIANT_CLASSIFIED_RE.search(txt)) and not denies_class
    has_assertion = bool(DIAGNOSIS_ASSERTED_RE.search(txt))

    if has_uncertainty and not has_class:
        return "not_established", "pathogenicity wording indicates VUS/candidate/predicted only"
    if has_uncertainty and has_class:
        return ("established_with_caveat",
                "wording carries both an uncertainty cue and a pathogenic assertion")
    if rel.startswith("no"):
        return "established_not_relevant", "diagnosis not phenotype-relevant in this patient"
    if has_class:
        return "established_variant_classified", ""
    if has_assertion:
        return ("established_diagnosis_asserted",
                "asserted as a diagnosis; no per-variant pathogenicity class printed")
    return "not_established", "no explicit causal/pathogenic assertion recorded"


def load_verification() -> dict[tuple[str, str], list[str]]:
    p = ROOT / "verbatim_verification.csv"
    out: dict[tuple[str, str], list[str]] = {}
    if not p.exists():
        return out
    for r in csv.DictReader(p.open()):
        out.setdefault((r["pmcid"], r["patient"]), []).append(r["status"])
    return out


def load_all23() -> list[dict]:
    # This repository ships only the HPO profile and identifiers of each all23
    # case (data/reference/), which is all the deduplication needs.
    p = pathlib.Path("data/reference/all23_leakage_reference.jsonl")
    if not p.exists():
        return []
    return [json.loads(l) for l in p.open()]


def load_codex() -> list[dict]:
    # Only the (DOI, published patient ID) keys of the Codex-V2 cohort are shipped.
    p = pathlib.Path("data/reference/codex_v2_dedup_keys.jsonl")
    if not p.exists():
        return []
    return [json.loads(l) for l in p.open()]


ALL23_DOIS = {
    "10.21203/rs.3.rs-8320803/v1": "A_Zhao_2026",
    "10.1016/j.xhgg.2025.100430": "B_iHope_2025",
    "10.3390/genes13112023": "C_Spedicati_2022",
    "10.1038/ejhg.2016.146": "D_Trujillano_2017",
    "10.1186/s11689-019-9270-4": "E_Trinh_2019",
}


def norm_pid(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def case_id_for(pmcid: str, pid: str) -> str:
    """Stable, readable case id.

    Published patient labels range from 'Patient 3' to whole descriptive
    phrases, so the slug is truncated and disambiguated with a short digest
    of the full label to stay both readable and collision-free.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", (pid or "proband").lower()).strip("-")
    short = slug[:24].rstrip("-") or "proband"
    digest = hashlib.sha256((pid or "proband").encode()).hexdigest()[:6]
    return f"{pmcid}__{short}__{digest}"


# Deliberately specific. An earlier draft also matched the bare phrase
# "same variant", which fires on "homozygous for the same variant as his
# sister" - a statement about two relatives, not about one event causing two
# diseases - so only explicitly single-event phrasings are matched here.
SINGLE_EVENT_RE = re.compile(
    r"single upd event|one upd\b|uniparental (iso)?disomy|\bupd\(|\bupd\b|"
    r"isodisomy|imprinting (defect|disorder)|"
    r"single (de novo )?(structural variant|inversion|deletion|event|"
    r"genomic event|mutational event)|"
    r"one (large )?(de novo )?(inversion|deletion) (disrupt|span|involv|break)|"
    r"contiguous[- ]gene|"
    r"both diagnoses (arise|result|stem) from (a|one) single|"
    r"single (structural )?variant (caus|disrupt|explain)", re.I)


def mutational_origin(pat: dict, dxs: list[dict]) -> str:
    """Whether the diagnoses arise from independent loci or one genomic event.

    A dual diagnosis produced by a single event (a UPD that both imprints and
    homozygoses a recessive allele, or one structural variant disrupting two
    genes) is still two distinct disease entities and still a valid retrieval
    target, but it is not two independent mutational events and users may want
    to filter it, so it is labelled rather than silently mixed in.
    """
    blob = " ".join(str(x) for x in (pat.get("eligibility_concerns") or []))
    blob += " " + " ".join(str(d.get("variant", "")) + " " + str(d.get("zygosity_inheritance", ""))
                           for d in dxs)
    return "single_mutational_event" if SINGLE_EVENT_RE.search(blob) else "independent_loci"


def sha256(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def main() -> None:
    hpo = load_hpo()
    verif = load_verification()
    all23 = load_all23()
    codex = load_codex()
    codex_keys = {(c.get("source_doi", "").lower(),
                   norm_pid(c.get("source_patient_id_exactly_as_published", "")))
                  for c in codex}
    codex_dois = {c.get("source_doi", "").lower() for c in codex}

    included, excluded, mapping_rows, source_rows = [], [], [], []
    # MLB_CURATION_TIMESTAMP pins the timestamp so a regeneration can be
    # compared byte-for-byte with the frozen release.
    now = os.environ.get("MLB_CURATION_TIMESTAMP") or dt.datetime.now(dt.timezone.utc).isoformat()

    for fp in sorted(EXTRACT.glob("*.json")):
        if fp.name == "CASE_PROTOCOL.md":
            continue
        d = json.loads(fp.read_text())
        pmcid = d.get("pmcid") or fp.stem
        doi = (d.get("doi") or "").lower().strip()
        verdict = d.get("verdict", "")
        pats = d.get("patients") or []

        reuse_class, reuse_why = classify(d.get("license_as_stated"))
        source_rows.append({
            "pmcid": pmcid, "doi": doi, "title": d.get("title", ""),
            "license_as_stated": d.get("license_as_stated", ""),
            "reuse_class": reuse_class,
            "reuse_rationale": reuse_why,
            "license_restrictions": ";".join(restrictions(d.get("license_as_stated"))),
            "derived_hpo_redistributable": "yes",
            "source_prose_redistributable": (
                "yes" if reuse_class in ("OPEN_REDISTRIBUTABLE", "OPEN_WITH_RESTRICTIONS")
                else "no"),
            "verdict": verdict,
            "n_candidate_patients": len(pats),
            "in_all23": ALL23_DOIS.get(doi, ""),
            "in_codex_v2": "yes" if doi in codex_dois else "",
            "notes": (d.get("notes", "") or "")[:600],
        })

        for pat in pats:
            pid = pat.get("patient_id_as_published", "?")
            case_id = case_id_for(pmcid, pid)
            dxs = pat.get("diagnoses") or []
            reasons, caveats = [], list(pat.get("eligibility_concerns") or [])

            if verdict not in USABLE_VERDICTS:
                reasons.append(f"source_verdict={verdict}")

            statuses = [dx_status(dx) for dx in dxs]
            ESTABLISHED = ("established_variant_classified",
                           "established_diagnosis_asserted",
                           "established_with_caveat")
            established = [i for i, (s, _) in enumerate(statuses) if s in ESTABLISHED]
            n_classified = sum(1 for s, _ in statuses
                               if s == "established_variant_classified")
            for i, (s, why) in enumerate(statuses):
                if s == "not_established":
                    reasons.append(f"diagnosis {i+1} ({dxs[i].get('gene','?')}): {why}")
                elif s == "established_not_relevant":
                    caveats.append(f"diagnosis {i+1} ({dxs[i].get('gene','?')}): {why}")
                elif s in ("established_with_caveat", "established_diagnosis_asserted"):
                    caveats.append(f"diagnosis {i+1} ({dxs[i].get('gene','?')}): {why}")
            if len(established) < 2:
                reasons.append(f"fewer than two established diagnoses ({len(established)})")

            vst = verif.get((pmcid, pid), [])
            if any(s in ("FAIL", "NO_SOURCE", "UNPARSEABLE_JSON") for s in vst):
                reasons.append("phenotype text failed verbatim verification")
            table_derived = "PASS_TOKENS" in vst

            text = pat.get("phenotype_text_verbatim", "") or ""
            pos, neg, unm = map_text(text, hpo)
            explicit = pat.get("explicit_hpo_ids") or []
            if explicit:
                terms = hpo[0]
                pos_ids = {p["hpo_id"] for p in pos}
                for hid in explicit:
                    if hid in terms and hid not in pos_ids:
                        pos.append({"original_phrase": "(explicit HPO ID in source)",
                                    "clause": "(source-provided)", "hpo_id": hid,
                                    "hpo_name": terms[hid]["name"],
                                    "mapping_method": "source_explicit_hpo_id",
                                    "confidence": "HIGH", "ngram_tokens": 0})
            if not pos:
                reasons.append("no HPO term could be mapped conservatively")

            # tier
            if explicit:
                tier = "A"
            elif len(pos) >= 4 and sum(1 for p in pos if p["confidence"] in ("HIGH", "MEDIUM")) >= 3:
                tier = "B"
            else:
                tier = "C"

            # duplicate status
            dup = "independent"
            if doi in ALL23_DOIS:
                dup = f"source_overlaps_all23({ALL23_DOIS[doi]})"
                reasons.append("source already represented in the frozen all23 cohort")
            elif (doi, norm_pid(pid)) in codex_keys:
                dup = "same_patient_also_in_codex_v2"
            elif doi in codex_dois:
                dup = "same_source_also_in_codex_v2"

            rec = {
                "case_id": case_id,
                "source_pmcid": pmcid,
                "source_doi": d.get("doi", ""),
                "source_title": d.get("title", ""),
                "source_license_as_stated": d.get("license_as_stated", ""),
                "source_patient_id_exactly_as_published": pid,
                "source_location": pat.get("location", ""),
                "n_diagnoses": len(dxs),
                "n_established_diagnoses": len(established),
                "n_diagnoses_with_stated_variant_class": n_classified,
                "diagnosis_assertion_grades": [st for st, _ in statuses],
                "diagnoses": dxs,
                "source_reuse_class": reuse_class,
                "mutational_origin": mutational_origin(pat, dxs),
                "original_phenotype_text": (
                    text if reuse_class in ("OPEN_REDISTRIBUTABLE", "OPEN_WITH_RESTRICTIONS")
                    else withhold(text)),
                "original_phenotype_text_locations": pat.get("phenotype_text_locations", []),
                "phenotype_text_is_table_derived_reconstruction": table_derived,
                "positive_hpo_terms": [{"id": p["hpo_id"], "name": p["hpo_name"],
                                        "confidence": p["confidence"]} for p in pos],
                "n_positive_hpo": len(pos),
                "negated_hpo_terms": [{"id": n_["hpo_id"], "name": n_["hpo_name"]} for n_ in neg],
                "explicit_hpo_ids_in_source": explicit,
                "phenotype_quality_tier": tier,
                "phenotype_source_type": "SOURCE_HPO" if explicit else "MAPPED_FREE_TEXT",
                "duplicate_status": dup,
                "eligibility_caveats": caveats,
                "curation_timestamp_utc": now,
            }

            for p in pos + neg + unm:
                mapping_rows.append({
                    "case_id": case_id, "source_pmcid": pmcid,
                    "patient_id": pid,
                    "original_phrase": p.get("original_phrase", ""),
                    "source_clause": (p.get("clause", "") or "")[:300],
                    "hpo_id": p.get("hpo_id") or "",
                    "hpo_name": p.get("hpo_name") or "",
                    "mapping_method": p.get("mapping_method", ""),
                    "confidence": p.get("confidence", ""),
                    "status": ("positive" if p in pos else
                               "negated" if p in neg else "unmapped_or_excluded"),
                    "excluded_reason": p.get("excluded_reason", ""),
                    "manually_reviewed": "false",
                })

            if reasons:
                excluded.append({
                    "case_id": case_id, "source_pmcid": pmcid, "source_doi": d.get("doi", ""),
                    "patient_id": pid, "n_diagnoses": len(dxs),
                    "exclusion_reasons": " | ".join(reasons),
                    "caveats": " | ".join(caveats),
                })
            else:
                included.append(rec)

    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "included_cases.jsonl").open("w") as f:
        for r in sorted(included, key=lambda x: x["case_id"]):
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with (OUT / "excluded_cases.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["case_id", "source_pmcid", "source_doi",
                                          "patient_id", "n_diagnoses",
                                          "exclusion_reasons", "caveats"])
        w.writeheader(); w.writerows(sorted(excluded, key=lambda x: x["case_id"]))
    with (OUT / "phenotype_mapping.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["case_id", "source_pmcid", "patient_id",
                                          "original_phrase", "source_clause", "hpo_id",
                                          "hpo_name", "mapping_method", "confidence",
                                          "status", "excluded_reason", "manually_reviewed"])
        w.writeheader(); w.writerows(mapping_rows)
    with (OUT / "source_provenance.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["pmcid", "doi", "title", "license_as_stated",
                                          "reuse_class", "reuse_rationale",
                                          "license_restrictions",
                                          "derived_hpo_redistributable",
                                          "source_prose_redistributable",
                                          "verdict", "n_candidate_patients", "in_all23",
                                          "in_codex_v2", "notes"])
        w.writeheader(); w.writerows(sorted(source_rows, key=lambda x: x["pmcid"]))

    n2 = sum(1 for r in included if r["n_established_diagnoses"] == 2)
    n3 = sum(1 for r in included if r["n_established_diagnoses"] >= 3)
    tiers = {t: sum(1 for r in included if r["phenotype_quality_tier"] == t)
             for t in "ABC"}
    qc = {
        "generated_utc": now,
        "hpo_release": "hp/releases/2026-06-23 (data/raw/rescue/hp.obo)",
        "hpo_obo_sha256": sha256(HPO_OBO) if HPO_OBO.exists() else "",
        "sources_with_extraction_records": len(source_rows),
        "candidate_patients": len(included) + len(excluded),
        "included_patients": len(included),
        "excluded_patients": len(excluded),
        "exactly_two_diagnoses": n2,
        "three_or_more_diagnoses": n3,
        "tier_counts": tiers,
        "phenotype_source_type_counts": {
            "SOURCE_HPO": sum(1 for r in included if r["phenotype_source_type"] == "SOURCE_HPO"),
            "MAPPED_FREE_TEXT": sum(1 for r in included if r["phenotype_source_type"] == "MAPPED_FREE_TEXT"),
        },
        "cases_where_all_diagnoses_have_a_stated_variant_class": sum(
            1 for r in included
            if r["n_diagnoses_with_stated_variant_class"] >= r["n_established_diagnoses"]),
        "mutational_origin_counts": {
            k: sum(1 for r in included if r["mutational_origin"] == k)
            for k in sorted({r["mutational_origin"] for r in included})},
        "reuse_class_counts": {
            k: sum(1 for r in included if r["source_reuse_class"] == k)
            for k in sorted({r["source_reuse_class"] for r in included})},
        "cases_with_prose_withheld": sum(
            1 for r in included if r["source_reuse_class"] == "DERIVED_ONLY"),
        "table_derived_phenotype_cases": sum(
            1 for r in included if r["phenotype_text_is_table_derived_reconstruction"]),
        "duplicate_status_counts": {
            k: sum(1 for r in included if r["duplicate_status"] == k)
            for k in sorted({r["duplicate_status"] for r in included})},
        "hpo_terms_per_case": {
            "min": min((r["n_positive_hpo"] for r in included), default=0),
            "median": (sorted(r["n_positive_hpo"] for r in included)[len(included)//2]
                       if included else 0),
            "max": max((r["n_positive_hpo"] for r in included), default=0),
        },
        "mapping_rows": len(mapping_rows),
        "positive_mapping_confidence_counts": {
            c: sum(1 for m in mapping_rows if m["status"] == "positive" and m["confidence"] == c)
            for c in ("HIGH", "MEDIUM", "LOW")},
        "all23_frozen_cases": len(all23),
        "codex_v2_cases": len(codex),
    }
    (OUT / "quality_control.json").write_text(json.dumps(qc, indent=1, sort_keys=True))

    print(json.dumps(qc, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
