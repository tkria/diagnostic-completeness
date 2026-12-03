#!/usr/bin/env python3
"""Build the independent natural-cohort source-fidelity validation tables.

This deliberately does not alter the benchmark.  It joins the frozen cohort to
the upstream curation by canonical/upstream IDs, never by row position, and
records only source-fidelity findings.  The small override dictionaries below
are the result of case-level review of the cited article text and supplements.
"""

from __future__ import annotations

import csv
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path


# MLB_ROOT points the script at a working copy (make regenerate); default is this repository.
ROOT = Path(os.environ.get("MLB_ROOT") or Path(__file__).resolve().parents[1])
# Outputs normally land in the repository.  The verification gate
# (`scripts/verify_source_fidelity.py`) redirects them to a scratch tree so it
# can regenerate the artifacts and byte-compare without touching the release.
# Inputs are always read from the repository.
OUT_ROOT = Path(os.environ.get("NATURAL_SOURCE_FIDELITY_OUT_ROOT", ROOT))
DATA = ROOT / "data/public_multilocus_natural_eval_v1"
UPSTREAM = ROOT / "data/public_multilocus_v2"
OUT = OUT_ROOT / "reports/natural_source_validation"

CASE_FIELDS = [
    "canonical_case_id", "source_id", "publication_patient_id",
    "patient_identity_status", "diagnosis_1", "diagnosis_1_gene",
    "diagnosis_1_status", "diagnosis_1_source_location", "diagnosis_2",
    "diagnosis_2_gene", "diagnosis_2_status", "diagnosis_2_source_location",
    "diagnosis_3", "diagnosis_3_gene", "diagnosis_3_status",
    "diagnosis_3_source_location", "multilocus_status",
    "multilocus_source_location", "n_hpo", "n_hpo_confirmed",
    "n_hpo_ambiguous", "n_hpo_unsupported", "negation_conflict",
    "patient_misattribution_risk", "leakage_status", "overall_status",
    "requires_clinician_review", "review_reason",
]

HPO_FIELDS = [
    "canonical_case_id", "hpo_id", "hpo_label", "source_phrase",
    "source_location", "mapping_status", "notes",
]

QUEUE_FIELDS = [
    "canonical_case_id", "issue_type", "benchmark_value", "source_evidence",
    "source_location", "reason_for_ambiguity",
    "recommended_question_for_human_reviewer",
]


# The publication explicitly negates these benchmark-positive terms.
NEGATION_CONFLICTS = {
    ("NAT81_002", "HP:0012115"): (
        "Serology testing for HIV, syphilis, hepatitis B/C, tuberculosis, and JC virus was negative.",
        "Results section 2, laboratory exclusions",
    ),
    ("NAT81_028", "HP:0002570"): (
        "The mother reported chronic diarrhea ... without mucus, blood, or steatorrhea.",
        "Case Description, gastrointestinal history",
    ),
    ("NAT81_031", "HP:0012115"): (
        "No history of syphilis, hepatitis, trauma, drug, or food allergies was documented.",
        "Case presentation, medical history",
    ),
    ("NAT81_045", "HP:0000135"): (
        "No other systemic features of BBS, including hypogonadism and renal abnormalities, were observed.",
        "Case presentation, systemic examination",
    ),
    ("NAT81_058", "HP:0001004"): (
        "Neck webbing, cubitus valgus, and lymphedema were not present.",
        "Patient 3 case description",
    ),
    ("NAT81_066", "HP:0002376"): (
        "There is no history of developmental regression or progressive loss of motor skills.",
        "Clinical Report, neurologic/developmental history",
    ),
    ("NAT81_071", "HP:0001363"): (
        "Concern for craniosynostosis ... was not substantiated as the sagittal, lambdoid, and coronal sutures were patent.",
        "Clinical Presentation and Family History, skull imaging",
    ),
}

# These terms came from a sentence explicitly describing patient 13, not the
# benchmark's patient 14.  Patient 14's row does not report either feature.
MISATTRIBUTED_HPO = {
    ("NAT81_026", "HP:0001250"): (
        "patient 13 with two additional variants in the CACNA1B gene responsible for an NDD with seizures...",
        "Discussion, albinism paragraph; compare Table 3 row 14",
    ),
    ("NAT81_026", "HP:0002487"): (
        "patient 13 with two additional variants in the CACNA1B gene responsible for ... nonepileptic hyperkinetic movements",
        "Discussion, albinism paragraph; compare Table 3 row 14",
    ),
}

