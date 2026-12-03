# Agent instructions

## Project purpose

> Release the code and frozen data that regenerate the synthetic and literature-derived multilocus rare-disease benchmarks of 'Finding One, Missing Another' (AgenticLS, NeurIPS 2026).

Owner: Rafael Peres da Silva. Stage: collaborative. Public release: v1.0.0.

Intended users: researchers who want to evaluate rare-disease diagnostic
methods on patients with more than one molecular diagnosis, using the frozen
benchmarks or regenerating them. Non-goals: the evaluation results and
inference runs of the paper (they live in the private research repository),
and the 81 Phenopacket Store controls.

## Scientific constraints

- Do not invent assumptions, labels, thresholds, metrics, dataset splits, or expected results.
- Ask for clarification or mark unresolved scientific decisions explicitly.
- Do not silently change filters, exclusions, splits, prompts, models, reference versions, evaluation procedures, or interpretation rules.
- Preserve links between results, code versions, configuration, and data provenance.
- Treat passing tests as necessary evidence, not proof that the scientific design is correct.

## Development workflow

Before implementing a change: state the intended behaviour, identify the scientific assumptions and invariants involved, define acceptance criteria and at least one failure case, and make the smallest reasonable change.

After implementing a change: inspect the complete diff, run the relevant tests or checks, inspect representative outputs, update documentation and provenance when behaviour changes, and commit a meaningful working checkpoint.

## Privacy and security

- Never commit credentials, tokens, private keys, identifying information, or restricted raw data.
- Use `.env.example` for variable names and placeholders only.
- Do not send restricted data to unapproved models, services, tools, or providers.
- Request human approval before expensive, destructive, modifying, or consequential operations.

### Repository-specific rules

- Never write to `data/` by hand. It is produced only by
  `tools/import_from_research_release.py`, and `data/SHA256SUMS` pins it.
- Never commit anything under `work/` or `upstream/`: they hold publisher
  full texts, restored phenotype prose and downloads that are not
  redistributable. `make sanitize-check` must pass before every commit.
- The frozen cohorts are not edited to fix discrepancies; a corrected cohort
  is a new version with its own documentation.
- `make extract` calls the Anthropic API with the user's own key; never run it
  without the user asking.

## Commands

- Install: pip install .
- Framework check: `python scripts/framework_check.py`
- Test: `make test`
- Offline rebuild of every released cohort: `make verify`
- Release gate (tests, rebuild, sanitize check): `make all`
- Regenerate from upstream sources (network; `pip install '.[solver]'`): `make regenerate`
- LLM re-extraction (needs `ANTHROPIC_API_KEY`, `pip install '.[llm]'`): `make extract`

## Definition of done

A scoped task is complete only when the requested behaviour is implemented, the relevant tests or validation checks pass, representative outputs have been inspected, documentation and provenance are updated where needed, no secrets or restricted data were introduced, and the complete AI-generated diff has been reviewed by a researcher.
