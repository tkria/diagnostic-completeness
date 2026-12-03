#!/usr/bin/env python3
"""Encode verbatim phenotype fragments as pointers into their source, and restore them.

The released literature cohort does not redistribute publisher prose.  Each
phenotype fragment is replaced by an *encoding* that carries none of its
wording:

    layout    the fragment's punctuation and whitespace, verbatim, alternating
              with one entry per word
    word      a pointer [part, start, length] into the content-normalized
              source part where the same word, with the same letter case and
              accents, occurs -- or the word itself if it is a number, has at
              most two letters, or (occasionally) does not occur in the source
              (the extractor wrote "Table" in front of a table-derived
              reconstruction)
    sha256    of the original fragment

Anyone who fetches the same open-access source rebuilds the fragment exactly
and checks it against the sha256; nobody receives the text from this
repository.  Pointers are chosen to follow the fragment through the source
(each word is searched for first just after the previous one), so for a
verbatim passage they simply walk along it.

"Word" means a maximal run of characters that survive the content-only
normalization of the anti-fabrication gate in ``verify_extraction_verbatim.py``
(fold, lowercase, keep ``[a-z0-9]``).  The normalization is computed per
character with an index map back to the source text, which is what lets a
pointer into the normalized text return the source's own characters.

Source parts, in fixed order:

    fulltext_block:<hash>   each paragraph, table cell, title or label of the
                            full-text XML (metadata excluded), addressed by the
                            sha256 of its normalized text
    tables_txt              the table rendering from dump_tables_public_multilocus_v2.py
    suppl_zip:<member>      members of the Europe PMC supplementary-files zip,
                            descending into nested zips and OpenDocument files

Standard library only.
"""
from __future__ import annotations

import hashlib
import html
import io
import pathlib
import re
import sys
import unicodedata
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from verify_extraction_verbatim import _docx_text, _pdf_text  # noqa: E402

FOLD_REPLACEMENTS = {"‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-",
                     "−": "-", "‘": "'", "’": "'", "“": '"', "”": '"',
                     "′": "'", "≈": "~"}
MAX_CANDIDATES = 200


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ sources --

# Text-bearing JATS elements.  Each becomes its own part, addressed by the
# sha256 of its normalized text, so a pointer survives anything that does not
# change the paragraph it points into: a different XML serialization of the
# same article (Europe PMC and NCBI PMC differ), reordered floats, revised
# front matter.  The hash of a whole paragraph reveals none of its words.
BLOCK = re.compile(r"<(p|td|th|title|article-title|label|kwd|subtitle)\b[^>]*>(.*?)</\1>", re.S)


def block_id(text: str) -> str:
    unescaped = html.unescape(html.unescape(text))
    return hashlib.sha256("".join(fold_char(c) for c in unescaped).encode()).hexdigest()[:16]


# Metadata that services re-render or update independently of the article
# text (author and affiliation markup, dates, licence statements, reference
# lists, cross-reference labels).  Dropped before blocks are cut, so no
# pointer can depend on it.
VOLATILE = re.compile(r"<(journal-meta|article-id|article-categories|contrib-group|aff|author-notes|pub-date|"
                      r"history|permissions|funding-group|custom-meta-group|ref-list|xref)\b[^>]*?(?:/>|>.*?</\1>)",
                      re.S)


def fulltext_parts(xml: str) -> list[tuple[str, str]]:
    """Every text block of the article, in document order."""
    xml = VOLATILE.sub(" ", xml)
    parts = []
    for match in BLOCK.finditer(xml):
        text = re.sub(r"<[^>]+>", " ", match.group(2))
        parts.append((f"fulltext_block:{block_id(text)}", text))
    return parts


def source_parts(pmcid: str, corpus: pathlib.Path) -> list[tuple[str, str]]:
    """The searchable parts of one source, as (part_id, text) in fixed order."""
    parts: list[tuple[str, str]] = []
    xml = corpus / "fulltext" / f"{pmcid}.xml"
    if xml.exists():
        parts.extend(fulltext_parts(xml.read_text(errors="replace")))
    tables = corpus / "tables_txt" / f"{pmcid}_tables.txt"
    if tables.exists():
        parts.append(("tables_txt", tables.read_text(errors="replace")))
    archive = corpus / "supplements" / f"{pmcid}_suppl.zip"
    if archive.exists() and archive.stat().st_size > 500:
        parts.extend(_archive_parts("suppl_zip:", archive.read_bytes(), depth=0))
    return parts


