# Literature cohort construction

How the natural (literature-derived) cohort was built, and what this
repository lets you redo.

## 0. Three different claims — read this first

**A. Procedural reproducibility.** You can re-run the documented search
protocol: the same database, query strings, screening rules, inclusion
contract, and extraction and normalization procedure (§1–§5).

> **We do not claim A produces an identical result set today.** Europe PMC's
> index grows and is revised; relevance ordering, open-access status, licence
> metadata and full-text availability all change. The 2026-09-08 retrieval is
> a snapshot of a moving corpus. Re-running the search will find papers that
> did not exist then and may miss papers it returned then.

**B. Regeneration from the frozen source list.** Starting from the 87 frozen
sources (`source_selection.csv`) and their released extraction records,
`make regenerate-literature` fetches the same open-access full texts and
supplements from Europe PMC (and NCBI PMC where Europe PMC has none), restores the withheld phenotype prose locally,
re-runs the anti-fabrication gate, the inclusion contract, the HPO mapping,
the cohort freeze, the truth join and the source-fidelity validation, and
compares every output with the release. **This is claimed and checked**:
see §8 for exactly what must match.

**C. Offline reconstruction.** `make verify` rebuilds the 81-case primary
cohort, every stratum, the truth join and the source-fidelity subsets from
the released parent cohort with no network access at all, under an audit
hook that raises on any socket connection.

What none of these redo is the **phenotype extraction** itself: the released
extraction records are the input to B. `make extract` re-runs extraction with
an LLM and produces a *new* cohort version, which is diffed against the
frozen one but never replaces it (§9).

---

## 1. Source and search strings

**Database.** Europe PMC REST search
(`https://www.ebi.ac.uk/europepmc/webservices/rest/search`), `resultType=lite`,
`pageSize=200`, cursor-paginated, max 3 pages per phrase.

**Sources included.** `SRC:MED` (MEDLINE/PubMed) and `SRC:PPR` (preprints).

**Query form.** For each phrase *P*: `"P" AND (SRC:MED OR SRC:PPR)`.

**The 16 phrases**, verbatim:

```
dual molecular diagnosis          blended phenotype
dual molecular diagnoses          blended phenotypes
dual diagnosis rare disease       two Mendelian disorders
multiple molecular diagnoses      multiple Mendelian diagnoses
multilocus pathogenic variation   double diagnosis exome
multilocus genomic variation      multiple genetic diagnoses
composite phenotype exome         second molecular diagnosis
coexisting Mendelian              two molecular diagnoses
```

**Targeted supplementary queries**, run to catch known idioms and cohorts the
phrase set under-covers: `double/triple trouble`, `three molecular diagnoses`,
`triple diagnosis`, plus UDN, Balci, and Türkiye/consanguinity cohort searches.

**Dates.** Search and screening executed **2026-09-08**; full-text and
supplement retrieval **2026-09-08** (156 retrievals, each logged with its
sha256 in `fetch_log.csv`); curation frozen **2026-09-09T01:16 UTC**; the
evaluation cohort frozen **2026-09-09T03:33 UTC**.

**Raw search pages** were stored under `data/public_multilocus_v2/search_raw/`.
They are publisher-retrieved material and are **not redistributed**; `search_hits.csv` (636 deduplicated records, hash-pinned) is the
released record of what the search returned.

**Validity check on the search itself.** 4 of the 5 source papers behind the
previously hand-curated `all23` cohort were independently re-discovered by
these queries. The fifth is a Research Square preprint the phrase set does not
index. A search that recovers previously hand-curated sources it was not told
about is doing its job.

## 2. Screening

636 unique records after deduplication. Abstracts and publication types were
fetched for all 636, then triaged **deterministically** — no LLM, no manual
judgement at this stage — against a fixed signal-term list:

