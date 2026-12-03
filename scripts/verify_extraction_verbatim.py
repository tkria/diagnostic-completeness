#!/usr/bin/env python3
"""Deterministically verify that every extracted 'verbatim' phenotype fragment
really occurs in its source material.

The phenotype extraction step is LLM-assisted, so this script is the
anti-fabrication gate: a fragment whose content cannot be located in the
source must not enter the released dataset.

The source corpus for a PMCID is the union of
  * the main full-text XML,
  * the pre-dumped table rendering (tables_txt/),
  * every extracted supplementary file (supplements_x/): docx, xlsx, csv,
    txt, htm(l), xml and the extractable text of PDFs.

Two verdicts count as acceptable, and they are NOT the same thing:

  PASS_CONTIGUOUS  the fragment appears as one contiguous normalized string
                   -> genuinely verbatim prose.
  PASS_TOKENS      the fragment is a table-derived reconstruction: it is not
                   contiguous, but >= TOKEN_THRESHOLD of its content tokens
                   (alphanumeric tokens of >= 4 chars, plus every number)
                   are present in the source. Faithful in content, but
                   re-formatted, so it must be released as table-derived
                   rather than as quoted prose.

  FAIL             neither holds. Such fragments must be dropped.

Usage:
  verify_extraction_verbatim.py [PMCID ...]
Writes data/public_multilocus_v2/verbatim_verification.csv; exits non-zero
if anything FAILs.
"""
from __future__ import annotations

import csv
import html
import json
import pathlib
import re
import sys
import unicodedata
import zipfile

ROOT = pathlib.Path("data/public_multilocus_v2")
EXTRACT = ROOT / "extraction"
FULLTEXT = ROOT / "fulltext"
TABLES = ROOT / "tables_txt"
SUPPL_X = ROOT / "supplements_x"
SUPPL = ROOT / "supplements"
OUT = ROOT / "verbatim_verification.csv"

MIN_LEN = 12
TOKEN_THRESHOLD = 0.90


def fold(s: str) -> str:
    s = html.unescape(html.unescape(s))
    s = unicodedata.normalize("NFKD", s)
    for a, b in (("‐", "-"), ("‑", "-"), ("‒", "-"), ("–", "-"), ("—", "-"),
                 ("−", "-"), ("‘", "'"), ("’", "'"), ("“", '"'), ("”", '"'),
                 ("′", "'"), ("≈", "~")):
        s = s.replace(a, b)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.lower()


def norm(s: str) -> str:
    """Content-only rendering: all punctuation and whitespace removed."""
    return re.sub(r"[^a-z0-9]+", "", fold(s))


def tokens(s: str) -> list[str]:
    """Content tokens: words of >=4 chars and all numbers."""
    ws = re.findall(r"[a-z]{4,}|\d+(?:\.\d+)?", fold(s))
    return ws


def _docx_text(data: bytes) -> str:
    try:
        with zipfile.ZipFile(__import__("io").BytesIO(data)) as z:
            out = []
            for n in z.namelist():
                if n.endswith(".xml") and ("document" in n or "sheet" in n
                                           or "sharedStrings" in n or "slide" in n):
                    out.append(z.read(n).decode("utf8", "replace"))
            return " ".join(out)
    except Exception:  # noqa: BLE001
        return ""


def _pdf_text(data: bytes) -> str:
    """Best-effort: decompress FlateDecode streams and keep text-showing ops."""
    import zlib
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        chunk = m.group(1)
        try:
            chunk = zlib.decompress(chunk)
        except Exception:  # noqa: BLE001
            pass
        for t in re.findall(rb"\((?:\\.|[^\\()])*\)", chunk):
            out.append(t[1:-1].decode("latin-1", "replace"))
    return " ".join(out)


