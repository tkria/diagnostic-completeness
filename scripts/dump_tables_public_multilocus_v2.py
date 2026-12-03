#!/usr/bin/env python3
"""Dump all tables of fetched full-text XMLs to readable pipe-delimited text.

Usage: dump_tables_public_multilocus_v2.py PMCID [PMCID ...]
Writes data/public_multilocus_v2/tables_txt/<PMCID>_tables.txt
"""
import html
import pathlib
import re
import sys

OUT = pathlib.Path("data/public_multilocus_v2/tables_txt")
OUT.mkdir(parents=True, exist_ok=True)


def cell_text(c: str) -> str:
    t = re.sub(r"<[^>]+>", " ", c)
    t = html.unescape(html.unescape(t))
    return re.sub(r"\s+", " ", t).strip()


def dump(pmcid: str) -> None:
    ft = pathlib.Path(f"data/public_multilocus_v2/fulltext/{pmcid}.xml")
    if not ft.exists():
        print(f"{pmcid}: no fulltext")
        return
    xml = ft.read_text(errors="replace")
    out_lines = []
    for tw in re.findall(r"<table-wrap[^>]*>.*?</table-wrap>", xml, re.S):
        lab = re.search(r"<label>(.*?)</label>", tw, re.S)
        cap = re.search(r"<caption>(.*?)</caption>", tw, re.S)
        out_lines.append("=" * 80)
        out_lines.append(f"{cell_text(lab.group(1)) if lab else ''} :: "
                         f"{cell_text(cap.group(1)) if cap else ''}")
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tw, re.S):
            cells = re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S)
            out_lines.append(" | ".join(cell_text(c) for c in cells))
    dest = OUT / f"{pmcid}_tables.txt"
    dest.write_text("\n".join(out_lines))
    print(f"{pmcid}: {dest} ({len(out_lines)} lines)")


for p in sys.argv[1:]:
    dump(p)