def _archive_parts(prefix: str, data: bytes, depth: int) -> list[tuple[str, str]]:
    """Text of every readable member, descending into nested zips and
    OpenDocument files (both are zips), which the supplementary-files
    endpoint sometimes returns instead of a flat listing."""
    parts: list[tuple[str, str]] = []
    try:
        handle = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return parts
    with handle:
        for member in sorted(handle.namelist()):
            suffix = pathlib.PurePosixPath(member).suffix.lower()
            body = handle.read(member)
            name = prefix + member
            if suffix in (".docx", ".xlsx", ".pptx"):
                parts.append((name, _docx_text(body)))
            elif suffix == ".pdf":
                parts.append((name, _pdf_text(body)))
            elif suffix in (".txt", ".csv", ".tsv", ".xml", ".html", ".htm"):
                parts.append((name, body.decode("utf8", "replace")))
            elif suffix in (".zip", ".ods", ".odt", ".odp") and depth < 2:
                parts.extend(_archive_parts(name + "!", body, depth + 1))
    return parts


# ------------------------------------------------------------ normalization --

def fold_char(char: str) -> str:
    """The [a-z0-9] characters one input character contributes to ``norm``."""
    folded = unicodedata.normalize("NFKD", char)
    folded = "".join(FOLD_REPLACEMENTS.get(c, c) for c in folded)
    folded = "".join(c for c in folded if not unicodedata.combining(c)).lower()
    return "".join(c for c in folded if "a" <= c <= "z" or "0" <= c <= "9")


class Part:
    """One source part: its html-unescaped text, the normalized text, and for
    every normalized character the index of the source character it came from."""

    def __init__(self, part_id: str, text: str):
        self.part_id = part_id
        self.text = html.unescape(html.unescape(text))
        normalized: list[str] = []
        self.index: list[int] = []
        for position, char in enumerate(self.text):
            for c in fold_char(char):
                normalized.append(c)
                self.index.append(position)
        self.normalized = "".join(normalized)

    def chars(self, start: int, length: int) -> str:
        """Source characters behind normalized positions [start, start+length)."""
        out: list[str] = []
        last = -1
        for offset in range(start, start + length):
            source_index = self.index[offset]
            if source_index != last:
                out.append(self.text[source_index])
                last = source_index
        return "".join(out)


def load_parts(pmcid: str, corpus: pathlib.Path) -> list[Part]:
    return [Part(part_id, text) for part_id, text in source_parts(pmcid, corpus)]


def split_words(fragment: str) -> list[str]:
    """Alternating [separator, word, separator, ..., separator]."""
    pieces = [""]
    in_word = False
    for char in fragment:
        if bool(fold_char(char)) != in_word:
            pieces.append("")
            in_word = not in_word
        pieces[-1] += char
    if in_word:
        pieces.append("")
    return pieces


# ---------------------------------------------------------- encode / decode --

def _find_word(word: str, parts: list[Part], cursor: tuple[int, int]) -> tuple[int, int] | None:
    """A (part, start) where ``word`` occurs with identical characters,
    searched first from the cursor onwards, then from the beginning."""
    target = "".join(fold_char(c) for c in word)
    # Walk forward from the cursor and only then wrap round, so pointers stay
    # in the passage the fragment comes from rather than landing on the first
    # occurrence of a common word in, say, a dated permissions statement.
    order = list(range(cursor[0], len(parts))) + list(range(cursor[0]))
    for part_index in order:
        part = parts[part_index]
        starts = [cursor[1], 0] if part_index == cursor[0] else [0]
        for begin in starts:
            position = part.normalized.find(target, begin)
            tried = 0
            while position >= 0 and tried < MAX_CANDIDATES:
                if part.chars(position, len(target)) == word:
                    return part_index, position
                position = part.normalized.find(target, position + 1)
                tried += 1
    return None


def anchor(segment: str, parts: list[Part]) -> int:
    """The part a fragment most likely comes from: the first that contains it
    whole, else the one containing most of its words."""
    target = "".join(fold_char(c) for c in segment)
    words = {"".join(fold_char(c) for c in word) for word in split_words(segment)[1::2]}
    best, best_score = 0, -1
    for index, part in enumerate(parts):
        if target and target in part.normalized:
            return index
        score = sum(word in part.normalized for word in words)
        if score > best_score:
            best, best_score = index, score
    return best


