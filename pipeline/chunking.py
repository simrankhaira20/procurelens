"""Deterministic, section-aware chunking for 10-K text. Not semantic
chunking -- splits on Item headings ("Item 1. Business", "Item 1A. Risk
Factors", ...), the document's own real section boundaries, then further
splits any section still too long by paragraph with modest overlap.

Sizing is by EXACT TOKEN COUNT, not character count. Character count was
the original (Day 4) approach, estimated at ~5.3 chars/token from plain
narrative prose -- but financial/numeric text tokenizes far denser:
measured directly, "$1,234,567,890.12 in fiscal 2026" alone costs 14
tokens for ~33 characters (~2.4 chars/token), less than half the prose
estimate. A char-based budget that was safe for narrative paragraphs could
silently exceed the model's real 512-token max_seq_length on a
number-dense paragraph. Token counts here come from the model's own
tokenizer (BertTokenizerFast, loaded independently via AutoTokenizer but
verified byte-for-byte identical to SentenceTransformer's internal
tokenizer for this model -- see tests/test_chunking.py), including the
[CLS]/[SEP] special tokens the real passage-encoding path adds.

Oversized paragraphs (a single paragraph exceeding the token budget) are
split further: sentence boundaries first, then word boundaries, then --
only if a single "word" itself has no whitespace to split on (e.g. a long
unbroken digit run) -- a binary-searched hard character cut. No content
is ever silently dropped or truncated -- but two things are worth being
precise about, not overclaiming:

  1. Adjacent pieces at every fallback level (sentence, word, AND hard
     character) deliberately repeat a modest amount of text at the
     boundary (overlap), carried forward for context. That is
     intentional duplication, not data loss -- but it does mean naive
     concatenation of all pieces is longer than the original, not
     byte-equal to it.
  2. Sentence/word splitting preserves the REAL original separator
     (whatever whitespace actually appeared in the source -- a tab, a
     double space, a single space) by capturing it with the split regex
     and keeping it attached to its preceding unit, rather than
     discarding it and rejoining with a fixed " " that would silently
     normalize the source's actual whitespace.

These budgets size chunk_text (the body) alone, but the model actually
embeds build_passage_input()'s OUTPUT -- body + section heading (see
pipeline/embeddings.py). Measured against every real section heading in
the Day 4/5 corpus, the longest costs ~27 tokens; LABEL_RESERVE_TOKENS
reserves headroom for that so body-sized-to-HARD_MAX_TOKENS plus its
heading still lands safely under MAX_SEQ_TOKENS, not merely under it by
luck for today's data. pipeline/documents.py still re-validates the
actual final embedding input against MAX_SEQ_TOKENS before embedding --
this reserve is a design-time budget, not the last line of defense.
"""

import re
import threading
from typing import List, Optional, Tuple

from pipeline.embeddings import MODEL_NAME

MAX_SEQ_TOKENS = 512          # BAAI/bge-small-en-v1.5's real max_seq_length, verified against the loaded model
LABEL_RESERVE_TOKENS = 40     # headroom for the section-heading line prepended at embed time (real max ~27)
HARD_MAX_TOKENS = 460         # chunk-BODY ceiling = MAX_SEQ_TOKENS - LABEL_RESERVE_TOKENS
TARGET_TOKENS = 400           # normal paragraph-packing target, same margin logic as HARD_MAX_TOKENS
OVERLAP_CHARS = 300
MIN_CHUNK_CHARS = 200  # drops isolated headings / near-empty fragments, not real short sections

ITEM_HEADING_PATTERN = re.compile(r"(?im)^\s*item\s+\d{1,2}[a-z]?\.\s*[^\n]{0,120}")
# Capturing groups: re.split keeps the matched separator as its own list
# entry instead of discarding it, so the real source whitespace can be
# re-attached exactly rather than normalized to a fixed joiner.
_SENTENCE_SPLIT_PATTERN = re.compile(r"(?<=[.!?])(\s+)")
_WHITESPACE_RUN_PATTERN = re.compile(r"(\s+)")

_tokenizer = None
_tokenizer_lock = threading.Lock()


def _get_tokenizer():
    global _tokenizer
    if _tokenizer is None:
        with _tokenizer_lock:
            if _tokenizer is None:  # re-check inside the lock
                from transformers import AutoTokenizer

                _tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
    return _tokenizer


