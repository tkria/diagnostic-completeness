# Data provenance

Every file under `data/` is pinned by `data/SHA256SUMS` and was produced by
`tools/import_from_research_release.py` from the private research release
`research-release-v1.0.0-rc2` (commit recorded in
`data/public_multilocus_v2/prose_strip_manifest.json`). Nothing under `data/`
is edited by hand.

## Sources

| Source | Version and retrieval | Pinned by | Used for | Redistributed here |
|---|---|---|---|---|
| RareBench, `chenxz/RareBench` on Hugging Face, `data/LIRICAL.jsonl` | retrieved 2026-08-27 | archive sha256 in `upstream.lock.json` | the 370 single-diagnosis source cases | derived HPO profiles and OMIM truths only (Apache-2.0) |
| Human Phenotype Ontology `hp.json`, `hp.obo`, `phenotype.hpoa` | release 2026-06-23 | sha256 in `upstream.lock.json` | eligibility, Resnik similarity, HPO mapping | term IDs and labels only |
| Europe PMC search API | queries run 2026-09-08 | `search_hits.csv` (636 records) | literature search and triage | bibliographic metadata only |
| Europe PMC full-text XML and supplementary files; NCBI PMC (E-utilities) where Europe PMC has none | retrieved 2026-09-08 | per-file sha256 in `data/public_multilocus_v2/corpus_layout.json` | phenotype extraction, verbatim gate, HPO mapping | **no text**: derived annotations, citations, hashes and pointer encodings |
| `all23` cohort (research repository) | frozen 2026-09-03 | `data/reference/all23_leakage_reference.jsonl` | deduplication and leakage audit | HPO profiles and identifiers of its 23 cases |
| Codex-V2 cohort (research repository) | created 2026-09-08 | `data/reference/codex_v2_dedup_keys.jsonl` | duplicate labelling | (DOI, published patient ID) keys of its 11 cases |

## Restrictions

* No controlled-access or identifiable data. The literature patients are
  published, de-identified case reports and cohort tables.
* Publisher prose is withheld for every source, whatever its licence; it is
  restored locally by `scripts/rehydrate_prose.py` into `work/`, which must
  never be committed.
* Short quotations remain in curated diagnosis fields; see
  `THIRD_PARTY_NOTICES.md`.

## Regenerating and checking

* `make verify` rebuilds every released cohort from these files offline.
* `make regenerate` re-downloads the upstream sources, checks them against
  the pins above, and rebuilds and compares every output.
* `python3 tools/import_from_research_release.py --release ... --corpus ...`
  re-derives `data/` from the private research release; it needs access to
  that release and to the research repository's local corpus.
