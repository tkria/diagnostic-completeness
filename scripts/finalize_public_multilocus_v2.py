#!/usr/bin/env python3
"""Emit candidate_sources.csv, README.md and hashes.txt for the release."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import pathlib

ROOT = pathlib.Path("data/public_multilocus_v2")


def sha256(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def candidate_sources() -> int:
    """One row per screened record, carrying the screening outcome."""
    triage = list(csv.DictReader((ROOT / "screening_triage.csv").open()))
    prov = {r["pmcid"]: r for r in csv.DictReader((ROOT / "source_provenance.csv").open())}
    fetched = {p.stem for p in (ROOT / "fulltext").glob("*.xml")}

    rows = []
    for t in triage:
        pmcid = t.get("pmcid", "")
        p = prov.get(pmcid)
        if p is not None:
            outcome = "extracted"
            detail = p["verdict"]
        elif pmcid and pmcid in fetched:
            outcome = "full_text_retrieved_not_extracted"
            detail = ""
        else:
            outcome = "screened_title_abstract_only"
            detail = ""
        rows.append({
            "epmc_id": t.get("epmc_id", ""), "pmid": t.get("pmid", ""),
            "pmcid": pmcid, "doi": t.get("doi", ""), "year": t.get("year", ""),
            "journal": t.get("journal", ""), "title": t.get("title", ""),
            "is_open_access": t.get("is_open_access", ""),
            "matched_search_phrases": t.get("n_matched_phrases", ""),
            "triage_bucket": t.get("triage_bucket", ""),
            "title_signals": t.get("title_signals", ""),
            "screening_outcome": outcome,
            "extraction_verdict": detail,
        })

    # sources pursued outside the Europe PMC hit list (e.g. found via the
    # parallel Codex screen or a reference chase) still belong in the record
    seen = {r["pmcid"] for r in rows if r["pmcid"]}
    for pmcid, p in prov.items():
        if pmcid not in seen:
            rows.append({
                "epmc_id": "", "pmid": "", "pmcid": pmcid, "doi": p["doi"],
                "year": "", "journal": "", "title": p["title"],
                "is_open_access": "", "matched_search_phrases": "",
                "triage_bucket": "added_outside_europepmc_hit_list",
                "title_signals": "", "screening_outcome": "extracted",
                "extraction_verdict": p["verdict"],
            })

    with (ROOT / "candidate_sources.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader(); w.writerows(rows)
    return len(rows)


README = """# public_multilocus_v2

A public-data-only validation cohort of **molecularly confirmed patients who
carry two or more independent rare-disease diagnoses**, curated from the
primary literature to strengthen external validation of this project's
synthetic multi-diagnosis benchmark.

It is an *external reality check*, not a replacement for the controlled
synthetic benchmark, and not a clinically representative sample.

## What is here

| file | contents |
|---|---|
| `candidate_sources.csv` | every record screened, with its triage bucket and screening outcome |
| `source_provenance.csv` | one row per source that reached extraction: licence, reuse class, verdict |
| `included_cases.jsonl` | the released cases (one JSON object per patient) |
| `excluded_cases.csv` | every candidate patient that failed the contract, with the reason |
| `phenotype_mapping.csv` | every phenotype phrase considered, mapped or not, with method and confidence |
| `verbatim_verification.csv` | per-fragment proof that quoted phenotype text occurs in its source |
| `quality_control.json` | machine-readable release statistics |
| `hashes.txt` | sha256 of every artifact above |
| `extraction/` | per-source intermediate extraction records (the LLM-assisted layer) |
| `fulltext/`, `supplements/`, `tables_txt/` | retrieved source material (inputs, not redistributed outputs) |

## Inclusion contract

A patient is released only if **all** of the following hold:

1. two or more distinct disease loci are reported for that individual;
2. each counted diagnosis is asserted by the source as causal — a stated
   pathogenic / likely-pathogenic classification, or an explicit
   diagnosis-level causal assertion. VUS-dependent, candidate-gene,
   predicted-only and modifier/susceptibility-only second findings are
   excluded;
3. phenotype information is attributable to that individual;
4. at least one HPO term maps from it under the conservative mapper;
5. the patient's identity within the source is unambiguous;
6. every quoted phenotype fragment is located in the source by
   `scripts/verify_extraction_verbatim.py`.