```
dual diagnos, dual molecular, multiple molecular diagnos, multilocus,
multi-locus, two molecular diagnos, second molecular diagnos,
blended phenotype, double diagnos, two mendelian, multiple mendelian,
multiple genetic diagnos, coexistence, co-existence, co-occurrence,
cooccurrence, dual genetic, two genetic diagnos, two concomitant,
concomitant, coincidental, composite phenotype
```

| Bucket | Rule | n |
|---|---|---|
| high | a signal term appears in the **title** | 100 |
| medium | a signal term appears in the abstract but not the title | 138 |
| low | neither | 398 |

Every record and its bucket is in `screening_triage.csv`; every record taken
forward, with its screening outcome, is in `candidate_sources.csv`.

**87 sources reached full-text extraction.** 47 contributed at least one
released case.

## 3. Inclusion and exclusion contract

A patient is released only if **all** of the following hold:

1. two or more distinct disease loci are reported for that individual;
2. each counted diagnosis is asserted by the source as **causal** — a stated
   pathogenic / likely-pathogenic classification, or an explicit
   diagnosis-level causal assertion. VUS-dependent, candidate-gene,
   predicted-only and modifier/susceptibility-only second findings are
   **excluded**;
3. phenotype information is attributable to that individual, not to a cohort
   summary or a relative;
4. at least one HPO term maps from it under the conservative mapper;
5. the patient's identity within the source is unambiguous;
6. every quoted phenotype fragment is located verbatim in the source by
   `scripts/verify_extraction_verbatim.py`.

Cases from sources already represented in the frozen `all23` cohort were not
re-released. Case-level overlap with `all23` is **0**.

**172 candidate patients extracted → 109 released, 63 excluded.** Every
exclusion, with its reason, is in `excluded_cases.csv`. Nothing is dropped
silently.

## 4. Phenotype extraction and HPO mapping

