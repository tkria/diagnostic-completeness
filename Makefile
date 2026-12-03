# Reproduction entry points.
#
# PYTHON defaults to a bare interpreter: `verify` and `test` use only the
# standard library.  `regenerate` needs network access, and the CP-SAT step
# needs the `solver` extra (pip install '.[solver]').  `extract` needs the
# `llm` extra and ANTHROPIC_API_KEY.
PYTHON ?= python3

.PHONY: all verify test fetch regenerate regenerate-synthetic regenerate-literature extract sanitize-check clean

## Offline: rebuild every released cohort from its frozen primitives and
## compare field by field.  No network, no API key, no model inference.
verify:
	$(PYTHON) scripts/validate_dataset_reproduction.py

## Unit and invariant tests (offline, no key).
test:
	$(PYTHON) -m unittest discover -s tests

## Download the pinned upstream inputs (RareBench, HPO 2026-06-23) into upstream/.
fetch:
	$(PYTHON) scripts/fetch_upstream.py

## Rebuild both cohorts from upstream sources and compare with the release.
regenerate: regenerate-synthetic regenerate-literature

regenerate-synthetic: fetch
	rm -rf work/synthetic
	$(PYTHON) scripts/regenerate_synthetic.py

regenerate-literature: fetch
	$(PYTHON) scripts/regenerate_literature.py

## Re-run LLM phenotype extraction (Anthropic API; needs ANTHROPIC_API_KEY).
## Writes to work/extract_<timestamp>/ and never touches data/.  Pass
## PMCIDS="PMC... PMC..." to limit it, or ARGS=--dry-run to see the plan.
extract:
	$(PYTHON) scripts/extract_phenotypes.py --source-dir work/literature/data/public_multilocus_v2 \
		$(if $(PMCIDS),--pmcids $(PMCIDS)) $(ARGS)

## Fail if a machine path, credential or withheld prose has crept in.
sanitize-check:
	$(PYTHON) scripts/sanitize_release.py --check

all: test verify sanitize-check

clean:
	rm -rf work
