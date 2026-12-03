#!/usr/bin/env python3
"""Live, key-gated phenotype extraction from case reports (Anthropic only).

WHAT THIS IS FOR
----------------
The frozen literature cohort was extracted by an agent session that followed
``prompts/CASE_PROTOCOL.original.md``; the model it ran on was not recorded.
This script turns that protocol into a reproducible, recorded procedure: one
API call per article, a fixed system prompt (``prompts/extraction_v1.md``),
an API-enforced JSON schema matching the frozen extraction records, and a
provenance block on every output naming the model, the prompt hash and the
source hash.

It produces a NEW extraction, never a reproduction of the frozen one: a
different model, or the same model on another day, will not return the same
text.  Its output therefore goes to ``work/extract_<UTC timestamp>/`` and the
script refuses to write anywhere under ``data/``.  The frozen records stay
authoritative; compare against them, don't overwrite them.

KEY AND CACHE
-------------
``ANTHROPIC_API_KEY`` is required only if at least one article is not already
in the cache (``work/llm_cache/``).  Without a key and with any cache miss the
script exits with code 2 before reading further or writing anything.
``--dry-run`` never needs a key.

ANTI-FABRICATION GATE
---------------------
After extraction, every phenotype fragment is checked against the article
text by the repository's ``verify_extraction_verbatim.py`` logic, pointed at
the new output directory; its report is written next to the records.

Usage::

    export ANTHROPIC_API_KEY=...
    python3 scripts/extract_phenotypes.py --source-dir data/public_multilocus_v2 \\
        --pmcids PMC10418305 PMC10448386
    python3 scripts/extract_phenotypes.py --source-dir DIR --pmcids pmcids.txt --dry-run
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import llm_client  # noqa: E402  (stdlib-only at import time)

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "data"
PROMPT_FILE = REPO / "prompts" / "extraction_v1.md"
SOURCE_SELECTION = DATA / "public_multilocus_v2" / "source_selection.csv"

VERDICTS = ["has_usable_patients", "no_multilocus_patients", "second_dx_not_confirmed",
            "no_patient_level_phenotype", "not_relevant"]
TEXT_SUFFIXES = (".txt", ".csv", ".tsv", ".htm", ".html", ".xml")
OFFICE_SUFFIXES = (".docx", ".xlsx", ".pptx")


def _object(properties: dict) -> dict:
    """Structured outputs need every property required and no extras."""
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


_STR = {"type": "string"}
_STR_LIST = {"type": "array", "items": _STR}

# The shape of the frozen data/public_multilocus_v2/extraction/<PMCID>.json
# records.  Fields the original agent wrote only sometimes (explicit HPO IDs,
# within-source exclusions) are always present here, empty when absent; the
# two ad-hoc fields some agent records carry (case_summary,
# prior_genetic_testing_verbatim) are not part of the protocol and are omitted.
DIAGNOSIS_SCHEMA = _object({
    "label_verbatim": _STR, "gene": _STR, "variant": _STR, "zygosity_inheritance": _STR,
    "pathogenicity_as_stated": _STR, "phenotype_relevant": _STR,
})
PATIENT_SCHEMA = _object({
    "patient_id_as_published": _STR,
    "location": _STR,
    "diagnoses": {"type": "array", "items": DIAGNOSIS_SCHEMA},
    "phenotype_text_verbatim": _STR,
    "phenotype_text_locations": _STR_LIST,
    "eligibility_concerns": _STR_LIST,
    "explicit_hpo_ids": _STR_LIST,
    "explicit_hpo_ids_location": _STR,
})
EXTRACTION_SCHEMA = _object({
    "pmcid": _STR, "title": _STR, "doi": _STR, "license_as_stated": _STR,
    "verdict": {"type": "string", "enum": VERDICTS},
    "notes": _STR,
    "patients": {"type": "array", "items": PATIENT_SCHEMA},
    "excluded_within_source": {"type": "array", "items": _object(
        {"patient_id_as_published": _STR, "reason": _STR})},
})


def load_prompt() -> tuple[str, str]:
    """(system prompt, sha256 of the prompt file + schema).

    The file's header above the first ``---`` line documents the prompt and is
    not sent.  The schema is hashed with the prompt because it is part of the
    instruction the model receives.
    """
    raw = PROMPT_FILE.read_text(encoding="utf-8")
    _, _, system = raw.partition("\n---\n")
    digest = llm_client.sha256_text(raw + "\n" + json.dumps(EXTRACTION_SCHEMA, sort_keys=True))
    return system.strip(), digest


def _verifier():
    sys.path.insert(0, str(REPO / "scripts"))
    import verify_extraction_verbatim  # noqa: PLC0415
    return verify_extraction_verbatim


def xml_to_text(xml: str) -> str:
    """Readable text from JATS XML: keep paragraph and table-cell boundaries."""
    text = re.sub(r"<(?:/p|/title|/sec|/tr|/caption|/label|br\s*/?)>", "\n", xml)
    text = re.sub(r"</t[dh]>", " | ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def source_layout(source_dir: Path) -> dict[str, Path]:
    """Accept either a flat directory of <PMCID>.xml files or the
    public_multilocus_v2 layout (fulltext/, tables_txt/, supplements_x/)."""
    fulltext = source_dir / "fulltext" if (source_dir / "fulltext").is_dir() else source_dir
    return {"fulltext": fulltext, "tables": source_dir / "tables_txt",
            "supplements_x": source_dir / "supplements_x", "supplements": source_dir / "supplements"}


def build_source_text(pmcid: str, source_dir: Path) -> str:
    layout = source_layout(source_dir)
    article = layout["fulltext"] / f"{pmcid}.xml"
    if not article.exists():
        raise FileNotFoundError(f"no full text for {pmcid} at {article}")
    blocks = [f"<article pmcid=\"{pmcid}\">\n{xml_to_text(article.read_text(errors='replace'))}\n</article>"]
    tables = layout["tables"] / f"{pmcid}_tables.txt"
    if tables.exists():
        blocks.append(f"<tables>\n{tables.read_text(errors='replace')}\n</tables>")
    supplement_dir = layout["supplements_x"] / pmcid
    if supplement_dir.is_dir():
        for path in sorted(p for p in supplement_dir.rglob("*") if p.is_file()):
            suffix = path.suffix.lower()
            if suffix in TEXT_SUFFIXES:
                body = path.read_text(errors="replace")
            elif suffix in OFFICE_SUFFIXES:
                body = re.sub(r"<[^>]+>", " ", _verifier()._docx_text(path.read_bytes()))
            else:
                continue
            name = path.relative_to(supplement_dir).as_posix()
            blocks.append(f"<supplement file=\"{name}\">\n{body}\n</supplement>")
    return "\n\n".join(blocks)


def read_pmcids(values: list[str] | None) -> list[str]:
    if not values:
        if not SOURCE_SELECTION.exists():
            raise SystemExit("--pmcids is required (no data/public_multilocus_v2/source_selection.csv)")
        with SOURCE_SELECTION.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        column = "pmcid" if rows and "pmcid" in rows[0] else next(iter(rows[0]))
        return sorted({row[column].strip() for row in rows if row[column].strip()})
    pmcids: list[str] = []
    for value in values:
        path = Path(value)
        if path.is_file():
            pmcids += [line.split(",")[0].strip() for line in path.read_text().splitlines()
                       if line.strip().upper().startswith("PMC")]
        else:
            pmcids.append(value.strip())
    return list(dict.fromkeys(pmcids))


def refuse_data_path(path: Path, label: str) -> Path:
    resolved = path.resolve()
    if resolved == DATA.resolve() or DATA.resolve() in resolved.parents:
        raise SystemExit(f"refusing to write {label} under data/ ({resolved}): "
                         "the frozen release is never overwritten by a live extraction")
    return resolved


def run_verbatim_gate(out_dir: Path, source_dir: Path, pmcids: list[str]) -> tuple[int, str]:
    """Run the repository's verbatim checker against the new records by
    pointing its module-level paths at them; never edits the frozen report."""
    verifier = _verifier()
    layout = source_layout(source_dir)
    patched = {"EXTRACT": out_dir, "FULLTEXT": layout["fulltext"], "TABLES": layout["tables"],
               "SUPPL_X": layout["supplements_x"], "SUPPL": layout["supplements"],
               "OUT": out_dir / "verbatim_verification.csv"}
    missing = [name for name in patched if not hasattr(verifier, name)]
    if missing:
        return -1, ("verify_extraction_verbatim.py no longer exposes " + ", ".join(missing)
                    + f"; run it by hand against {out_dir}")
    saved = {name: getattr(verifier, name) for name in patched}
    argv = sys.argv
    buffer = io.StringIO()
    try:
        for name, value in patched.items():
            setattr(verifier, name, value)
        sys.argv = ["verify_extraction_verbatim.py", *pmcids]
        with contextlib.redirect_stdout(buffer):
            status = verifier.main()
    finally:
        for name, value in saved.items():
            setattr(verifier, name, value)
        sys.argv = argv
    return status, buffer.getvalue()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source-dir", type=Path, required=True,
                        help="directory with <PMCID>.xml (or fulltext/, tables_txt/, supplements_x/)")
    parser.add_argument("--pmcids", nargs="*",
                        help="PMCIDs or a file listing them; default: source_selection.csv")
    parser.add_argument("--out", type=Path, help="default: work/extract_<UTC timestamp>/")
    parser.add_argument("--cache-dir", type=Path, default=llm_client.DEFAULT_CACHE_DIR)
    parser.add_argument("--model", help=f"default: ${llm_client.ENV_MODEL} or {llm_client.DEFAULT_MODEL}")
    parser.add_argument("--max-tokens", type=int, default=llm_client.DEFAULT_MAX_TOKENS)
    parser.add_argument("--no-fallback", action="store_true",
                        help="disable the server-side refusal fallback to another model")
    parser.add_argument("--dry-run", action="store_true", help="show what would be called; no key needed")
    args = parser.parse_args(argv)

    model = llm_client.resolve_model(args.model)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = refuse_data_path(args.out or REPO / "work" / f"extract_{stamp}", "--out")
    cache_dir = refuse_data_path(args.cache_dir, "--cache-dir")
    system, prompt_sha = load_prompt()
    pmcids = read_pmcids(args.pmcids)

    # Plan every call before making any, so a missing key fails before any output.
    plan = []
    for pmcid in pmcids:
        source = build_source_text(pmcid, args.source_dir)
        source_sha = llm_client.sha256_text(source)
        key = llm_client.cache_key(model, prompt_sha, source_sha)
        plan.append({"pmcid": pmcid, "source": source, "source_sha256": source_sha, "cache_key": key,
                     "cached": (cache_dir / f"{key}.json").exists()})
    if args.dry_run:
        print(json.dumps({"model": model, "prompt_file": PROMPT_FILE.relative_to(REPO).as_posix(),
                          "prompt_sha256": prompt_sha, "out": str(out_dir),
                          "calls": [{k: v for k, v in item.items() if k != "source"}
                                    | {"source_chars": len(item["source"])} for item in plan]}, indent=2))
        return 0
    if any(not item["cached"] for item in plan):
        try:
            llm_client.require_key()
        except llm_client.MissingKeyError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2

    out_dir.mkdir(parents=True, exist_ok=False)
    client = llm_client.ExtractionClient(model, cache_dir=cache_dir, run_log=out_dir / "run_log.jsonl",
                                         max_tokens=args.max_tokens, fallback=not args.no_fallback)
    summary = {"model": model, "prompt_sha256": prompt_sha, "ok": [], "failed": {}, "cache_hits": 0}
    for item in plan:
        try:
            output, meta = client.call(system=system, user=item["source"], schema=EXTRACTION_SCHEMA,
                                       key=item["cache_key"])
        except llm_client.ExtractionError as error:
            summary["failed"][item["pmcid"]] = str(error)
            continue
        summary["cache_hits"] += meta["cache"] == "hit"
        output["extraction_provenance"] = {
            "model": meta.get("requested_model", model),
            "served_by_model": meta.get("served_by_model"),
            "prompt_file": PROMPT_FILE.relative_to(REPO).as_posix(),
            "prompt_sha256": prompt_sha,
            "source_sha256": item["source_sha256"],
            "cache_key": item["cache_key"],
            "utc": meta.get("utc"),
        }
        (out_dir / f"{item['pmcid']}.json").write_text(
            json.dumps(output, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        summary["ok"].append(item["pmcid"])

    if summary["ok"]:
        status, report = run_verbatim_gate(out_dir, args.source_dir, summary["ok"])
        summary["verbatim_gate"] = {"exit_status": status, "report": out_dir / "verbatim_verification.csv"}
        print(report.rstrip())
    summary_path = out_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, default=str))
    return 1 if summary["failed"] or summary.get("verbatim_gate", {}).get("exit_status") else 0


if __name__ == "__main__":
    raise SystemExit(main())