# A source-specific correction to the evidence pointer only.  The benchmark is
# untouched: patient 14 is explicitly reported with albinism, although the
# original mapper selected a sentence about patients 11 and 12.
SOURCE_EVIDENCE_CORRECTIONS = {
    ("NAT81_026", "HP:0001022"): (
        "patients 13 and 14 presented with albinism and NDD",
        "Discussion, albinism paragraph; Table 3 row 14",
        "The original mapping clause named patients 11 and 12; an independent patient-14-specific source phrase confirms this term.",
    ),
}

# These mappings require interpretation because the HPO concept is materially
# broader/narrower than the printed phrase, or because the printed assertion is
# explicitly tentative.  Pure lexical inflections and accepted exact synonyms
# are not escalated.
AMBIGUOUS_HPO = {
    ("NAT81_002", "HP:0003774"): "'chronic renal failure' does not itself state stage 5 severity",
    ("NAT81_002", "HP:0000113"): "polycystic kidney disease was mapped to the narrower/different concept polycystic kidney dysplasia",
    ("NAT81_013", "HP:0004324"): "weight gain is a longitudinal change, not necessarily increased current body weight",
    ("NAT81_015", "HP:0009830"): "the source says only 'neuropathy'; peripheral localization requires interpretation",
    ("NAT81_018", "HP:0000618"): "legal blindness is not necessarily complete blindness",
    ("NAT81_019", "HP:0000331"): "'small chin' does not unambiguously specify a short chin",
    ("NAT81_050", "HP:0001626"): "evaluation for cardiovascular disease does not by itself assert this broad abnormality",
    ("NAT81_055", "HP:0003196"): "'small nose' does not unambiguously specify a short nose",
    ("NAT81_067", "HP:0000479"): "'retinal disease' is broader than abnormal retinal morphology",
    ("NAT81_068", "HP:0000729"): "the source says autism spectrum disorder was suspected, not established",
    ("NAT81_071", "HP:0001508"): "poor weight gain is suggestive of, but not identical to, failure to thrive",
    ("NAT81_073", "HP:0001263"): "cognitive delay does not by itself establish global developmental delay",
    ("NAT81_078", "HP:0000414"): "bulbous nasal tip is narrower than bulbous nose",
    ("NAT81_078", "HP:0004279"): "short hands do not specifically establish short palms",
    ("NAT81_078", "HP:0031473"): "fits of rage do not unambiguously establish the broader HPO concept Anger",
}

# Source wording is internally inconsistent in these diagnosis records.  The
# task forbids resolving that inconsistency by independent pathogenicity review.
AMBIGUOUS_DIAGNOSES = {
    ("NAT81_035", 1): (
        "Main text calls the WNT10A finding pathogenic, while Supplementary Table 8 classifies it VUS (Sherloc 1.5P) and says no molecular diagnosis in the EMR.",
        "Results 'Patients with multiple findings'; Supplementary Table 8 rows 99-101",
    ),
    ("NAT81_055", 2): (
        "The article calls maternal chromosome 20 UPD a dual diagnosis but states that the clinical report labeled it uncertain and recommended independent confirmation; no confirmation is reported.",
        "Results 3.3; Key Clinical Message",
    ),
}


