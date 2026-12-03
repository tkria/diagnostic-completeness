#!/usr/bin/env python3
"""Deterministic HPO matcher for public multilocus v2 curation.

Loads the pinned hp.obo (data/raw/rescue/hp.obo, release 2026-06-23) and
provides exact-label / exact-synonym lookup (case-insensitive, punctuation
normalized). Used two ways:
  - as a library by the curation assembly script;
  - CLI: `hpo_match_public_multilocus_v2.py "phrase1" "phrase2" ...` prints
    match results.

Matching methods reported:
  exact_label    : phrase == term name
  exact_synonym  : phrase == a synonym string
  none           : no deterministic match (manual mapping required)
Obsolete terms are excluded from matching but kept for ID validation.
"""
from __future__ import annotations

import pathlib
import re
import sys

OBO = pathlib.Path("data/raw/rescue/hp.obo")


def norm(s: str) -> str:
    s = s.lower().strip()
    s = s.replace("’", "'").replace("–", "-").replace("—", "-")
    s = re.sub(r"[\s_]+", " ", s)
    s = re.sub(r"\s*-\s*", "-", s)
    return s


PHENOTYPIC_ABNORMALITY = "HP:0000118"


def load_hpo(restrict_to_phenotypic_abnormality: bool = True):
    """Parse the pinned hp.obo.

    Only terms in the 'Phenotypic abnormality' (HP:0000118) subtree are
    indexed for matching by default. The other top-level branches
    (Clinical modifier, Mode of inheritance, Frequency, Past medical
    history, Blood group) are not patient phenotypes and matching them
    produces spurious hits such as HP:0012834 'Right' from 'right tibia
    fracture'.
    """
    terms = {}          # id -> {name, synonyms, obsolete, replaced_by, parents}
    label_ix = {}       # norm(name) -> id
    syn_ix = {}         # norm(synonym) -> (id, synonym_type)
    cur = None
    for line in OBO.read_text().splitlines():
        line = line.strip()
        if line == "[Term]":
            cur = {"id": None, "name": None, "synonyms": [], "obsolete": False,
                   "replaced_by": None, "parents": []}
        elif line.startswith("[") and line != "[Term]":
            cur = None
        elif cur is not None:
            if line.startswith("id: HP:"):
                cur["id"] = line[4:].strip()
                terms[cur["id"]] = cur
            elif line.startswith("name: "):
                cur["name"] = line[6:].strip()
            elif line.startswith("synonym: "):
                m = re.match(r'synonym: "(.*)" (EXACT|BROAD|NARROW|RELATED)', line)
                if m:
                    cur["synonyms"].append((m.group(1), m.group(2)))
            elif line.startswith("is_a: HP:"):
                cur["parents"].append(line[6:].split("!")[0].strip())
            elif line == "is_obsolete: true":
                cur["obsolete"] = True
            elif line.startswith("replaced_by: "):
                cur["replaced_by"] = line[13:].strip()

    # descendants of HP:0000118, computed by forward closure over is_a
    children: dict[str, list[str]] = {}
    for tid, t in terms.items():
        for p in t["parents"]:
            children.setdefault(p, []).append(tid)
    allowed: set[str] = set()
    stack = [PHENOTYPIC_ABNORMALITY]
    while stack:
        cur_id = stack.pop()
        if cur_id in allowed:
            continue
        allowed.add(cur_id)
        stack.extend(children.get(cur_id, []))
    for tid, t in terms.items():
        t["in_phenotypic_abnormality"] = tid in allowed

    for tid, t in terms.items():
        if t["obsolete"] or not t["name"]:
            continue
        if restrict_to_phenotypic_abnormality and tid not in allowed:
            continue
        label_ix.setdefault(norm(t["name"]), tid)
        for s, styp in t["synonyms"]:
            syn_ix.setdefault(norm(s), (tid, styp))
    return terms, label_ix, syn_ix


def match(phrase: str, terms, label_ix, syn_ix):
    n = norm(phrase)
    if n in label_ix:
        tid = label_ix[n]
        return {"hpo_id": tid, "hpo_name": terms[tid]["name"], "method": "exact_label"}
    if n in syn_ix:
        tid, styp = syn_ix[n]
        return {"hpo_id": tid, "hpo_name": terms[tid]["name"],
                "method": f"exact_synonym_{styp.lower()}"}
    return {"hpo_id": None, "hpo_name": None, "method": "none"}


def validate(hpo_id: str, expected_name: str, terms) -> str:
    """Deterministically validate a proposed (id, name) pair; returns status."""
    t = terms.get(hpo_id)
    if t is None:
        return "invalid_id"
    if t["obsolete"]:
        return f"obsolete(replaced_by={t['replaced_by']})"
    if norm(t["name"]) == norm(expected_name):
        return "ok"
    for s, _ in t["synonyms"]:
        if norm(s) == norm(expected_name):
            return "ok_synonym_name"
    return f"name_mismatch(actual={t['name']!r})"


if __name__ == "__main__":
    terms, label_ix, syn_ix = load_hpo()
    print(f"# loaded {len(terms)} terms "
          f"({sum(1 for t in terms.values() if not t['obsolete'])} active)")
    for phrase in sys.argv[1:]:
        r = match(phrase, terms, label_ix, syn_ix)
        print(f"{phrase!r}\t{r['hpo_id']}\t{r['hpo_name']}\t{r['method']}")
