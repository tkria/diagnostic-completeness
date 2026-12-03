# diagnostic-completeness

## Objective

Code and frozen data to rebuild the two evaluation datasets of
**Finding One, Missing Another: Explanatory Completeness in Rare-Disease
Diagnosis** (Peres da Silva and Lassmann, AgenticLS Workshop, NeurIPS 2026;
[OpenReview](https://openreview.net/forum?id=ErJRzdb79k)). The paper asks
whether phenotype-driven and agentic diagnostic systems recover *every*
molecular diagnosis of patients who have more than one; these are the
benchmarks it releases:

| Dataset | What it is | Size |
|---|---|---|
| **Synthetic** `rbl370_dual185` | every RareBench-LIRICAL single-diagnosis case, paired into disjoint duals by a deterministic CP-SAT perfect matching; a dual's phenotype is the union of its members' HPO terms | 370 singles, 185 duals |
| **Literature** `public_multilocus_v2` → `public_multilocus_natural_eval_v1` | published patients with two or more independently established molecular diagnoses, curated from open-access papers | 109 released, 81 primary evaluation cohort (71 exact duals, 10 triples, 46 strict molecular subset) |

Plus the post-hoc source-fidelity validation of the 81 (62 CONFIRMED /
11 AMBIGUOUS / 8 UNSUPPORTED) and its sensitivity subsets (73, 62).

The 81 phenotype-matched Phenopacket Store controls the paper uses to measure
overdiagnosis are not part of this release: their selection depended on a
mapping file distributed under a non-commercial licence.

Start with [`docs/DATASET_CARD.md`](docs/DATASET_CARD.md). §4 explains the
109 / 81 / 62 / 46 distinction, which is the easiest thing to misread.

## Setup

CPython 3.12. The standard library is enough for everything except
re-solving the matching (`solver` extra) and re-running LLM extraction
(`llm` extra).

```sh
make test        # offline tests
make verify      # offline rebuild of every released cohort  -> DATASET_REPRODUCTION_PASS
```

Optional extras: `pip install '.[solver]'` (OR-Tools, to re-solve the
synthetic pairing) and `pip install '.[llm]'` (Anthropic SDK, for `make
extract`).

## Data

See [`docs/data.md`](docs/data.md) for sources, versions, retrieval dates and
redistribution terms, and [`docs/DATASET_CARD.md`](docs/DATASET_CARD.md) for
what each file contains.

| Path | Contents |
|---|---|
| `data/` | frozen datasets and curation records (CC BY 4.0) |
| `scripts/` | construction, regeneration, verification and extraction code (Apache-2.0) |
| `prompts/` | the extraction prompt and the original curation protocol |
| `tests/` | offline tests |
| `docs/` | dataset card and literature construction protocol |
| `tools/import_from_research_release.py` | how `data/` was derived from the private research freeze, kept for audit |
| `upstream.lock.json` | every external input, with URL and sha256 |

## Expected Output

```text
$ make test
Ran 49 tests ... OK
$ make verify
... 175 field-level checks, 0 failures ...
DATASET_REPRODUCTION_PASS
$ make sanitize-check
SANITIZE_CHECK_PASS
$ make regenerate-synthetic
SYNTHETIC_REGENERATION_PASS
$ make regenerate-literature
LITERATURE_REGENERATION_PASS
```

## Validation

| Command | Needs | What it does | Result on 2026-10-31 |
|---|---|---|---|
| `make verify` | nothing | rebuilds the 185 duals, the 81 / 46 / 71 / 10 cohorts, the truth join and the source-fidelity subsets from the frozen primitives, field by field, under an audit hook that blocks any network call | 175 checks, 0 failures |
| `make regenerate` | network; `pip install '.[solver]'` for the matching | downloads RareBench and HPO 2026-06-23 (sha256-pinned in `upstream.lock.json`) and the 87 open-access articles from Europe PMC, then re-runs every construction step and compares each output with the release | see below |
| `make extract` | `pip install '.[llm]'` and `ANTHROPIC_API_KEY` | re-runs LLM phenotype extraction with Claude on the fetched articles; produces a **new** cohort version in `work/`, never touching `data/` | — |

**Synthetic regeneration** (`make regenerate-synthetic`): the 370 source
cases rebuild byte-identically from RareBench and HPO; in the 67,692-pair
candidate pool every tier is identical and 3 scores differ by ~1e-12 (see
`scripts/build_synthetic_candidates.py`); the CP-SAT re-solve (about 4 min)
returns the same 185 pairs, and every frozen data file comes back
byte-identical.

**Literature regeneration** (`make regenerate-literature`): restores the
withheld phenotype prose from the fetched articles, re-runs the
anti-fabrication gate, the inclusion contract, the HPO mapping, the cohort
freeze, the truth join and the source-fidelity validation, and checks every
output against the release — byte-for-byte, or against the sha256 a file had
before its prose was stripped. See
[`docs/LITERATURE_COHORT_CONSTRUCTION.md`](docs/LITERATURE_COHORT_CONSTRUCTION.md) §8.

Two steps are **not** re-run, and the docs say so where it matters:

* **Phenotype extraction.** The original was LLM-assisted, by an agent session
  whose model and prompt hash were not recorded. The released extraction
  records are the input to regeneration. `make extract` re-implements the step
  against the Anthropic API from the same protocol, records model, prompt and
  source hashes, and runs the same verbatim gate — but a new extraction is a
  new cohort version, not a reproduction of the old one.
* **Disease normalization** of the 174 truths. The frozen, hash-pinned table
  is shipped as an input; the truth join that consumes it is regenerated.

The literature *search* (`scripts/search_public_multilocus_v2.py`,
`scripts/screen_public_multilocus_v2.py`) can be re-run, but Europe PMC is a
moving corpus: it will not return the same 636 records today.

## Bringing your own Claude key

Only `make extract` calls a model. Everything else is offline or plain HTTP
downloads.

```sh
pip install '.[llm]'
cp .env.example .env            # set ANTHROPIC_API_KEY (and optionally MLB_EXTRACT_MODEL)
set -a; . ./.env; set +a
make regenerate-literature      # fetches the 87 articles into work/
make extract ARGS=--dry-run     # what would be sent, no key needed
make extract PMCIDS="PMC10448386"
```

The key is read only from `ANTHROPIC_API_KEY`. Without it, `make extract` exits
with status 2 before writing anything. The default model is
`claude-sonnet-5-5`. Responses are cached under `work/llm_cache/` by
`sha256(model, prompt, source)`, so a re-run with the same inputs makes no
calls. Output is validated by the API against the extraction JSON schema
and then by the verbatim gate.

## No publisher prose is redistributed

Phenotype descriptions in the literature records are replaced by a pointer
encoding: punctuation, plus a pointer per word into the paragraph of the
open-access source it comes from. `scripts/rehydrate_prose.py` rebuilds the
text on your machine from the article you fetch, checked against the
original's sha256. All 172 patient texts restore exactly, including from
articles that Europe PMC has re-rendered since the curation. Restored text lives in `work/` (gitignored) and stays
subject to each article's licence. `make sanitize-check` fails if prose,
credentials or machine paths appear in the tree.

## Current Limitations

* The original phenotype extraction was run by an LLM agent session whose
  model and prompt were not recorded; `make extract` produces a new cohort
  version rather than reproducing the frozen one.
* The disease-normalization table is shipped frozen; its builder relied on
  mapping files under a non-commercial licence and is not included.
* Choosing the 87 sources from the search hits was a manual/agent screening
  step, recorded as data (`source_selection.csv`) rather than code.
* Literature regeneration depends on Europe PMC and NCBI PMC continuing to
  serve the open-access articles; it tolerates re-rendered articles but not
  withdrawn ones.
* `make extract` is tested offline (mocked API); its output on a live run
  depends on the model version used.
* The 81 matched Phenopacket Store controls used in the paper are not
  included.

## Feedback Requested

Please open an issue for:

* corrections to an individual literature record, citing the case ID and the
  source passage;
* a regeneration failure, for example an article that Europe PMC or NCBI PMC
  no longer serves.

## Citation

Please cite the paper ([`CITATION.cff`](CITATION.cff)):

> Rafael Peres da Silva and Timo Lassmann. Finding One, Missing Another:
> Explanatory Completeness in Rare-Disease Diagnosis. Agentic AI for
> Biological Discovery (AgenticLS) Workshop, NeurIPS 2026.
> https://openreview.net/forum?id=ErJRzdb79k

and the original publications of any literature-derived patients you use.

## Licence

Code: Apache-2.0 ([`LICENSE`](LICENSE)). Data and documentation: CC BY 4.0
([`LICENSE-DATA`](LICENSE-DATA)). Upstream sources and the short quotations
kept in curated diagnosis fields are covered in
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). Please also cite the
original publications of any literature-derived patients you use
([`CITATION.cff`](CITATION.cff)).