# HPO labels that disclose an exact or near-exact benchmark diagnostic label.
# Generic symptoms such as seizure, ataxia, and cataract are not called leakage.
LEAKAGE = {
    "NAT81_008": ("LEAKAGE", "HP:0003150 Glutaric aciduria closely names benchmark truth glutaric aciduria III"),
    "NAT81_026": ("LEAKAGE", "HP:0001022 Albinism discloses the benchmark's albinism diagnosis class"),
    "NAT81_032": ("LEAKAGE", "HP:0100528 Pleuropulmonary blastoma exactly names a benchmark truth"),
    "NAT81_045": ("LEAKAGE", "HP:0100259 Postaxial polydactyly closely names the isolated postaxial-polydactyly truth"),
    "NAT81_051": ("LEAKAGE", "HP:0008677 Congenital nephrotic syndrome and HP:0000501 Glaucoma name benchmark diagnoses"),
    "NAT81_054": ("LEAKAGE", "HP:0011900 Hypofibrinogenemia and HP:0002120 cortical atrophy closely name both benchmark diagnoses"),
    "NAT81_071": ("LEAKAGE", "HP:0002415 Leukodystrophy discloses the benchmark diagnosis class"),
    "NAT81_072": ("LEAKAGE", "HP:0008341 Distal renal tubular acidosis names a benchmark diagnosis"),
    "NAT81_073": ("LEAKAGE", "HP:0200134 Epileptic encephalopathy closely names a benchmark diagnosis"),
    "NAT81_077": ("LEAKAGE", "HP:0002047 Malignant hyperthermia names a benchmark diagnosis"),
    "NAT81_079": ("LEAKAGE", "HP:0001258 Spastic paraplegia discloses the benchmark diagnosis class"),
    "NAT81_080": ("LEAKAGE", "HP:0011451 Primary microcephaly closely names a benchmark diagnosis"),
    "NAT81_081": ("LEAKAGE", "HP:0003560 Muscular dystrophy discloses the benchmark diagnosis class"),
    "NAT81_012": ("POSSIBLE_LEAKAGE", "HP:0000518 Cataract is also the core label of the GJA8-related cataract truth"),
    "NAT81_038": ("POSSIBLE_LEAKAGE", "cataract HPO labels closely track the Cataract 11 truth"),
    "NAT81_050": ("POSSIBLE_LEAKAGE", "aortic/pulmonic stenosis HPO labels closely track both stenosis truths"),
    "NAT81_053": ("POSSIBLE_LEAKAGE", "HP:0000510 Rod-cone dystrophy is a close disease-class proxy for retinitis pigmentosa"),
}


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("–", "-").replace("—", "-")).strip().lower()


def source_location_for(mapping: dict, upstream_case: dict, case: dict) -> str:
    if mapping["source_pmcid"] == "PMC12954329":
        return "Supplementary Table 1, sheet '1. HPO phenotypes', KFID/HPOnumber row"
    if mapping["source_pmcid"] == "PMC9778442" and mapping["source_clause"] == "(source-provided)":
        return f"Table 1, row '{mapping['hpo_name']} ({mapping['hpo_id']})'"

    prose = upstream_case.get("original_phenotype_text")
    locations = upstream_case.get("original_phenotype_text_locations", [])
    if isinstance(prose, str):
        fragments = [x.strip() for x in prose.split("||")]
        needle = normalize(mapping["source_clause"])
        phrase = normalize(mapping["original_phrase"])
        for i, fragment in enumerate(fragments):
            hay = normalize(fragment)
            if (needle and needle in hay) or (phrase and phrase in hay):
                if i < len(locations):
                    return locations[i]
    return case["source_location"]