Cases from sources already represented in the frozen `all23` cohort are not
re-released here.

## How phenotypes were mapped

Mapping is deterministic and conservative (`scripts/map_phenotypes_public_multilocus_v2.py`):

* only **exact** matches against the pinned HPO release are emitted — no fuzzy
  matching, no embeddings, no LLM inference. Ambiguous text stays unmapped;
* negated findings ("no seizures") and table cells marked absent
  (`Hydrops -`, `Abnormality of the eye: no`) are recorded as **negated**, never
  as positive terms;
* findings attributed to a relative are dropped from the patient's profile;
* a small, documented abbreviation table (ID, DD, CC, ASD, ...) is applied
  lexically, and any term reached that way is graded MEDIUM, never HIGH;
* a term asserted both present and absent is dropped and surfaced for review.

Confidence: **HIGH** exact term label, **MEDIUM** exact synonym or an expanded
abbreviation, **LOW** broad/narrow/related synonym or a short single token.
`manually_reviewed` is `false` for every row: the mapping is machine-verifiable
but has not had a separate human pass.

## Phenotype-quality tiers (never merge these)

* **A** — the source prints patient-level HPO identifiers.
* **B** — detailed patient-level text or table, mapped with >= 4 terms of
  mostly HIGH/MEDIUM confidence.
* **C** — sparse but usable phenotype.

## Reuse and redistribution

Each source carries a `reuse_class`:

* `OPEN_REDISTRIBUTABLE` — explicit open licence; verbatim phenotype prose is
  included with attribution.
* `DERIVED_ONLY` — licence absent or unclear (typically a PMC author
  manuscript). Derived HPO annotations are released as factual observations;
  **the source prose is withheld** and replaced by a digest, a character count
  and a location pointer, so the record can be reconstructed by anyone with
  lawful access to the source.
* `POINTER_ONLY` — full text not retrievable; pointers only.

No controlled-access data was used. DECIPHER patient records were not copied:
their terms of use require an agreement for bulk reuse.

## Known limitations

* The extraction layer is LLM-assisted. It is guarded by deterministic
  verbatim verification, but the *selection* of which text constitutes a
  patient's phenotype has not had an independent human pass.
* Ascertainment is strongly biased toward publishable, striking dual
  diagnoses; this is a case-report-weighted convenience sample.
* Phenotype depth varies by an order of magnitude across sources.
* Sparse Tier C cases contribute little retrievable signal.

## Reproducing

```
python3 scripts/search_public_multilocus_v2.py       # Europe PMC systematic search
python3 scripts/screen_public_multilocus_v2.py       # abstracts + deterministic triage
python3 scripts/fetch_public_multilocus_v2.py        # full texts + supplements
#      per-source extraction -> data/public_multilocus_v2/extraction/*.json
python3 scripts/verify_extraction_verbatim.py        # anti-fabrication gate
python3 scripts/assemble_public_multilocus_v2.py     # contract + HPO mapping + release
python3 scripts/finalize_public_multilocus_v2.py     # candidate sources, README, hashes
```
"""


def main() -> None:
    n = candidate_sources()
    (ROOT / "README.md").write_text(README)
    files = ["candidate_sources.csv", "source_provenance.csv", "included_cases.jsonl",
             "excluded_cases.csv", "phenotype_mapping.csv", "verbatim_verification.csv",
             "quality_control.json", "README.md", "search_hits.csv",
             "screening_triage.csv", "fetch_log.csv"]
    lines = [f"# public_multilocus_v2 artifact digests",
             f"# generated {dt.datetime.now(dt.timezone.utc).isoformat()}"]
    for name in files:
        p = ROOT / name
        if p.exists():
            lines.append(f"{sha256(p)}  {name}")
    hpo = pathlib.Path("data/raw/rescue/hp.obo")
    if hpo.exists():
        lines.append(f"{sha256(hpo)}  (pinned input) data/raw/rescue/hp.obo")
    (ROOT / "hashes.txt").write_text("\n".join(lines) + "\n")
    qc = json.loads((ROOT / "quality_control.json").read_text())
    print(f"candidate_sources.csv rows: {n}")
    print(f"included: {qc['included_patients']}  excluded: {qc['excluded_patients']}")
    print(f"hashes.txt: {len(lines)-2} artifacts")


if __name__ == "__main__":
    main()