def encode(fragment: str, parts: list[Part]) -> dict:
    """Pointer encoding of one fragment.  Never contains a source sentence:
    only separators, pointers, and single words the source lacks."""
    pieces = split_words(fragment)
    layout: list = []
    cursor = (0, 0)
    literal_words = 0
    for position, piece in enumerate(pieces):
        if position % 2 == 0:
            layout.append(piece)
            if position == 0 or "||" in piece:
                # A new extracted fragment starts: anchor it in its own passage.
                segment = re.split(r"\|\|", "".join(pieces[position + 1:]), maxsplit=1)[0]
                cursor = (anchor(segment, parts), 0)
            continue
        # Numbers and one- or two-letter words are kept as they are: they carry
        # no expression, and pointing them at the first matching digits in the
        # source ties the fragment to dates and counts that services update.
        trivial = piece.isdigit() or len(piece) <= 2
        found = None if trivial or not parts else _find_word(piece, parts, cursor)
        if found is None:
            layout.append({"w": piece})
            literal_words += 1
        else:
            part_index, start = found
            length = len("".join(fold_char(c) for c in piece))
            layout.append([part_index, start, length])
            cursor = (part_index, start + length)
    # Keep only the parts actually pointed into, renumbered in order of use, so
    # a change anywhere else in the source cannot affect this fragment.
    order: dict[int, int] = {}
    for entry in layout:
        if isinstance(entry, list):
            entry[0] = order.setdefault(entry[0], len(order))
    used = sorted(order, key=order.get)
    return {
        "sha256": sha256_text(fragment),
        "char_length": len(fragment),
        "parts": [parts[index].part_id for index in used],
        "part_checks": [part_check(layout, position, parts[index])
                        for position, index in enumerate(used)],
        "layout": layout,
        "n_words": len(pieces) // 2,
        "n_literal_words": literal_words,
    }


def _pointed_words(layout: list, part_index: int, normalized: str, shift: int = 0) -> list[str] | None:
    words = []
    for entry in layout:
        if isinstance(entry, list) and entry[0] == part_index:
            start = entry[1] + shift
            if start < 0 or start + entry[2] > len(normalized):
                return None
            words.append(normalized[start:start + entry[2]])
    return words


def part_check(layout: list, part_index: int, part: Part) -> str:
    """Short hash of the normalized words one part contributes, in order.

    Lets a decoder recognise the same words in a re-rendered paragraph
    without the encoding holding them.  It identifies a sequence of words,
    not text; at most it would let someone confirm a guessed single word,
    which the encoding already stores literally when it is short."""
    words = _pointed_words(layout, part_index, part.normalized)
    return sha256_text("\x1f".join(words))[:16]


def _recover(layout: list, part_index: int, check: str, parts: list[Part]) -> tuple[Part, int] | None:
    """Find a part, and a constant offset shift, where the words of a part
    that no longer exists under its recorded ID occur again: the paragraph
    was re-rendered (a label moved out, a heading merged in) but still holds
    the passage.  Every candidate is confirmed by the part check."""
    starts = [entry[1] for entry in layout if isinstance(entry, list) and entry[0] == part_index]
    for part in parts:
        for first in range(len(part.normalized)):
            shift = first - starts[0]
            words = _pointed_words(layout, part_index, part.normalized, shift)
            if words is not None and sha256_text("\x1f".join(words))[:16] == check:
                return part, shift
    return None


def decode(encoding: dict, parts: list[Part]) -> str | None:
    """The original fragment, or None if the fetched source no longer
    reproduces it exactly (checked against the stored sha256)."""
    by_id = {part.part_id: part for part in parts}
    used: list[tuple[Part, int]] = []
    for index, part_id in enumerate(encoding["parts"]):
        if part_id in by_id:
            used.append((by_id[part_id], 0))
            continue
        checks = encoding.get("part_checks")
        recovered = _recover(encoding["layout"], index, checks[index], parts) if checks else None
        if recovered is None:
            return None
        used.append(recovered)
    out: list[str] = []
    for entry in encoding["layout"]:
        if isinstance(entry, str):
            out.append(entry)
        elif isinstance(entry, dict):
            out.append(entry["w"])
        else:
            part_index, start, length = entry
            part, shift = used[part_index]
            if start + shift < 0 or start + shift + length > len(part.normalized):
                return None
            out.append(part.chars(start + shift, length))
    text = "".join(out)
    return text if sha256_text(text) == encoding["sha256"] else None