def source_corpus(pmcid: str) -> tuple[str, list[str]]:
    parts: list[str] = []
    seen: list[str] = []
    p = FULLTEXT / f"{pmcid}.xml"
    if p.exists():
        parts.append(re.sub(r"<[^>]+>", " ", p.read_text(errors="replace")))
        seen.append("fulltext_xml")
    t = TABLES / f"{pmcid}_tables.txt"
    if t.exists():
        parts.append(t.read_text(errors="replace"))
        seen.append("tables_txt")
    d = SUPPL_X / pmcid
    zips = [SUPPL / f"{pmcid}_suppl.zip"]
    if d.exists():
        for fp in d.rglob("*"):
            if not fp.is_file():
                continue
            suf = fp.suffix.lower()
            try:
                data = fp.read_bytes()
            except Exception:  # noqa: BLE001
                continue
            if suf in (".docx", ".xlsx", ".pptx"):
                parts.append(_docx_text(data)); seen.append(fp.name)
            elif suf == ".pdf":
                parts.append(_pdf_text(data)); seen.append(fp.name)
            elif suf in (".txt", ".csv", ".tsv", ".xml", ".html", ".htm", ".json"):
                parts.append(data.decode("utf8", "replace")); seen.append(fp.name)
    for z in zips:
        if z.exists() and z.stat().st_size > 500:
            try:
                with zipfile.ZipFile(z) as zf:
                    for n in zf.namelist():
                        sfx = pathlib.Path(n).suffix.lower()
                        data = zf.read(n)
                        if sfx in (".docx", ".xlsx", ".pptx"):
                            parts.append(_docx_text(data)); seen.append(n)
                        elif sfx == ".pdf":
                            parts.append(_pdf_text(data)); seen.append(n)
                        elif sfx in (".txt", ".csv", ".tsv", ".xml", ".html", ".htm"):
                            parts.append(data.decode("utf8", "replace")); seen.append(n)
            except Exception:  # noqa: BLE001
                pass
    return " ".join(parts), seen


def main() -> int:
    wanted = set(sys.argv[1:])
    rows = []
    cache: dict[str, tuple[str, set[str], list[str]]] = {}
    for fp in sorted(EXTRACT.glob("*.json")):
        pmcid = fp.stem.replace("_deep", "")
        if wanted and pmcid not in wanted:
            continue
        try:
            d = json.loads(fp.read_text())
        except Exception as e:  # noqa: BLE001
            rows.append({"pmcid": pmcid, "patient": "", "fragment_index": "",
                         "status": "UNPARSEABLE_JSON", "detail": str(e)[:200],
                         "token_coverage": "", "fragment_preview": ""})
            continue
        if pmcid not in cache:
            raw, seen = source_corpus(pmcid)
            cache[pmcid] = (norm(raw), set(tokens(raw)), seen)
        src_norm, src_tokens, seen = cache[pmcid]
        for pat in d.get("patients", []) or []:
            pid = pat.get("patient_id_as_published", "?")
            text = pat.get("phenotype_text_verbatim", "") or ""
            for i, frag in enumerate(f.strip() for f in text.split("||")):
                if not frag:
                    continue
                cov = ""
                if not seen:
                    status, detail = "NO_SOURCE", "no local source material"
                elif len(frag) < MIN_LEN:
                    status, detail = "TOO_SHORT_TO_VERIFY", f"{len(frag)} chars"
                elif norm(frag) in src_norm:
                    status, detail = "PASS_CONTIGUOUS", ""
                else:
                    tk = tokens(frag)
                    hit = [t for t in tk if t in src_tokens]
                    ratio = len(hit) / len(tk) if tk else 0.0
                    cov = f"{ratio:.3f}"
                    missing = [t for t in tk if t not in src_tokens][:8]
                    if tk and ratio >= TOKEN_THRESHOLD:
                        status = "PASS_TOKENS"
                        detail = f"table-derived reconstruction; missing tokens: {missing}"
                    else:
                        status = "FAIL"
                        detail = f"token coverage {ratio:.3f}; missing: {missing}"
                rows.append({"pmcid": pmcid, "patient": pid, "fragment_index": i,
                             "status": status, "detail": detail,
                             "token_coverage": cov, "fragment_preview": frag[:160]})

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["pmcid", "patient", "fragment_index", "status",
                                          "detail", "token_coverage", "fragment_preview"])
        w.writeheader()
        w.writerows(rows)

    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(f"fragments checked: {len(rows)}")
    for k in sorted(counts):
        print(f"  {k}: {counts[k]}")
    fails = [r for r in rows if r["status"] in ("FAIL", "UNPARSEABLE_JSON", "NO_SOURCE")]
    if fails:
        print(f"\n{len(fails)} FAILING fragments:")
        for r in fails[:30]:
            print(f"  {r['pmcid']} | {r['patient']} | frag {r['fragment_index']} | {r['detail']}")
            print(f"      {r['fragment_preview'][:130]}")
    print(f"\n-> {OUT}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
