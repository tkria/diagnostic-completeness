#!/usr/bin/env python3
"""Fetch abstracts for all search hits and apply a deterministic triage.

Reads  data/public_multilocus_v2/search_hits.csv
Writes data/public_multilocus_v2/search_raw/abstracts.jsonl (cache)
       data/public_multilocus_v2/screening_triage.csv

Triage is deterministic keyword matching on title+abstract; it marks records
for manual (human/agent) screening, it does not include/exclude cases.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import pathlib
import time
import urllib.parse
import urllib.request

OUT = pathlib.Path("data/public_multilocus_v2")
RAW = OUT / "search_raw"
CACHE = RAW / "abstracts.jsonl"
BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"

SIGNAL_TERMS = [
    "dual diagnos", "dual molecular", "multiple molecular diagnos",
    "multilocus", "multi-locus", "two molecular diagnos",
    "second molecular diagnos", "blended phenotype", "double diagnos",
    "two mendelian", "multiple mendelian", "multiple genetic diagnos",
    "coexistence", "co-existence", "co-occurrence", "cooccurrence",
    "dual genetic", "two genetic diagnos", "two concomitant",
    "concomitant", "coincidental", "composite phenotype",
]


def get(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "multilocus-benchmark-curation/1.0"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.load(r)
        except Exception:
            if attempt == 4:
                raise
            time.sleep(3 * (attempt + 1))


def main() -> None:
    rows = list(csv.DictReader((OUT / "search_hits.csv").open()))
    cached: dict[str, dict] = {}
    if CACHE.exists():
        for line in CACHE.open():
            d = json.loads(line)
            cached[d["key"]] = d

    now = dt.datetime.now(dt.timezone.utc).isoformat()
    with CACHE.open("a") as cf:
        batch: list[dict] = []

        def flush(batch: list[dict]) -> None:
            if not batch:
                return
            clauses = []
            for r in batch:
                src = r["source"]
                clauses.append(f'(EXT_ID:"{r["epmc_id"]}" AND SRC:{src})')
            q = " OR ".join(clauses)
            params = {"query": q, "format": "json", "pageSize": "100", "resultType": "core"}
            data = get(BASE + "?" + urllib.parse.urlencode(params))
            got = {h["id"] + "|" + h["source"]: h for h in data.get("resultList", {}).get("result", [])}
            for r in batch:
                key = r["epmc_id"] + "|" + r["source"]
                h = got.get(key, {})
                rec = {
                    "key": key,
                    "retrieved_utc": now,
                    "abstract": h.get("abstractText", ""),
                    "pub_types": (h.get("pubTypeList", {}) or {}).get("pubType", []),
                    "cited_by": h.get("citedByCount", 0),
                    "license": h.get("license", ""),
                    "has_suppl": h.get("hasSuppl", ""),
                    "in_epmc": h.get("inEPMC", ""),
                }
                cached[key] = rec
                cf.write(json.dumps(rec) + "\n")
            time.sleep(0.4)

        for r in rows:
            key = r["epmc_id"] + "|" + r["source"]
            if key in cached:
                continue
            batch.append(r)
            if len(batch) == 15:
                flush(batch)
                batch = []
                print(f"fetched {sum(1 for k in cached)} / {len(rows)}", flush=True)
        flush(batch)

    out_rows = []
    for r in rows:
        key = r["epmc_id"] + "|" + r["source"]
        rec = cached.get(key, {})
        text = (r["title"] + " " + rec.get("abstract", "")).lower()
        matched = [t for t in SIGNAL_TERMS if t in text]
        title_l = r["title"].lower()
        title_matched = [t for t in SIGNAL_TERMS if t in title_l]
        out_rows.append({
            **{k: r[k] for k in ("epmc_id", "source", "pmid", "pmcid", "doi", "title",
                                 "journal", "year", "is_open_access", "n_matched_phrases")},
            "pub_types": ";".join(rec.get("pub_types", [])),
            "cited_by": rec.get("cited_by", ""),
            "license": rec.get("license", ""),
            "has_suppl": rec.get("has_suppl", ""),
            "in_epmc": rec.get("in_epmc", ""),
            "title_abstract_signals": ";".join(matched),
            "n_signals": len(matched),
            "title_signals": ";".join(title_matched),
            "triage_bucket": (
                "high" if title_matched else
                "medium" if matched else
                "low"
            ),
        })

    out_rows.sort(key=lambda x: ({"high": 0, "medium": 1, "low": 2}[x["triage_bucket"]],
                                 -int(x["year"] or 0)))
    with (OUT / "screening_triage.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)
    n = {"high": 0, "medium": 0, "low": 0}
    for r in out_rows:
        n[r["triage_bucket"]] += 1
    print("triage buckets:", n)


if __name__ == "__main__":
    main()
