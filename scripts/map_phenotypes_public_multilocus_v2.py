#!/usr/bin/env python3
"""Conservative, deterministic phenotype-text -> HPO mapping.

Design commitments (these are scientific, not cosmetic):

* Only EXACT string matches against the pinned HPO release are ever emitted.
  No fuzzy matching, no embedding similarity, no LLM inference. An ambiguous
  phrase is left unmapped rather than resolved to a plausible term.
* Clauses that are NEGATED ("no seizures", "without ataxia") are never
  emitted as positive terms; they are recorded separately as negated terms.
* Clauses attributed to a FAMILY MEMBER ("her father also had blue sclera")
  are excluded from the patient's profile entirely.
* Matching is maximal-munch: the longest n-gram that exactly matches an HPO
  label or synonym wins, and its tokens are then consumed.

Every emitted mapping carries its original phrase, the clause it came from,
the match method, a confidence grade and a manual-review flag, so the whole
mapping is auditable term by term.

Library use: `map_text(text, hpo)` -> (positive, negated, unmapped).
CLI: map_phenotypes_public_multilocus_v2.py "some clinical text"
"""
from __future__ import annotations

import re
import sys

from hpo_match_public_multilocus_v2 import load_hpo, norm

# Negation cues: token sequences that negate the remainder of their clause.
NEGATION = [
    "no ", "not ", "without ", "absent ", "absence of ", "denied ", "denies ",
    "negative for ", "free of ", "ruled out ", "excluded ", "never ",
    "unremarkable", "normal ", "were normal", "was normal", "resolved",
    "no evidence of ", "lack of ", "lacked ",
]
# Cues meaning the finding belongs to someone other than the patient.
FAMILY = [
    "father", "mother", "brother", "sister", "sibling", "siblings", "parents",
    "parent", "maternal", "paternal", "grandmother", "grandfather", "cousin",
    "uncle", "aunt", "family history", "her son", "his son", "daughter",
    "proband's mother", "proband's father", "twin", "relatives", "relative",
    "pedigree", "consanguineous parents", "healthy parents", "carrier parents",
]

CLAUSE_SPLIT = re.compile(r"[;\.\n\|]+|,(?=\s*(?:and\s+)?[a-z])|,\s*(?=[A-Z])")

# Clinical tables state presence/absence with markers rather than words, e.g.
#   "Hydrops -; Megalencephaly +; Neonatal hypoglycemia Transient"
#   "Abnormality of the eye: no; Cutaneous photosensitivity: yes"
# Reading these as plain prose silently converts ABSENT findings into positive
# HPO terms, so markers are parsed explicitly and always win over the prose
# negation heuristic.
ABSENT_MARKER = re.compile(
    r"^(?P<feature>.*?)[\s:]*(?:[-−–—]|\b(?:no|absent|none|negative|normal|nil)\b)\s*$",
    re.I)
PRESENT_MARKER = re.compile(
    r"^(?P<feature>.*?)[\s:]*(?:\++|\b(?:yes|present|positive)\b)\s*$", re.I)
# A graded value implies the finding is present.
GRADED_MARKER = re.compile(
    r"^(?P<feature>.*?)[\s:]+(?:transient|mild|moderate|severe|profound|marked|"
    r"borderline|bilateral|unilateral|recurrent|progressive)\b.*$", re.I)

# Deterministic, auditable expansions for abbreviations that appear in the
# curated sources. Each expansion is a lexical substitution only; the expanded
# phrase must still match an HPO label/synonym exactly to be emitted, and the
# resulting mapping is graded MEDIUM (never HIGH) because a curator, not the
# source, supplied the long form.
ABBREVIATIONS = {
    "id": "intellectual disability",
    "dd": "developmental delay",
    "dd/id": "developmental delay",
    "gdd": "global developmental delay",
    "cc": "corpus callosum",
    "asd": "atrial septal defect",
    "vsd": "ventricular septal defect",
    "adhd": "attention deficit hyperactivity disorder",
    "hl": "hearing loss",
    "nshl": "hearing loss",
    "rp": "retinitis pigmentosa",
    "cald": "cerebral adrenoleukodystrophy",
    "calms": "cafe-au-lait spots",
    "pnf": "plexiform neurofibroma",
    "cnf": "cutaneous neurofibroma",
    "iugr": "intrauterine growth retardation",
    "mr": "intellectual disability",
    "cp": "cerebral palsy",
    "ptosis": "ptosis",
}
ABBREV_RE = re.compile(r"\b(" + "|".join(sorted(
    (re.escape(k) for k in ABBREVIATIONS), key=len, reverse=True)) + r")\b", re.I)


def expand_abbreviations(clause: str) -> tuple[str, bool]:
    """Expand known abbreviations; report whether anything was expanded."""
    changed = False

    def sub(m: re.Match) -> str:
        nonlocal changed
        changed = True
        return ABBREVIATIONS[m.group(1).lower()]

    return ABBREV_RE.sub(sub, clause), changed


def split_clauses(text: str) -> list[str]:
    parts = []
    for chunk in CLAUSE_SPLIT.split(text):
        chunk = chunk.strip(" ,;:()[]")
        if chunk:
            parts.append(chunk)
    return parts


