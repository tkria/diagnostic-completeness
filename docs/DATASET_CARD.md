# Dataset card

Two datasets: a **synthetic** compositional dual-diagnosis benchmark and a
**natural** literature-derived multilocus cohort. Each is frozen,
hash-manifested, rebuilt offline by `make verify`, and regenerated from
public sources by `make regenerate`.

## 1. Directory layout

Directory names are those of the original research freeze. Renaming them
would invalidate the recorded hashes and paths inside the frozen manifests.

| Directory | Contents |
|---|---|
| `data/rarebench_lirical_dual100/` | synthetic primitives: the 370 eligible source cases and the 67,692 scored candidate pairs |
| `data/rbl370_dual185/` | the synthetic benchmark: 370 single-diagnosis cases, 185 disjoint duals, matching record, QC |
| `data/rbl370_dual185/mixed_cardinality/` | the same 555 cases shuffled into one mixed single/dual view |
| `data/public_multilocus_v2/` | the released literature cohort (109 patients) and every curation record: search hits, triage, source list, extraction records, exclusions, HPO mapping, verbatim gate, licences |
| `data/public_multilocus_natural_eval_v1/` | the 81-case primary evaluation cohort, the 46-case strict subset, the truth-normalization table and truth join, the leakage audit, and the model-facing input file |
| `data/natural_source_validation/` | the case-, HPO- and review-queue-level source-fidelity validation of the 81, and the sensitivity-subset memberships |
| `data/reference/` | the minimum needed from two other cohorts for deduplication: HPO profiles and IDs of the 23 `all23` cases, and (DOI, published patient ID) keys of the 11 Codex-V2 cases |

## 2. Synthetic benchmark — `rbl370_dual185`

**What it is.** All 370 eligible RareBench-LIRICAL single-diagnosis cases,
paired into 185 duals so that every source is used exactly once (a perfect
matching). A dual's phenotype is the **union** of its two members' HPO terms;
its truth set is the two members' diagnoses.

**Eligibility.** Exactly one OMIM truth, at least one HPO term current in
HPO 2026-06-23, and the truth disease annotated in the OMIM part of
`phenotype.hpoa` 2026-06-23. All 370 RareBench-LIRICAL records qualify.

**Candidate pool.** Every unequal-disease pair (67,692), scored by the
symmetric best-match-average Resnik similarity of the two HPO profiles, with
information content from the OMIM annotations, and cut into terciles
(`low_overlap`, `moderate_overlap`, `high_overlap`; 22,564 each).

**How pairs were chosen.** A deterministic two-stage CP-SAT integer program
(`ortools==9.15.6755`, seed `20260905`, one worker):

* Stage 1 minimises the spread of per-tier mean union-HPO-count.
* Stage 2 fixes the stage-1 optimum and minimises the sum of candidate-pair-ID
  ranks, as a deterministic tie-break.
* Tier quotas 62/62/61; the 61 goes to the tier with the smallest raw pool,
  ties broken by ascending tier name.
* Same-disease pairs are forbidden. **No outcome data was used.**

Both stages solve to proven optimality (about 90 s and 130 s).

**Known degeneracy.** 13 of the 185 pairs are flagged degenerate (one member's
HPO set is ≥80% contained in the other's, or the smaller member has fewer than
4 terms). The flags are in `quality_control.json`; the pairs are **not**
removed, so any analysis can include or exclude them explicitly.

**Reproduction.**

* `make verify` rebuilds `frozen_singles.jsonl`, `frozen_pairs.jsonl` and the
  QC block byte-identically from the source cases, the candidate pool and the
  recorded selection.
* `make regenerate-synthetic` rebuilds the source cases (byte-identical) and
  the candidate pool from RareBench and HPO, re-solves the matching, and
  rebuilds the mixed view. The re-solved matching and all derived files are
  byte-identical to the release. In the candidate pool every tier and every
  non-score field is identical; 3 of 67,692 scores differ by about 1e-12,
  because the frozen pool summed in set-iteration order. The frozen pool is
  the canonical input to the matching.

## 3. Natural cohort — `public_multilocus_v2` → `public_multilocus_natural_eval_v1`

**What it is.** Published patients with two or more independently established
molecular diagnoses, curated from the open-access literature. Construction is
documented in `docs/LITERATURE_COHORT_CONSTRUCTION.md`.

**Released cohort: 109 patients.** Released only if all hold: ≥2 distinct
disease loci; each counted diagnosis asserted causal by the source (a stated
pathogenic/likely-pathogenic class, or an explicit diagnosis-level causal
assertion; VUS-dependent, candidate-gene and modifier-only second findings are
excluded); phenotype attributable to that individual; ≥1 HPO term maps under
the conservative mapper; the patient is unambiguously identifiable within the
source; every quoted phenotype fragment verified verbatim against the source.

**Primary evaluation cohort: 81.** The subset of the 109 meeting all three of:
phenotype quality Tier A or B; ≥5 positive mapped HPO terms; ≥2 established
diagnoses. Canonical IDs `NAT81_001`…`NAT81_081`, assigned by
(PMCID, published patient ID, upstream case ID) order.

| Stratum within the 81 | n | Rule |
|---|---|---|
| exact-dual | 71 | exactly 2 established diagnoses |
| triple / multi | 10 | ≥3 established diagnoses |
| strict molecular | 46 | every established diagnosis carries a stated variant class |

