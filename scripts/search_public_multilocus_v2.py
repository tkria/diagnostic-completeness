#!/usr/bin/env python3
"""Systematic Europe PMC search for public multilocus/dual-diagnosis sources.

Queries the Europe PMC REST API (public, no auth) with a fixed phrase list,
deduplicates hits, and writes:
  data/public_multilocus_v2/search_raw/europepmc_<slug>.json  (raw API pages)
  data/public_multilocus_v2/search_hits.csv                   (deduplicated)

Deterministic given the API state on the retrieval date; the retrieval
timestamp is recorded in every raw file.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import pathlib
import re
import time
import urllib.parse
import urllib.request

BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
OUT = pathlib.Path("data/public_multilocus_v2")
RAW = OUT / "search_raw"

PHRASES = [
    "dual molecular diagnosis",
    "dual molecular diagnoses",
    "dual diagnosis rare disease",
    "multiple molecular diagnoses",
    "multilocus pathogenic variation",
    "multilocus genomic variation",
    "blended phenotype",
    "blended phenotypes",
    "two Mendelian disorders",
    "multiple Mendelian diagnoses",
    "double diagnosis exome",
    "multiple genetic diagnoses",
    "composite phenotype exome",
    "second molecular diagnosis",
    "coexisting Mendelian",
    "two molecular diagnoses",
]


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def fetch(query: str, page_size: int = 200, max_pages: int = 3):
    results = []
    cursor = "*"
    pages = []
    for _ in range(max_pages):
        params = {
            "query": query,
            "format": "json",
            "pageSize": str(page_size),
            "resultType": "lite",
            "cursorMark": cursor,
        }
        url = BASE + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"User-Agent": "multilocus-benchmark-curation/1.0"})
        data = None
        for attempt in range(5):
            try:
                with urllib.request.urlopen(req, timeout=90) as r:
                    data = json.load(r)
                break
            except Exception as e:  # noqa: BLE001 - retry any transient network error
                if attempt == 4:
                    raise
                time.sleep(3 * (attempt + 1))
        pages.append(data)
        hits = data.get("resultList", {}).get("result", [])
        results.extend(hits)
        nxt = data.get("nextCursorMark")
        if not nxt or nxt == cursor or not hits:
            break
        cursor = nxt
        time.sleep(0.4)
    return results, pages


def main() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    seen: dict[str, dict] = {}
    for phrase in PHRASES:
        query = f'"{phrase}" AND (SRC:MED OR SRC:PPR)'
        raw_path = RAW / f"europepmc_{slug(phrase)}.json"
        if raw_path.exists():
            cached = json.loads(raw_path.read_text())
            results = [h for p in cached["pages"] for h in p.get("resultList", {}).get("result", [])]
            print(f"{phrase!r}: {len(results)} hits (cached)")
        else:
            results, pages = fetch(query)
            raw_path.write_text(json.dumps({
                "retrieved_utc": now,
                "query": query,
                "n_results": len(results),
                "pages": pages,
            }, indent=1))
            print(f"{phrase!r}: {len(results)} hits")
        for h in results:
            key = h.get("id", "") + "|" + h.get("source", "")
            row = seen.setdefault(key, {
                "epmc_id": h.get("id", ""),
                "source": h.get("source", ""),
                "pmid": h.get("pmid", ""),
                "pmcid": h.get("pmcid", ""),
                "doi": h.get("doi", ""),
                "title": h.get("title", ""),
                "authors": h.get("authorString", ""),
                "journal": h.get("journalTitle", ""),
                "year": h.get("pubYear", ""),
                "is_open_access": h.get("isOpenAccess", ""),
                "matched_phrases": set(),
            })
            row["matched_phrases"].add(phrase)

    rows = sorted(seen.values(), key=lambda r: (-int(r["year"] or 0), r["title"]))
    with (OUT / "search_hits.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["epmc_id", "source", "pmid", "pmcid", "doi", "title", "authors",
                    "journal", "year", "is_open_access", "n_matched_phrases", "matched_phrases"])
        for r in rows:
            w.writerow([r["epmc_id"], r["source"], r["pmid"], r["pmcid"], r["doi"],
                        r["title"], r["authors"], r["journal"], r["year"], r["is_open_access"],
                        len(r["matched_phrases"]), "; ".join(sorted(r["matched_phrases"]))])
    print(f"deduplicated records: {len(rows)} -> {OUT/'search_hits.csv'}")


if __name__ == "__main__":
    main()