def count_tokens(text: str) -> int:
    """Exact token count via bge-small-en-v1.5's own tokenizer, including
    the special tokens the real encoding path adds automatically."""
    if not text:
        return 0
    return len(_get_tokenizer()(text)["input_ids"])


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


def _group_with_separators(parts: List[str]) -> List[str]:
    """`parts` is the output of a capturing-group re.split: content and
    separator alternate (parts[0], parts[2], ... are real text content;
    parts[1], parts[3], ... are the EXACT original separator text between
    them). Groups each content unit with its own real trailing separator
    so packing downstream is plain string concatenation -- no normalized
    stand-in joiner that would silently change the source's actual
    whitespace (a tab or a double space, rejoined with a fixed " ", would
    otherwise become indistinguishable from a single plain space)."""
    grouped = []
    i = 0
    while i < len(parts):
        if i + 1 < len(parts):
            grouped.append(parts[i] + parts[i + 1])
            i += 2
        else:
            if parts[i]:
                grouped.append(parts[i])
            i += 1
    return grouped


# BertTokenizerFast's WordPiece model has max_input_chars_per_word=100 (verified
# against the real loaded tokenizer): any single unbroken "word" longer than
# that collapses to one [UNK] token instead of being decomposed into subwords.
# That makes count_tokens() NON-MONOTONIC past 100 characters -- a 6,000-char
# unbroken digit run reports just 3 tokens ([CLS] [UNK] [SEP]), fooling a
# token-count-only check into thinking it "fits" when it's actually almost
# total information loss. The binary search below only trusts count_tokens
# inside the region where it's actually monotonic (<= this many characters);
# beyond that, length alone decides the cut, sidestepping the UNK collapse
# instead of being fooled by it.
MAX_SAFE_WORD_CHARS = 80