**Phenotype quality tiers.** A = the source prints patient-level HPO IDs
(13 of 81). B = detailed patient-level text or table, conservatively mapped
(68 of 81). C = sparse; excluded from the primary cohort.

**Truth normalization.** Automated, rank-blind, gene-constrained, and
hash-frozen before any tool output was read. The verbatim published diagnosis
is authoritative; normalized OMIM/ORPHA identifiers sit alongside it. 131 of
174 truths are disease-level scorable; the rest are listed in
`truth_normalization_residuals.csv`. The table is shipped as a frozen input
(see `docs/LITERATURE_COHORT_CONSTRUCTION.md` §5).

**Model-facing input.** `inference_input/frozen_pairs.jsonl` carries only the
HPO profile and case ID per patient: no diagnosis, gene, variant or source
text.

## 4. The 109 / 81 / 62 / 46 distinction, and the three different 62s

* **109** — every released patient.
* **81** — the primary evaluation cohort.
* **46** — the strict molecular subset *within* the 81.
* **62** means three different things in this data. Never write "the 62"
  without saying which:

| The 62 | Defined over | Nested in the 81? | Within the 81 it is |
|---|---|---|---|
| molecular-confidence stratum: every established diagnosis has a stated variant class | the 109 | no | 46 |
| `OPEN_REDISTRIBUTABLE` source-licence class (§6) | the 109 | no | 47 |
| source-fidelity `CONFIRMED_ONLY` (§5) | the 81 | yes | 62 |

Quote 109 for cohort size, 81 for any evaluation denominator, 46 for the
strict molecular sensitivity analysis. The rejected 62-as-subset definition is
recorded in `cohort_selection.json → rejected_strict_core_definition`.

## 5. Source-fidelity strata — a post-hoc audit, not a re-curation

For every one of the 81 primary cases, an LLM reviewed the cited
patient-specific source passages for support of the recorded diagnoses and
of the HPO terms supplied to the models (paper, Supplementary Section S5).
This is **source validation, not clinical re-diagnosis**: it asks whether each
benchmark field is supported by the passage it cites. **No benchmark record
was edited.**

| Status | n | Meaning |
|---|---|---|
| CONFIRMED | 62 | every audited field met the source-fidelity criteria |
| AMBIGUOUS | 11 | a field is defensible but not unambiguous in the source |
| UNSUPPORTED | 8 | a field carries a source-fidelity discrepancy, most often a benchmark-positive HPO term the cited passage explicitly negates |

Of 1,074 model-facing positive HPO terms, 1,050 are CONFIRMED, 15 AMBIGUOUS and
9 UNSUPPORTED. The review's decisions are recorded as fixed tables in
`scripts/build_natural_source_validation.py`, and the validation tables are
regenerated from them. Two within-publication diagnosis-assertion conflicts
are flagged for clinician or geneticist review.

Two derived subsets are for **post-hoc sensitivity analysis only**; neither
replaces the primary cohort: **EXCLUDE_UNSUPPORTED (73)** and
**CONFIRMED_ONLY (62)**, strictly nested (62 ⊂ 73 ⊂ 81). Membership is in
`data/natural_source_validation/subset_membership.tsv`, which also carries an
exploratory no-leakage subset (68) that is not nested in the other two.

## 6. Redistribution and licensing of source material

Each literature source carries a `source_reuse_class`, derived from its stated
licence:

| Class | patients (of 109) |
|---|---|
| `OPEN_REDISTRIBUTABLE` | 62 |
| `OPEN_WITH_RESTRICTIONS` (non-commercial or no-derivatives terms) | 31 |
| `DERIVED_ONLY` (no clear redistribution terms) | 16 |

**This repository withholds verbatim phenotype prose for every class**, not
only the restricted ones. The released records carry derived data (HPO terms,
diagnoses, citations, curation grades) and a pointer encoding from which
`scripts/rehydrate_prose.py` restores the text locally from Europe PMC (see
`docs/LITERATURE_COHORT_CONSTRUCTION.md` §7). Full texts, supplements, table
renderings and raw search pages are never included.

Curated diagnosis fields (`label_verbatim`, `pathogenicity_as_stated`,
`variant`) and curator notes contain short quotations of the source's
diagnostic statements, with the source cited in the same record. They are
kept so that each diagnosis can be checked against its evidence; see
`THIRD_PARTY_NOTICES.md`.

## 7. Known dataset limitations

* Phenotype extraction was LLM-assisted. It is guarded by a deterministic
  verbatim gate, but the choice of which text constitutes a patient's
  phenotype has had no independent human pass; `manually_reviewed` is `false`
  on every mapping row. The source-fidelity audit found discrepancies in 19 of
  the 81 records; two diagnosis-assertion conflicts it raised are queued for
  clinician review.
* The original extraction was run by an agent session whose model and prompt
  hash were not recorded. `make extract` re-implements it with a recorded
  model and prompt, but produces a new cohort version.
* Choosing the 87 sources from the search hits was a manual/agent screening
  step without a script; its outcome is recorded in `source_selection.csv`.
* Ascertainment is biased toward publishable, striking dual diagnoses.
* Phenotype depth varies by an order of magnitude (1–53 mapped terms; median
  8 over the 109).
* 6 of the 81 arise from a single mutational event (for example a UPD that
  both causes an imprinting disorder and unmasks a recessive allele); they are
  flagged in `mutational_origin`, not removed.
* The synthetic duals are compositional — the union of two independent
  patients' profiles — not observed co-occurrences.