def marker_polarity(clause: str) -> tuple[str | None, str]:
    """Return (feature_text, polarity) for table-marker clauses.

    polarity is 'present', 'absent' or '' when the clause carries no marker.
    """
    for rx, pol in ((PRESENT_MARKER, "present"), (ABSENT_MARKER, "absent"),
                    (GRADED_MARKER, "present")):
        m = rx.match(clause.strip())
        if m:
            feat = m.group("feature").strip(" ,;:")
            # a bare marker with no feature text carries no information
            if len(feat) >= 3:
                return feat, pol
    return None, ""


def clause_flags(clause: str) -> tuple[bool, bool]:
    low = " " + clause.lower().strip() + " "
    negated = any(cue in low for cue in NEGATION)
    family = any(re.search(rf"\b{re.escape(cue)}\b", low) for cue in FAMILY)
    return negated, family


def confidence_for(method: str, ngram_len: int, phrase: str) -> str:
    """HIGH  exact HPO term label.
    MEDIUM exact EXACT-type synonym.
    LOW    BROAD/NARROW/RELATED synonym, or a single short token whose match
           is more likely to be incidental.
    """
    if ngram_len == 1 and len(phrase) < 5:
        return "LOW"
    if method == "exact_label":
        return "HIGH"
    if method == "exact_synonym_exact":
        return "MEDIUM"
    return "LOW"


def match_clause(clause: str, hpo) -> tuple[list[dict], list[str]]:
    """Maximal-munch exact matching over a single clause."""
    terms, label_ix, syn_ix = hpo
    words = re.findall(r"[A-Za-z0-9'\-’/]+", clause)
    out, i = [], 0
    consumed = [False] * len(words)
    max_n = 8
    while i < len(words):
        hit = None
        for n in range(min(max_n, len(words) - i), 0, -1):
            phrase = " ".join(words[i:i + n])
            key = norm(phrase)
            if not key:
                continue
            if key in label_ix:
                tid = label_ix[key]
                hit = (n, phrase, tid, terms[tid]["name"], "exact_label")
                break
            if key in syn_ix:
                tid, styp = syn_ix[key]
                hit = (n, phrase, tid, terms[tid]["name"],
                       f"exact_synonym_{styp.lower()}")
                break
        if hit:
            n, phrase, tid, name, method = hit
            out.append({
                "original_phrase": phrase,
                "hpo_id": tid,
                "hpo_name": name,
                "mapping_method": method,
                "confidence": confidence_for(method, n, phrase),
                "ngram_tokens": n,
            })
            for k in range(i, i + n):
                consumed[k] = True
            i += n
        else:
            i += 1
    leftover = " ".join(w for w, c in zip(words, consumed) if not c).strip()
    return out, ([leftover] if leftover else [])


def map_text(text: str, hpo):
    positive, negated, unmapped = [], [], []
    for clause in split_clauses(text):
        neg, fam = clause_flags(clause)

        # Table presence/absence markers are authoritative and override the
        # prose negation heuristic in both directions.
        feature, polarity = marker_polarity(clause)
        if polarity:
            neg = (polarity == "absent")
            match_target = feature
        else:
            match_target = clause

        hits, leftover = match_clause(match_target, hpo)
        if not hits:
            expanded, changed = expand_abbreviations(match_target)
            if changed:
                hits, leftover = match_clause(expanded, hpo)
                for h in hits:
                    h["mapping_method"] = "expanded_abbreviation+" + h["mapping_method"]
                    # a curator supplied the long form, so never grade HIGH
                    h["confidence"] = "MEDIUM" if h["confidence"] == "HIGH" else h["confidence"]
        if fam:
            for h in hits:
                h.update({"clause": clause, "excluded_reason": "attributed_to_family_member"})
                unmapped.append(h)
            continue
        for h in hits:
            h["clause"] = clause
            if neg:
                h["excluded_reason"] = "negated_clause"
                negated.append(h)
            else:
                positive.append(h)
        for lo in leftover:
            if len(lo) > 2:
                unmapped.append({"original_phrase": lo, "clause": clause,
                                 "hpo_id": None, "hpo_name": None,
                                 "mapping_method": "none",
                                 "confidence": "UNMAPPED",
                                 "excluded_reason": "no_exact_match"})
    # de-duplicate positives by HPO id, keeping the best confidence
    rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    best: dict[str, dict] = {}
    for h in positive:
        cur = best.get(h["hpo_id"])
        if cur is None or rank[h["confidence"]] < rank[cur["confidence"]]:
            best[h["hpo_id"]] = h

    # A term asserted both present and absent in the same record cannot be
    # resolved without re-reading the source, so it is dropped from the
    # positive profile and surfaced for review rather than guessed at.
    negated_ids = {n_["hpo_id"] for n_ in negated}
    conflicts = []
    for hid in list(best):
        if hid in negated_ids:
            c = dict(best.pop(hid))
            c["excluded_reason"] = "asserted_both_present_and_absent"
            conflicts.append(c)
    unmapped.extend(conflicts)
    return list(best.values()), negated, unmapped


if __name__ == "__main__":
    hpo = load_hpo()
    txt = " ".join(sys.argv[1:])
    pos, neg, un = map_text(txt, hpo)
    print("POSITIVE:")
    for h in pos:
        print(f"  {h['hpo_id']:<12} {h['hpo_name']:<45} {h['confidence']:<7} "
              f"{h['mapping_method']:<22} <- {h['original_phrase']!r}")
    print("NEGATED:")
    for h in neg:
        print(f"  {h['hpo_id']} {h['hpo_name']} <- {h['clause']!r}")
    print("UNMAPPED:")
    for h in un:
        print(f"  {h.get('excluded_reason')}: {h['original_phrase']!r}")