def _hard_character_split(text: str, max_tokens: int, overlap_chars: int = 0) -> List[str]:
    """Last resort: no sentence or word boundaries to split on (e.g. a
    long unbroken digit run). Binary-searches the longest prefix that
    still fits the token budget within the region where token counting is
    reliable, then repeats on the remainder.

    Overlap here is deliberately clamped well below MAX_SAFE_WORD_CHARS:
    every piece is already capped tight (<= 80 chars), so carrying a
    full-sized overlap into the next cut would leave little or no room
    for genuinely new content, risking near-zero forward progress. A
    small clamped overlap keeps the "modest overlap for context" intent
    without that risk."""
    effective_overlap = min(overlap_chars, MAX_SAFE_WORD_CHARS // 4) if overlap_chars else 0
    pieces = []
    remaining = text
    while remaining:
        lo, hi, best = 1, min(len(remaining), MAX_SAFE_WORD_CHARS), 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if count_tokens(remaining[:mid]) <= max_tokens:
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        piece = remaining[:best]
        pieces.append(piece)
        remaining = remaining[best:]
        if effective_overlap and remaining:
            remaining = piece[-effective_overlap:] + remaining
    return pieces


def _is_oversized_unit(unit: str, max_tokens: int) -> bool:
    """True if `unit` needs further splitting. count_tokens alone is only
    trustworthy here when `unit` still has internal whitespace: a 200-char
    multi-word sentence is completely normal/monotonic for count_tokens
    (every individual word is comfortably under 100 chars). The blind spot
    is specifically an UNBROKEN (no-whitespace) run past
    MAX_SAFE_WORD_CHARS, where count_tokens can report a deceptively LOW
    number once WordPiece collapses it to [UNK] -- treating a merely-long
    multi-word unit the same way would cause needless over-fragmentation
    of perfectly safe text, so the length check only fires when there's no
    whitespace to fall back on."""
    if count_tokens(unit) > max_tokens:
        return True
    return " " not in unit and len(unit) > MAX_SAFE_WORD_CHARS


def _pack_units_to_budget(units: List[str], max_tokens: int, overlap_chars: int = 0) -> List[str]:
    """`units` already carry their own real trailing separator (see
    _group_with_separators), so packing is plain concatenation -- no
    joiner that would normalize the source's actual whitespace. Adjacent
    returned pieces share `overlap_chars` characters of trailing context
    carried from the previous piece into the next, for the same reason
    _split_long_section carries overlap across a paragraph flush."""
    pieces = []
    current = ""
    for unit in units:
        candidate = current + unit
        if not _is_oversized_unit(candidate, max_tokens):
            current = candidate
            continue
        if current:
            pieces.append(current)
            tail = current[-overlap_chars:] if overlap_chars else ""
            current = tail + unit
        else:
            current = unit
        if _is_oversized_unit(current, max_tokens):
            sub_pieces = _split_oversized_text(current, max_tokens, overlap_chars)
            pieces.extend(sub_pieces[:-1])
            current = sub_pieces[-1]
    if current:
        pieces.append(current)
    return pieces


def _split_oversized_text(text: str, max_tokens: int = HARD_MAX_TOKENS, overlap_chars: int = 0) -> List[str]:
    """Splits text into pieces each <= max_tokens: sentence boundaries
    first, then word boundaries, then a hard character cut -- at every
    level, the real original separators are kept (not normalized) and
    adjacent pieces share a modest overlap (not a claim of byte-exact
    reproduction when overlap_chars > 0; see module docstring)."""
    if not _is_oversized_unit(text, max_tokens):
        return [text]

    sentence_units = _group_with_separators(_SENTENCE_SPLIT_PATTERN.split(text))
    if len(sentence_units) > 1:
        return _pack_units_to_budget(sentence_units, max_tokens, overlap_chars)

    word_units = _group_with_separators(_WHITESPACE_RUN_PATTERN.split(text))
    if len(word_units) > 1:
        return _pack_units_to_budget(word_units, max_tokens, overlap_chars)

    return _hard_character_split(text, max_tokens, overlap_chars)


def _split_long_section(section_text: str, max_tokens: int, overlap_chars: int) -> List[str]:
    paragraphs = [p for p in section_text.split("\n") if p.strip()]
    chunks: List[str] = []
    current = ""
    for para in paragraphs:
        candidate = f"{current}\n{para}" if current else para
        if not _is_oversized_unit(candidate, max_tokens):
            current = candidate
            continue

        if current:
            chunks.append(current)
            tail = current[-overlap_chars:] if overlap_chars else ""
            current = f"{tail}\n{para}" if tail else para
        else:
            current = para

        # The paragraph itself (possibly with carried-over overlap) may
        # still be oversized -- split it further rather than looping
        # forever or silently keeping an oversized buffer. overlap_chars
        # is threaded through so a single oversized paragraph's own
        # fallback split still carries overlap between ITS pieces too.
        if _is_oversized_unit(current, max_tokens):
            pieces = _split_oversized_text(current, HARD_MAX_TOKENS, overlap_chars)
            chunks.extend(pieces[:-1])
            current = pieces[-1]

    if current:
        chunks.append(current)
    return chunks


def chunk_text(text: str) -> List[dict]:
    """Returns [{"section_label", "chunk_index", "chunk_text"}, ...] in
    document order. Empty/whitespace-only input returns []. Every chunk is
    guaranteed to tokenize to <= HARD_MAX_TOKENS with bge-small-en-v1.5's
    own tokenizer."""
    if not text or not text.strip():
        return []

    chunks = []
    index = 0
    for label, section_text in _split_into_sections(text):
        section_text = section_text.strip()
        # The "is this just a stray heading with no real body" judgment
        # belongs here, on the whole section, BEFORE any splitting --  not
        # applied per-piece afterward. A section confirmed to have
        # substantial content can still legitimately produce small
        # fragments once the oversized-paragraph fallback runs (hard
        # character-split pieces are necessarily <= MAX_SAFE_WORD_CHARS,
        # well under MIN_CHUNK_CHARS); dropping those after the fact would
        # silently discard real content, exactly what this is not supposed
        # to do.
        if len(section_text) < MIN_CHUNK_CHARS:
            continue
        pieces = (
            [section_text]
            if not _is_oversized_unit(section_text, TARGET_TOKENS)
            else _split_long_section(section_text, TARGET_TOKENS, OVERLAP_CHARS)
        )
        for piece in pieces:
            piece = piece.strip()
            if not piece:
                continue
            chunks.append({"section_label": label, "chunk_index": index, "chunk_text": piece})
            index += 1
    return chunks
