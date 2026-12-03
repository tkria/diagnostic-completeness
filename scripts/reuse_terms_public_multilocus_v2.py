#!/usr/bin/env python3
"""Reuse / redistribution classification for curated sources.

The dataset mixes fully open sources with PMC author manuscripts and
publisher-restricted records, so what may be redistributed differs per
source. Three classes are used:

  OPEN_REDISTRIBUTABLE  an explicit open licence (CC BY / CC BY-NC /
                        CC BY-NC-ND / CC0 / public domain). Verbatim
                        phenotype prose may be redistributed with
                        attribution, and so may derived HPO annotations.

  DERIVED_ONLY          licence absent, unclear, or all-rights-reserved
                        (typically a PMC author manuscript). Derived HPO
                        annotations are factual observations and are
                        redistributed; the source prose is WITHHELD and
                        replaced by a digest, a length and a pointer, so the
                        record can be reconstructed from the source by anyone
                        with lawful access.

  POINTER_ONLY          the full text itself could not be retrieved (e.g. the
                        publisher blocks PMC bulk download). Only source
                        pointers are distributed.

Only OPEN_REDISTRIBUTABLE sources carry verbatim prose into the release.
"""
from __future__ import annotations

import hashlib
import re

OPEN_PATTERNS = [
    r"creativecommons\.org/licenses",
    r"creativecommons\.org/publicdomain",
    r"\bcc[\s-]?by\b", r"\bcc0\b", r"public domain",
    r"creative commons attribution",
]
UNCERTAIN_PATTERNS = [
    r"license not explicitly stated", r"\buncertain\b", r"author manuscript",
    r"not explicitly", r"all rights reserved", r"^$",
]
BLOCKED_PATTERNS = [
    r"does not allow", r"publisher.{0,20}block", r"could not be retrieved",
    r"not stored locally",
]

OPEN_RE = re.compile("|".join(OPEN_PATTERNS), re.I)
UNCERTAIN_RE = re.compile("|".join(UNCERTAIN_PATTERNS), re.I)
BLOCKED_RE = re.compile("|".join(BLOCKED_PATTERNS), re.I)


NC_RE = re.compile(r"\bnc\b|noncommercial|non-commercial|licenses/by-nc", re.I)
ND_RE = re.compile(r"\bnd\b|noderiv|no-deriv|licenses/by[a-z-]*-nd", re.I)


def restrictions(license_text: str | None) -> list[str]:
    """Named restrictions carried by an otherwise open licence."""
    t = (license_text or "")
    out = []
    if NC_RE.search(t):
        out.append("NonCommercial")
    if ND_RE.search(t):
        out.append("NoDerivatives")
    return out


def classify(license_text: str | None) -> tuple[str, str]:
    """Return (reuse_class, rationale).

    Note the asymmetry of CC BY-NC-ND, which two sources here carry: it
    permits redistributing the material verbatim (with attribution,
    non-commercially) but restricts distributing ADAPTED material. That is
    the opposite of the author-manuscript case, where the prose is the
    problem. Derived HPO annotations are treated as factual observations
    rather than adaptations of the text, and the restriction is recorded on
    the source row so a reviewer can check that reading.
    """
    t = (license_text or "").strip()
    if not t:
        return "DERIVED_ONLY", "no licence statement recorded for the source"
    if BLOCKED_RE.search(t):
        return "POINTER_ONLY", "source full text is not retrievable for redistribution"
    if OPEN_RE.search(t):
        rs = restrictions(t)
        if rs:
            return ("OPEN_WITH_RESTRICTIONS",
                    "open licence carrying " + "+".join(rs) +
                    "; verbatim quotation permitted with attribution, derived HPO "
                    "annotations released as factual observations")
        return "OPEN_REDISTRIBUTABLE", "explicit open licence in the source record"
    if UNCERTAIN_RE.search(t):
        return "DERIVED_ONLY", "licence absent or unclear; prose withheld, derived annotations kept"
    return "DERIVED_ONLY", "licence text present but not recognised as an open licence"


def withhold(text: str) -> dict:
    """Replacement payload for prose that must not be redistributed."""
    return {
        "withheld": True,
        "reason": "source licence does not clearly permit redistribution of the prose",
        "sha256": hashlib.sha256((text or "").encode("utf-8")).hexdigest(),
        "char_length": len(text or ""),
    }


if __name__ == "__main__":
    import sys
    for arg in sys.argv[1:]:
        print(arg, "->", classify(arg))
