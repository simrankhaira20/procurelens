"""Deterministic, section-aware chunking for 10-K text. Not semantic
chunking -- splits on Item headings ("Item 1. Business", "Item 1A. Risk
Factors", ...), the document's own real section boundaries, then further
splits any section still too long by paragraph with modest overlap.

Chunk size deviates from the commonly-cited 800-1,200 token guidance on
purpose: BAAI/bge-small-en-v1.5 (verified directly against the loaded model,
see Day 4 report) has a hard max_seq_length of 512 tokens. A 1,000-token
chunk would be silently truncated by the embedding model at roughly the
halfway point -- the stored chunk_text would still be the full chunk, but
its embedding would only represent the first half, which is a worse,
silent failure than using a smaller chunk. Measured empirically against the
real extracted 10-K text with the actual bge tokenizer: ~5.3 chars/token.
TARGET_CHUNK_CHARS below (2,600) is ~490 tokens -- the largest size that
stays safely under the model's real 512-token ceiling.
"""

import re
from typing import List, Optional, Tuple

TARGET_CHUNK_CHARS = 2600
OVERLAP_CHARS = 300
MIN_CHUNK_CHARS = 200  # drops isolated headings / near-empty fragments, not real short sections

ITEM_HEADING_PATTERN = re.compile(r"(?im)^\s*item\s+\d{1,2}[a-z]?\.\s*[^\n]{0,120}")


def _split_into_sections(text: str) -> List[Tuple[Optional[str], str]]:
    """(section_label, section_text) pairs. section_label is the Item
    heading line immediately preceding that block, or None for text before
    the first recognized heading (cover page, etc.)."""
    matches = list(ITEM_HEADING_PATTERN.finditer(text))
    if not matches:
        return [(None, text)]

    sections = []
    if matches[0].start() > 0:
        sections.append((None, text[: matches[0].start()]))
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        sections.append((m.group().strip(), text[start:end]))
    return sections


def _split_long_section(section_text: str, max_chars: int, overlap: int) -> List[str]:
    paragraphs = [p for p in section_text.split("\n") if p.strip()]
    chunks = []
    current = ""
    for para in paragraphs:
        if current and len(current) + len(para) + 1 > max_chars:
            chunks.append(current)
            current = (current[-overlap:] + "\n" + para) if overlap else para
        else:
            current = f"{current}\n{para}" if current else para
    if current:
        chunks.append(current)
    return chunks


def chunk_text(text: str) -> List[dict]:
    """Returns [{"section_label", "chunk_index", "chunk_text"}, ...] in
    document order. Empty/whitespace-only input returns []."""
    if not text or not text.strip():
        return []

    chunks = []
    index = 0
    for label, section_text in _split_into_sections(text):
        section_text = section_text.strip()
        if not section_text:
            continue
        pieces = (
            [section_text]
            if len(section_text) <= TARGET_CHUNK_CHARS
            else _split_long_section(section_text, TARGET_CHUNK_CHARS, OVERLAP_CHARS)
        )
        for piece in pieces:
            piece = piece.strip()
            if len(piece) < MIN_CHUNK_CHARS:
                continue
            chunks.append({"section_label": label, "chunk_index": index, "chunk_text": piece})
            index += 1
    return chunks
