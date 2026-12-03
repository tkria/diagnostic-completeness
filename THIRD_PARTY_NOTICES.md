# Third-party notices

This repository's own code is licensed under Apache-2.0 (`LICENSE`) and its
own data and documentation under CC BY 4.0 (`LICENSE-DATA`). The material
below belongs to others. It is either not redistributed at all (fetched by
the user from its source), or redistributed only as derived facts with
attribution.

## Upstream data read by the generators

| Source | Version | What this repository contains | Terms |
|---|---|---|---|
| RareBench (`chenxz/RareBench` on Hugging Face), `data/LIRICAL.jsonl` | archive sha256 `458ebbbd…ab3c`, retrieved 2026-08-27 | derived HPO profiles and OMIM truths of the 370 source cases, in `data/rarebench_lirical_dual100/` and `data/rbl370_dual185/`; the archive itself is fetched by `make fetch` | Apache-2.0 |
| Human Phenotype Ontology (`hp.json`, `hp.obo`) and disease annotations (`phenotype.hpoa`) | release 2026-06-23 | HPO term identifiers and labels, OMIM disease identifiers and names inside the derived records; the files themselves are fetched by `make fetch` | HPO terms of use, https://hpo.jax.org/license — cite the HPO and its release version |
| OMIM | via HPO annotations | disease identifiers and names only | identifiers are cited, no OMIM content is redistributed |
| Europe PMC open-access full texts and supplementary files | retrieved 2026-09-08 | **none of the text**. Bibliographic metadata (title, DOI, PMCID, authors, journal, year, stated licence), derived HPO annotations, curated diagnoses, sha256 digests and pointer encodings | each article's own licence, recorded per source in `data/public_multilocus_v2/source_provenance.csv` |

## Literature sources of the natural cohort

The 87 sources taken to extraction are listed, with DOI, PMCID, title and
stated licence, in `data/public_multilocus_v2/source_provenance.csv`, and the
47 that contribute released patients are cited in every patient record
(`source_pmcid`, `source_doi`, `source_title`). Please cite the original
publications when you use individual patients.

**Withheld prose.** Phenotype descriptions are not redistributed for any
source. `scripts/rehydrate_prose.py` restores them on your machine from the
open-access copies you fetch yourself; the restored text remains subject to
each article's licence and must not be redistributed with this dataset.

**Short quotations kept.** The curated diagnosis fields of each patient
(`label_verbatim`, `variant`, `zygosity_inheritance`, `pathogenicity_as_stated`)
and some curator notes (`eligibility_caveats`, `notes`, exclusion `caveats`)
quote the source's diagnostic statements, usually a phrase or a sentence,
with the source cited in the same record. They are kept because each
diagnosis must be checkable against the statement that establishes it. They
are quotations of the cited works, not part of this repository's CC BY 4.0
licence grant. If you redistribute this dataset in a context where such
quotation is not permitted, drop those fields; every derived field (HPO
terms, grades, tiers, identifiers) is independent of them.

## Software

| Package | Used for | Licence |
|---|---|---|
| OR-Tools 9.15.6755 (optional `solver` extra) | re-solving the CP-SAT pair matching | Apache-2.0 |
| Anthropic Python SDK (optional `llm` extra) | re-running phenotype extraction | MIT |

## Not used

No controlled-access data. DECIPHER records were not copied (their terms
require an agreement for bulk reuse). No code or data from the DeepRare
project is included.
