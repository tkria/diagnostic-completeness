# public_multilocus_natural_eval_v1

The frozen **natural** (literature-derived, molecularly confirmed) multilocus
evaluation release for this project. It is the external-validity counterpart to
the synthetic `rbl370_dual185` benchmark, and is evaluated under the identical
inference and scoring protocol.

Upstream curation lives in `data/public_multilocus_v2/` and is **not modified**
by this release. This directory only *selects*, *freezes* and *annotates*.

## Cohorts

| file | N | contract |
|---|---:|---|
| `frozen_primary81.jsonl` | **81** | phenotype tier A or B **and** >= 5 positive mapped HPO terms **and** >= 2 established diagnoses |
| `frozen_strict46.jsonl` | **46** | the primary contract **and** every established diagnosis carries a stated molecular/variant classification |

`strict46` is a strict subset of `primary81`, so the same frozen tool outputs
re-score on it without a second inference run.

### Why 46 and not 62

The upstream report quotes a strict molecular stratum of **62**. That figure is
computed over all **109** released patients and applies only the
variant-classification test — it does **not** apply the tier or HPO-depth
filters, so it is *not nested* inside the 81. Sixteen of its members are tier C
or carry fewer than five mapped HPO terms (ten carry three or fewer, two carry
one), which cannot support a retrieval metric. The intersection of the two
criteria is 46, and that is what is frozen here. `inclusion_audit.csv` carries
the `in_report_molecular_stratum62` column so the 62 remains inspectable.

## Disease truths: verbatim source, auxiliary normalization

The **verbatim source diagnosis is authoritative and is never overwritten.**
Every case carries `source_diagnoses[]` exactly as curated upstream
(`label_verbatim`, `gene`, `variant`, `pathogenicity_as_stated`).

Normalized disease identifiers are attached **alongside** it, in `truth[]`, as
auxiliary metadata:

| field | meaning |
|---|---|
| `source_diagnosis_label_verbatim` | the source's own words, unmodified |
| `source_gene_field_verbatim` | the source's own gene field, unmodified |
| `evaluator_truth_name` | a derived short disease-name form of the verbatim label, used as the "Standard diagnosis" string for the paper-style judge; the derivation rules are documented in `scripts/build_truth_normalization_natural81.py` |
| `disease_id`, `accepted_disease_ids` | OMIM identifiers from the automated pipeline |
| `match_type`, `normalization_confidence`, `normalization_note` | how that identifier was reached |
| `disease_level_scorable` | whether the deterministic track can score this truth |
| `manually_reviewed` | `false` throughout — no human normalization pass has been made |

### Two scoring tracks

* **Primary — `gpt-4o` paper-style disease-equivalence judge.** Prompt and model
  verbatim from `vendor/DeepRare/eval.py`, identical to `rbl370_dual185` and the
  all23 natural evaluation. It judges the source's own diagnosis name against the
  method's top-5 names, so it covers **all 174** truths and does not depend on
  identifier normalization.
* **Sensitivity — deterministic OMIM identifier match.** Requires
  `accepted_disease_ids`, so its denominator is limited to the **131 / 174**
  truths (**45 / 81** cases with every established diagnosis normalized) that the
  automated pipeline resolved. Reported as a robustness check, never as the
  headline.

### Automated truth normalization

`scripts/build_truth_normalization_natural81.py` is rank-blind: it reads only the
frozen cohort and pinned reference releases (`phenotype.hpoa` 2026-06-23,
OMIM `mim2gene_medgen`, NCBI `Homo_sapiens.gene_info`, Orphanet `en_product6.xml`
2026-06-23, and the repository disease-alias tables), and is frozen by SHA-256 in
`truth_normalization_natural81.freeze.json` before any rank is read.

Its decisive step is **gene constraint**: an exact authoritative disease-name
match is intersected with the set of diseases OMIM GeneMap and Orphanet associate
with the source's *own* reported gene. Neither key alone is reliable on this
cohort's labels; name-only resolution left 53/81 cases unscorable.

| match type | truths |
|---|---:|
| `inline_identifier_confirmed_by_gene` | 54 |
| `gene_constrained_name_match` | 50 |
| `inline_identifier` | 9 |
| `unique_gene_disease_association` | 8 |
| `name_match_not_corroborated_by_gene` | 5 |
| `gene_umbrella_all_subtypes` | 2 |
| `name_match_only` | 2 |
| `gene_constrained_name_match_family` | 1 |
| **scorable total** | **131** |
| `ambiguous_gene_family_too_wide` | 26 |
| `unresolved` | 17 |
| **not scorable (see `truth_normalization_residuals.csv`)** | **43** |

The 43 residual truths are two recognisable kinds and are listed in full in
`truth_normalization_residuals.csv`: chromosomal aneuploidies and CNV syndromes
with no gene-level disease entity (Turner x6, Down x2, trisomies, microdeletion
and microduplication syndromes), and gene-level or eponymous diagnoses absent
from the pinned alias tables (CADASIL, citrin deficiency, NF2, hemochromatosis,
`COL2A1`-related, `GJB2`-related, BRCA2 HBOC). No manual normalization has been
applied to them.

## Files

| file | contents |
|---|---|
| `frozen_primary81.jsonl`, `frozen_strict46.jsonl` | the two immutable evaluation cohorts |
| `primary81_manifest.csv`, `strict46_manifest.csv` | flat per-case manifests |
| `cohort_primary81.jsonl`, `cohort_strict46.jsonl` | cohort selection before truths were attached |
| `cohort_selection.json` | selection contract, verified counts, composition |
| `inclusion_audit.csv` | all 109 upstream cases with every criterion and the exclusion reason |
| `truth_normalization_natural81.csv` | one row per source diagnosis, with full normalization provenance |
| `truth_normalization_natural81.freeze.json` | rank-blind freeze record, resource hashes |
| `truth_normalization_residuals.csv` | the 43 unresolved truths, for review |
| `leakage_audit.json` | duplicate, sibling and cross-cohort overlap findings and decisions |
| `inference_input/` | the exact bytes submitted to the services |
| `provenance.json`, `hashes.txt` | git SHA and SHA-256 of every artifact |

## Case IDs

`NAT81_001` .. `NAT81_081`, assigned deterministically by sorting the primary
cohort on `(source_pmcid, source_patient_id, upstream_case_id)`. Every case also
carries `upstream_case_id` for the join back to `public_multilocus_v2`.

Predictions are joined to cases by **canonical case ID only**, and each raw
result file's own recorded `case_id` is asserted against the frozen ID at scoring
time. Nothing is ever paired by row order or enumeration.

## What is withheld from the methods

Only `case_id` and the positive HPO term IDs are submitted. Diagnoses, genes,
variants, disease identifiers, **the number of true diagnoses**, source
identifiers, demographics and phenotype prose are all withheld.

## Known limitations

* 6 cases carry `mutational_origin = single_mutational_event` (one UPD or one
  structural variant producing both diagnoses). They satisfy the upstream
  contract but are not two independent mutational events; they are flagged, not
  dropped.
* 68 of 81 phenotype profiles are mapped from published text rather than printed
  as HPO identifiers; median 10 positive terms is a floor, not a full description
  of the patient.
* `manually_reviewed` is `false` for both the upstream HPO mapping and this
  release's disease normalization.
* Ascertainment is publication-driven. Striking, easily separable diagnosis pairs
  are over-represented relative to the near-miss pairs that actually defeat
  diagnostic systems, which biases *toward* systems looking good.