**Extraction** (which text constitutes this patient's phenotype) is
LLM-assisted, per source, producing `data/public_multilocus_v2/extraction/*.json`.
In the original curation this was done by a coding-agent session following
`data/public_multilocus_v2/extraction/CASE_PROTOCOL.md`; no script, model
identifier or prompt hash was recorded for it. `scripts/extract_phenotypes.py`
re-implements the step against the Anthropic API from the same protocol
(`prompts/extraction_v1.md`) and records model, prompt hash and source hash in
every record it writes.

**The anti-fabrication gate.** Every quoted fragment must be located verbatim
in the retrieved source text before the record is accepted
(`verbatim_verification.csv`, hash-pinned). An extraction that quotes text not
present in its source fails the build.

**Mapping is deterministic and conservative**
(`scripts/map_phenotypes_public_multilocus_v2.py`), against a pinned HPO
release (`hp/releases/2026-06-23`, obo sha256 `a5092cbd…876b1b`):

* only **exact** matches are emitted — no fuzzy matching, no embeddings, no
  inference. Ambiguous text stays unmapped;
* negated findings ("no seizures", `Hydrops -`, `Abnormality of the eye: no`)
  are recorded as **negated**, never as positive terms;
* findings attributed to a relative are dropped from the patient's profile;
* a small documented abbreviation table (ID, DD, CC, ASD, …) is applied
  lexically, and any term reached that way is graded MEDIUM, never HIGH;
* a term asserted both present and absent is dropped and surfaced for review.

**Confidence grades.** HIGH = exact term label; MEDIUM = exact synonym or an
expanded abbreviation; LOW = broad/narrow/related synonym or a short single
token. Over the 109: 1,186 HIGH, 431 MEDIUM, 83 LOW positive mappings across
6,386 mapping rows. `manually_reviewed` is `false` on every row — see
`docs/DATASET_CARD.md` §7.

**Phenotype quality tiers.** A = the source prints patient-level HPO
identifiers; B = detailed patient-level text or table mapped with ≥4 terms of
mostly HIGH/MEDIUM confidence; C = sparse but usable. Over the 109:
13 A / 78 B / 18 C.


## 5. Disease normalization

Separate from, and later than, selection — and **frozen before any tool rank
file was read**, so it cannot have been tuned to a result.

* Automated, rank-blind and gene-constrained, in the research repository.
* The **verbatim published diagnosis is authoritative** and is never
  overwritten. Normalized OMIM/ORPHA identifiers and the derived
  `evaluator_truth_name` are attached *alongside* it as auxiliary metadata.
* The table is hash-pinned in `truth_normalization_natural81.freeze.json`;
  every rebuild re-checks that hash and refuses to proceed on drift.
* 131 of 174 truths are disease-level scorable. The 43 that the automated
  pipeline could not resolve are isolated in
  `truth_normalization_residuals.csv` — not silently dropped, and not
  hand-patched.

**This repository ships the frozen table as an input; it does not rebuild it.**
The original builder read disease-mapping files bundled with a third-party
tool distributed under CC BY-NC 4.0, which this repository does not
redistribute. A builder against public Orphanet and HPO annotation files is
future work; until then the frozen table is authoritative, and the truth join
that consumes it is regenerated and checked (§8).

## 6. From search results to the evaluation cohort

```
636  Europe PMC records (deduplicated)
 ↓   deterministic triage: 100 high / 138 medium / 398 low
 87  sources taken to full-text extraction        → source_selection.csv
 ↓   per-source LLM-assisted extraction + verbatim verification gate
172  candidate patients
 ↓   inclusion contract (§3); 63 excluded, each with a recorded reason
109  RELEASED PARENT COHORT      → data/public_multilocus_v2/included_cases.jsonl
 ↓   primary contract: Tier A or B  AND  ≥5 positive HPO  AND  ≥2 established
 81  PRIMARY EVALUATION COHORT   → frozen_primary81.jsonl   (NAT81_001…NAT81_081)
 ├── 71  exact-dual stratum      (exactly 2 established diagnoses)
 ├── 10  triple stratum          (≥3 established diagnoses)
 ├── 46  strict molecular subset (every diagnosis has a stated variant class)
 └── source-fidelity review: 62 CONFIRMED / 11 AMBIGUOUS / 8 UNSUPPORTED
       → post-hoc subsets 73 (excluding UNSUPPORTED) and 62 (CONFIRMED only)
```

Choosing the 87 sources from the triaged hits was a manual and agent-assisted
screening step with no script. Its outcome is recorded as data in
`source_selection.csv` (85 in the fetch script's list; 5 added from outside
the Europe PMC hit list, found through the parallel Codex screen or reference
chasing). The supplementary queries listed in §1 likewise have no script.

Canonical IDs are assigned by sorting on
`(source_pmcid, source_patient_id_exactly_as_published, upstream_case_id)` —
never by row order, never by any outcome.

## 7. Withheld prose, and how it comes back

Publisher prose is not redistributed. In the released files:

| File | Field | Replaced by |
|---|---|---|
| `extraction/*.json` | `phenotype_text_verbatim` | `phenotype_text_encoding` (below) |
| `included_cases.jsonl` | `original_phenotype_text` | withheld record: sha256, length |
| `phenotype_mapping.csv` | `original_phrase`, `source_clause` | `sha256:<hex>` of the original |
| `verbatim_verification.csv` | `fragment_preview` | `sha256:<hex>` |
| natural_source_validation `hpo_validation.tsv` | `source_phrase` | `sha256:<hex>` |
| natural_source_validation `manual_review_queue.tsv` | `source_evidence` | `sha256:<hex>` |

The pointer encoding (`scripts/prose_locator.py`) keeps the text's punctuation
and whitespace and replaces each word with a pointer `[part, start, length]`
into the content-normalized source where the same word, with the same case
and accents, occurs. A full-text part is one paragraph, table cell, title or
label, addressed by the sha256 of its normalized text; metadata that services
re-render (authors, affiliations, dates, licence statements, reference
lists, cross-reference labels) is excluded. Numbers and words of one or two
letters are kept as they are (7,727 of 36,324 words), and so are the 151
longer words the source does not contain, mostly labels the extractor wrote
in front of table-derived reconstructions. No released record contains more
than four consecutive longer literal words.

Each encoding also stores, per paragraph, a 16-hex-digit hash of the
normalized words it points into. When a paragraph has been re-rendered
upstream (a figure label moved out of it, a heading merged into it), the
decoder finds the same words at a shifted offset and confirms them against
that hash. Every restored text is then accepted only if it matches the
original's sha256.

`scripts/rehydrate_prose.py` rebuilds the texts. On the 2026-10-31 check,
all 172 patient texts restored exactly, both from the curation's own copies
and from a fresh download in which 14 full texts had been re-rendered by the
services since 2026-09-08; 84 of the 87 extraction records came back
byte-identical and the remaining 3 (edited by hand during curation, so their
whitespace layout is not a standard JSON serialization) identical as
canonical JSON.

Restored prose lives in `work/` and must never be committed.

## 8. What regeneration checks

`make regenerate-literature` (`scripts/regenerate_literature.py`) compares:

| Output | Must match |
|---|---|
| `included_cases.jsonl`, `phenotype_mapping.csv`, `verbatim_verification.csv` | the sha256 the file had **before** prose was stripped (`prose_strip_manifest.json`) |
| `excluded_cases.csv`, `source_provenance.csv`, `quality_control.json`, `candidate_sources.csv` | byte-for-byte |
| `cohort_primary81.jsonl`, `cohort_strict46.jsonl`, both manifests, `inclusion_audit.csv`, `frozen_primary81.jsonl`, `frozen_strict46.jsonl`, `truth_normalization_residuals.csv` | byte-for-byte |
| `cohort_selection.json`, `leakage_audit.json`, `provenance.json` | identical except generation timestamps and commit hashes |
| `case_validation.tsv`, `summary.md`; `hpo_validation.tsv`, `manual_review_queue.tsv` | byte-for-byte; the latter two against their pre-strip sha256 |

Full texts come from Europe PMC, falling back to NCBI PMC (E-utilities
`efetch`) where Europe PMC has none; that is where 12 of the curation's
copies came from. Where a fetched full text is not the frozen file, the
orchestrator also tries the other service and keeps the frozen-identical copy
if either has it. Sources the curation could not retrieve are set aside, so
the gate reads exactly the frozen file set. Every fetched file whose sha256
still differs from the frozen retrieval (`corpus_layout.json`) is reported;
a differing file is not itself a failure, because restoration and the gate
are checked downstream. On 2026-10-31, 46 files differed (14 re-rendered full
texts and 32 supplement archives) and every output above still matched.

`make verify` (`scripts/rebuild_natural_dataset.py`) runs 142 offline checks by
canonical identifier, including every field of every case, both frozen JSONL
files byte-for-byte, and the source-fidelity subset memberships.

## 9. Re-running extraction with an LLM

```sh
pip install '.[llm]'
export ANTHROPIC_API_KEY=...                 # or put it in .env (see .env.example)
make regenerate-literature                   # fetches the sources into work/
make extract PMCIDS="PMC10448386"            # or omit PMCIDS for all 87
```

`scripts/extract_phenotypes.py` sends each article (full text, table
rendering, supplements) with `prompts/extraction_v1.md` to the Anthropic API,
enforces the extraction JSON schema through structured output, caches every
response by `sha256(model, prompt, source)` so a re-run makes no calls, and
runs the anti-fabrication gate on the result. Output goes to
`work/extract_<timestamp>/`, never to `data/`. Without a key it exits with
status 2 before doing any work.

A new extraction is a **new cohort version**: a different model, or the same
model on a different day, will not reproduce the frozen records exactly.
Assemble it and compare it with the frozen 109 rather than substituting it.