def make_queue(case_id: str, issue_type: str, value: str, evidence: str,
               location: str, reason: str, question: str) -> dict:
    return dict(zip(QUEUE_FIELDS, [case_id, issue_type, value, evidence,
                                   location, reason, question]))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    manifest = list(csv.DictReader((DATA / "primary81_manifest.csv").open()))
    by_upstream = {row["upstream_case_id"]: row for row in manifest}
    frozen = read_jsonl(DATA / "frozen_primary81.jsonl")
    frozen_by_id = {row["case_id"]: row for row in frozen}
    upstream_cases = {
        row["case_id"]: row for row in read_jsonl(UPSTREAM / "included_cases.jsonl")
    }

    mappings: dict[str, list[dict]] = defaultdict(list)
    with (UPSTREAM / "phenotype_mapping.csv").open(newline="") as handle:
        for row in csv.DictReader(handle):
            manifest_row = by_upstream.get(row["case_id"])
            if manifest_row and row["status"] == "positive":
                mappings[manifest_row["case_id"]].append(row)

    hpo_rows: list[dict] = []
    case_rows: list[dict] = []
    queue_rows: list[dict] = []
    case_reasons: dict[str, list[str]] = defaultdict(list)

    for case in frozen:
        cid = case["case_id"]
        upstream = upstream_cases[case["upstream_case_id"]]
        term_statuses: list[str] = []

        for mapping in sorted(mappings[cid], key=lambda x: x["hpo_id"]):
            key = (cid, mapping["hpo_id"])
            phrase = mapping["source_clause"]
            location = source_location_for(mapping, upstream, case)
            status = "CONFIRMED"
            notes = "Direct patient-specific source phrase supports the HPO label or an exact synonym."

            if mapping["source_pmcid"] == "PMC12954329":
                phrase = f"{mapping['hpo_name']} ({mapping['hpo_id']})"
                notes = "The publication supplies this exact HPO identifier in a patient-specific supplementary-table row."
                if key == ("NAT81_034", "HP:0001249"):
                    phrase = "Intellectual disability, moderate (HP:0002342)"
                    notes = "The source supplies the more specific patient-level term HP:0002342; the benchmark additionally maps its phrase to the entailed parent HP:0001249."
            elif mapping["source_clause"] == "(source-provided)":
                phrase = f"{mapping['hpo_name']} ({mapping['hpo_id']})"
                notes = "The publication supplies this exact HPO identifier in a patient-specific table."
            if key in SOURCE_EVIDENCE_CORRECTIONS:
                phrase, location, notes = SOURCE_EVIDENCE_CORRECTIONS[key]
            if key in AMBIGUOUS_HPO:
                status = "AMBIGUOUS"
                notes = AMBIGUOUS_HPO[key]
                case_reasons[cid].append(f"ambiguous HPO mapping {mapping['hpo_id']}: {notes}")
                queue_rows.append(make_queue(
                    cid, "HPO_MAPPING_AMBIGUITY",
                    f"{mapping['hpo_id']} {mapping['hpo_name']}", phrase, location,
                    notes,
                    f"Does the quoted phrase support {mapping['hpo_id']} {mapping['hpo_name']} without a meaningful change in specificity?",
                ))
            if key in NEGATION_CONFLICTS:
                evidence, location = NEGATION_CONFLICTS[key]
                phrase = evidence
                status = "UNSUPPORTED"
                notes = "CRITICAL: the benchmark-positive term is explicitly negated for this patient."
                case_reasons[cid].append(f"critical negation conflict for {mapping['hpo_id']} {mapping['hpo_name']}")
                queue_rows.append(make_queue(
                    cid, "NEGATED_POSITIVE_HPO",
                    f"{mapping['hpo_id']} {mapping['hpo_name']}", evidence, location,
                    "The source explicitly reports the finding as absent/negative.",
                    f"Should {mapping['hpo_id']} be removed from the positive phenotype input and retained only as a negated finding?",
                ))
            if key in MISATTRIBUTED_HPO:
                evidence, location = MISATTRIBUTED_HPO[key]
                phrase = evidence
                status = "UNSUPPORTED"
                notes = "CRITICAL: the quoted feature belongs to patient 13, not benchmark patient 14."
                case_reasons[cid].append(f"patient-misattributed HPO {mapping['hpo_id']} {mapping['hpo_name']}")
                queue_rows.append(make_queue(
                    cid, "PATIENT_MISATTRIBUTION",
                    f"{mapping['hpo_id']} {mapping['hpo_name']}", evidence, location,
                    "The source sentence explicitly attributes the feature to another numbered patient.",
                    f"Does Table 3 or another patient-14-specific passage report {mapping['hpo_name']} for patient 14?",
                ))

            term_statuses.append(status)
            hpo_rows.append({
                "canonical_case_id": cid,
                "hpo_id": mapping["hpo_id"],
                "hpo_label": mapping["hpo_name"],
                "source_phrase": phrase,
                "source_location": location,
                "mapping_status": status,
                "notes": notes,
            })

        diagnoses = case["source_diagnoses"]
        diag_statuses: list[str] = []
        for i, diagnosis in enumerate(diagnoses, 1):
            status = "CONFIRMED"
            if (cid, i) in AMBIGUOUS_DIAGNOSES:
                reason, location = AMBIGUOUS_DIAGNOSES[(cid, i)]
                status = "AMBIGUOUS"
                case_reasons[cid].append(f"diagnosis {i} ambiguous: {reason}")
                queue_rows.append(make_queue(
                    cid, "DIAGNOSIS_AMBIGUITY", diagnosis["label_verbatim"],
                    diagnosis["pathogenicity_as_stated"], location, reason,
                    "Does the publication clearly treat this finding as a causal molecular diagnosis for this patient, despite the conflicting wording/classification?",
                ))
            diag_statuses.append(status)

        multilocus_status = "AMBIGUOUS" if cid == "NAT81_055" else "CONFIRMED"
        if cid == "NAT81_055":
            case_reasons[cid].append("multilocus status inherits the unconfirmed/uncertain chromosome-20 UPD issue")

        leakage_status, leakage_reason = LEAKAGE.get(cid, ("NO_LEAKAGE", ""))
        if leakage_status != "NO_LEAKAGE":
            case_reasons[cid].append(leakage_reason)
            queue_rows.append(make_queue(
                cid, leakage_status, "model-facing positive HPO IDs", leakage_reason,
                "Frozen inference input / HPO labels",
                "A phenotype HPO label exactly or closely names a benchmark truth diagnosis.",
                "Should this disease-level HPO term remain model-facing, be masked, or be reported as an explicit leakage sensitivity?",
            ))

        n_status = Counter(term_statuses)
        has_critical_hpo = n_status["UNSUPPORTED"] > 0
        has_ambiguity = n_status["AMBIGUOUS"] > 0 or "AMBIGUOUS" in diag_statuses or multilocus_status == "AMBIGUOUS"
        if has_critical_hpo:
            overall = "UNSUPPORTED"
        elif has_ambiguity:
            overall = "AMBIGUOUS"
        else:
            overall = "CONFIRMED"

        requires_clinician = cid in {"NAT81_035", "NAT81_055"}
        source_id = f"{case['source_pmcid']}; doi:{case['source_doi']}"
        out = {field: "" for field in CASE_FIELDS}
        out.update({
            "canonical_case_id": cid,
            "source_id": source_id,
            "publication_patient_id": case["source_patient_id"],
            "patient_identity_status": "CONFIRMED",
            "multilocus_status": multilocus_status,
            "multilocus_source_location": case["source_location"],
            "n_hpo": len(term_statuses),
            "n_hpo_confirmed": n_status["CONFIRMED"],
            "n_hpo_ambiguous": n_status["AMBIGUOUS"],
            "n_hpo_unsupported": n_status["UNSUPPORTED"],
            "negation_conflict": "YES" if any(k[0] == cid for k in NEGATION_CONFLICTS) else "NO",
            "patient_misattribution_risk": "YES" if any(k[0] == cid for k in MISATTRIBUTED_HPO) else "NO",
            "leakage_status": leakage_status,
            "overall_status": overall,
            "requires_clinician_review": "YES" if requires_clinician else "NO",
            "review_reason": "; ".join(dict.fromkeys(case_reasons[cid])) or "No source-fidelity discrepancy identified.",
        })
        for i in range(1, 4):
            if i <= len(diagnoses):
                dx = diagnoses[i - 1]
                out[f"diagnosis_{i}"] = dx["label_verbatim"]
                out[f"diagnosis_{i}_gene"] = dx["gene"]
                out[f"diagnosis_{i}_status"] = diag_statuses[i - 1]
                out[f"diagnosis_{i}_source_location"] = case["source_location"]
        case_rows.append(out)

    # Canonical ordering and integrity gates.
    case_rows.sort(key=lambda x: x["canonical_case_id"])
    hpo_rows.sort(key=lambda x: (x["canonical_case_id"], x["hpo_id"]))
    queue_rows.sort(key=lambda x: (x["canonical_case_id"], x["issue_type"], x["benchmark_value"]))
    assert len(case_rows) == 81
    assert len({x["canonical_case_id"] for x in case_rows}) == 81
    assert len(hpo_rows) == sum(int(x["n_hpo"]) for x in case_rows) == 1074
    assert all(
        int(x["n_hpo"]) == int(x["n_hpo_confirmed"]) + int(x["n_hpo_ambiguous"]) + int(x["n_hpo_unsupported"])
        for x in case_rows
    )

    with (OUT / "case_validation.tsv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CASE_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(case_rows)
    with (OUT / "hpo_validation.tsv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=HPO_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(hpo_rows)
    with (OUT / "manual_review_queue.tsv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=QUEUE_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(queue_rows)

    overall = Counter(x["overall_status"] for x in case_rows)
    diagnosis_discrepancies = sum(
        1 for row in case_rows for i in range(1, 4)
        if row[f"diagnosis_{i}"] and row[f"diagnosis_{i}_status"] != "CONFIRMED"
    )
    hpo_discrepancies = Counter(x["mapping_status"] for x in hpo_rows)
    misattribution_cases = sum(x["patient_misattribution_risk"] == "YES" for x in case_rows)
    leakage_cases = sum(x["leakage_status"] != "NO_LEAKAGE" for x in case_rows)
    clinician_cases = sum(x["requires_clinician_review"] == "YES" for x in case_rows)

    flagged_lines = []
    for row in case_rows:
        if row["overall_status"] in {"AMBIGUOUS", "UNSUPPORTED", "SOURCE_UNAVAILABLE"}:
            reasons = row["review_reason"].split("; ")
            if row["overall_status"] == "UNSUPPORTED":
                reason = next((x for x in reasons if "critical" in x or "misattributed" in x), reasons[0])
            else:
                reason = next((x for x in reasons if x.startswith("diagnosis")), reasons[0])
            flagged_lines.append(f"- `{row['canonical_case_id']}` — **{row['overall_status']}**: {reason.rstrip('.')}.")

    summary = f"""# Natural benchmark source-fidelity validation

## Scope and method

This is source-fidelity validation, not clinical re-diagnosis. The 81-case frozen primary cohort was joined to the authoritative manifest and upstream extraction by canonical/upstream case ID, never row position. Patient-specific article XML and the cited supplementary tables were inspected. Existing benchmark records were not edited. `SOURCE_UNAVAILABLE` is retained as a possible status, but no reviewed case remained unavailable: 41/44 articles were reacquired as Europe PMC XML, two author manuscripts through NCBI full text, and the remaining article through its rendered PMC/publisher text.

## Counts

- Total cases reviewed: **{len(case_rows)}**
- CONFIRMED: **{overall['CONFIRMED']}**
- AMBIGUOUS: **{overall['AMBIGUOUS']}**
- UNSUPPORTED: **{overall['UNSUPPORTED']}**
- SOURCE_UNAVAILABLE: **{overall['SOURCE_UNAVAILABLE']}**
- Requiring clinician/geneticist review: **{clinician_cases}**
- Diagnosis discrepancies (AMBIGUOUS or UNSUPPORTED diagnosis fields): **{diagnosis_discrepancies}**
- Phenotype mapping discrepancies: **{hpo_discrepancies['AMBIGUOUS'] + hpo_discrepancies['UNSUPPORTED']}** ({hpo_discrepancies['AMBIGUOUS']} ambiguous; {hpo_discrepancies['UNSUPPORTED']} unsupported)
- Possible patient-misattribution cases: **{misattribution_cases}**
- Possible leakage cases: **{leakage_cases}** ({sum(x['leakage_status'] == 'LEAKAGE' for x in case_rows)} LEAKAGE; {sum(x['leakage_status'] == 'POSSIBLE_LEAKAGE' for x in case_rows)} POSSIBLE_LEAKAGE)

All **1,074** model-facing positive HPO terms are represented once in `hpo_validation.tsv`. Every case-level HPO count reconciles exactly to confirmed + ambiguous + unsupported.

## Ambiguous or unsupported cases

{chr(10).join(flagged_lines)}

## Principal factual discrepancies

- Seven benchmark-positive HPO terms are explicitly negated or expressly ruled out in their patient source: hepatitis (`NAT81_002`, `NAT81_031`), steatorrhea (`NAT81_028`), hypogonadism (`NAT81_045`), lymphedema (`NAT81_058`), developmental regression (`NAT81_066`), and craniosynostosis (`NAT81_071`). These are critical discrepancies.
- Two HPO terms for `NAT81_026` (seizure and hyperkinetic movements) come from a sentence explicitly describing patient 13, while the benchmark record is patient 14. Patient 14's Table 3 row does not report either feature.
- `NAT81_035` has an unresolved within-publication conflict: the main text calls the WNT10A finding pathogenic, while Supplementary Table 8 calls it VUS and records no molecular diagnosis in the EMR.
- `NAT81_055` is described by the article as a dual diagnosis, but the chromosome-20 UPD was labeled uncertain in the clinical report and independent confirmation was recommended but not reported.

## Leakage interpretation

The frozen service payload contains case ID plus HPO IDs only; it does not directly contain genes, variants, OMIM/ORPHA IDs, truth cardinality, or free-text diagnosis fields. Nevertheless, several submitted HPO identifiers decode to exact or near-exact diagnostic labels that overlap benchmark truths (for example, Pleuropulmonary blastoma and Congenital nephrotic syndrome). They are therefore flagged as leakage or possible leakage at the semantic input level rather than being cleared merely because the wire representation is an HPO code.

## Human review

`manual_review_queue.tsv` contains narrow factual or interpretive questions only. The two diagnosis-assertion conflicts are the only cases marked as requiring clinician/geneticist review; negation, patient-number attribution, lexical mapping, and HPO-label leakage can be verified by a non-clinical curator against the cited rows/passages.
"""
    (OUT / "summary.md").write_text(summary)

    print(f"wrote {len(case_rows)} cases, {len(hpo_rows)} HPO rows, {len(queue_rows)} queue rows")
    print(f"overall={dict(overall)} hpo={dict(hpo_discrepancies)}")


if __name__ == "__main__":
    main()
