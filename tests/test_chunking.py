"""Unit tests for pipeline/chunking.py -- section-aware splitting, exact
token-budget enforcement (not character count), the oversized-paragraph
fallback chain (sentence -> word -> hard character split), and overlap.
No network, no DB -- but the tokenizer download is the same one-time
HuggingFace cache as the embedding model (see pipeline/embeddings.py)."""

from pipeline.chunking import (
    HARD_MAX_TOKENS,
    MAX_SAFE_WORD_CHARS,
    MIN_CHUNK_CHARS,
    OVERLAP_CHARS,
    TARGET_TOKENS,
    _get_tokenizer,
    _is_oversized_unit,
    _split_oversized_text,
    chunk_text,
    count_tokens,
)


def test_tokenizer_matches_the_real_sentence_transformer_tokenizer():
    """The whole point of using AutoTokenizer directly is that it's
    byte-for-byte identical to what SentenceTransformer actually uses to
    encode passages -- verified here against the real loaded model, not
    assumed."""
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer("BAAI/bge-small-en-v1.5")
    text = "The Company depends on U.S. government contracts, which totaled $1,234,567,890.12 in fiscal 2026."
    assert model.tokenizer(text)["input_ids"] == _get_tokenizer()(text)["input_ids"]


def test_count_tokens_includes_special_tokens():
    # [CLS] + 2 real tokens + [SEP] for "hello world"
    assert count_tokens("hello world") == 4
    assert count_tokens("") == 0


def test_empty_text_returns_no_chunks():
    assert chunk_text("") == []
    assert chunk_text("   \n  ") == []


def test_short_text_below_min_is_dropped():
    assert chunk_text("too short") == []


def test_single_short_section_becomes_one_chunk():
    text = "Item 1. Business\n" + ("This is a real sentence of content. " * 20)
    chunks = chunk_text(text)
    assert len(chunks) == 1
    assert chunks[0]["chunk_index"] == 0
    assert chunks[0]["section_label"] == "Item 1. Business"


def test_headings_split_into_distinct_sections():
    text = (
        "Item 1. Business\n" + ("Business content sentence. " * 30) + "\n"
        "Item 1A. Risk Factors\n" + ("Risk factor sentence. " * 30)
    )
    chunks = chunk_text(text)
    labels = {c["section_label"] for c in chunks}
    assert "Item 1. Business" in labels
    assert "Item 1A. Risk Factors" in labels
    business_chunks = [c for c in chunks if c["section_label"] == "Item 1. Business"]
    risk_chunks = [c for c in chunks if c["section_label"] == "Item 1A. Risk Factors"]
    assert all("Risk factor sentence" not in c["chunk_text"] for c in business_chunks)
    assert all("Business content sentence" not in c["chunk_text"] for c in risk_chunks)


# --- the actual requirement: every chunk must fit the model's real token budget ---

def test_every_chunk_is_within_hard_token_limit_for_long_narrative_text():
    paragraph = "This is one paragraph of ordinary narrative text repeated to build length. "
    long_body = "\n".join([paragraph * 3 for _ in range(60)])
    text = "Item 1. Business\n" + long_body
    chunks = chunk_text(text)
    assert len(chunks) > 1
    for c in chunks:
        assert count_tokens(c["chunk_text"]) <= HARD_MAX_TOKENS


def test_token_dense_financial_numbers_stay_within_budget():
    """Numbers and punctuation tokenize far denser than prose (measured:
    a dollar figure can cost more tokens per character than plain text).
    A char-based budget that was safe for prose could silently blow the
    token limit here -- this is the actual bug PART A fixes."""
    number_heavy_paragraph = " ".join(
        f"${i * 1234567:,}.{i % 100:02d}" for i in range(1, 400)
    )
    text = "Item 7. MD&A\n" + number_heavy_paragraph
    chunks = chunk_text(text)
    assert len(chunks) > 1
    for c in chunks:
        assert count_tokens(c["chunk_text"]) <= HARD_MAX_TOKENS


def test_dense_punctuation_and_unusual_formatting_stays_within_budget():
    weird_paragraph = "; ".join(
        f"Item{i}.{i}.{i}(a)(iii)/Sec.{i}-{i}%" for i in range(1, 500)
    )
    text = "Item 1A. Risk Factors\n" + weird_paragraph
    chunks = chunk_text(text)
    for c in chunks:
        assert count_tokens(c["chunk_text"]) <= HARD_MAX_TOKENS


def test_financial_table_as_space_separated_cells_stays_within_budget():
    # Models table cells joined with the same separator extract_text()
    # produces (one cell per line, collapsed to a single long line here to
    # stress-test the no-sentence-boundary path).
    row = " ".join(f"{1000 + i} {2000 + i} {3000 + i}" for i in range(300))
    text = "Item 8. Financial Statements\n" + row
    chunks = chunk_text(text)
    for c in chunks:
        assert count_tokens(c["chunk_text"]) <= HARD_MAX_TOKENS


# --- oversized paragraph fallback chain --------------------------------------

def test_oversized_single_paragraph_with_sentences_is_split_on_sentence_boundaries():
    long_paragraph = "This is a distinct sentence with real content. " * 80  # one giant "paragraph", no \n
    text = "Item 1A. Risk Factors\n" + long_paragraph
    chunks = chunk_text(text)
    assert len(chunks) > 1
    for c in chunks:
        assert count_tokens(c["chunk_text"]) <= HARD_MAX_TOKENS
    assert all(c["section_label"] == "Item 1A. Risk Factors" for c in chunks)


def test_oversized_paragraph_with_no_sentence_boundaries_splits_on_words():
    # No periods/question marks/exclamation points anywhere -- forces the
    # word-boundary fallback path.
    long_paragraph = " ".join(f"word{i}" for i in range(2000))
    text = "Item 1A. Risk Factors\n" + long_paragraph
    chunks = chunk_text(text)
    assert len(chunks) > 1
    for c in chunks:
        assert count_tokens(c["chunk_text"]) <= HARD_MAX_TOKENS


def test_oversized_paragraph_with_no_boundaries_at_all_uses_hard_character_split():
    """Text without natural sentence OR word boundaries -- one giant
    unbroken run. Must still split safely, never silently truncate.
    Adjacent pieces deliberately repeat a small, clamped overlap for
    context (see _hard_character_split) -- that's intentional
    duplication, not data loss, so stripping the KNOWN overlap back out
    must reproduce the original blob exactly."""
    long_blob = "".join(str(i % 10) for i in range(6000))  # one 6000-char token, no spaces
    text = "Item 7. MD&A\n" + long_blob
    chunks = chunk_text(text)
    assert len(chunks) > 1
    for c in chunks:
        assert count_tokens(c["chunk_text"]) <= HARD_MAX_TOKENS

    clamp = MAX_SAFE_WORD_CHARS // 4
    texts = [c["chunk_text"] for c in chunks]
    reconstructed = texts[0] + "".join(piece[clamp:] for piece in texts[1:])
    assert reconstructed == long_blob


def test_wordpiece_unk_collapse_makes_count_tokens_unreliable_past_100_chars():
    """Pins the actual discovery this PART A pass is built around: BERT's
    WordPiece has max_input_chars_per_word=100 -- an unbroken run past
    that collapses to a single [UNK] token, making count_tokens() report
    a deceptively LOW number for an enormous blob. This is exactly why
    chunking can't rely on count_tokens alone for unbroken text."""
    just_under = "x" * 100
    just_over = "x" * 101
    way_over = "x" * 6000
    assert count_tokens(just_under) > 10  # real subword decomposition, many tokens
    assert count_tokens(just_over) == 3   # [CLS] [UNK] [SEP] -- collapsed, not decomposed
    assert count_tokens(way_over) == 3    # same 3 tokens regardless of how much longer it gets


def test_is_oversized_unit_catches_the_unk_collapse_blind_spot():
    """count_tokens alone would say a 6000-char unbroken blob "fits" in a
    440-token budget (it reports just 3 tokens) -- _is_oversized_unit must
    still flag it as needing further splitting."""
    blob = "x" * 6000
    assert count_tokens(blob) <= TARGET_TOKENS  # the deceptive low count
    assert _is_oversized_unit(blob, TARGET_TOKENS) is True  # caught anyway


def test_is_oversized_unit_does_not_over_fragment_normal_long_sentences():
    """The UNK-collapse guard must only fire for unbroken (no-whitespace)
    runs -- a long but completely normal multi-word sentence (every
    individual word well under 100 chars) must NOT be flagged just for
    exceeding MAX_SAFE_WORD_CHARS in total length."""
    normal_sentence = "This is a perfectly ordinary sentence " * 5  # ~195 chars, all real words
    assert len(normal_sentence) > MAX_SAFE_WORD_CHARS
    assert _is_oversized_unit(normal_sentence, TARGET_TOKENS) is False


def test_hard_character_split_pieces_never_exceed_max_safe_word_chars():
    blob = "7" * 3000
    text = "Item 7. MD&A\n" + blob
    chunks = chunk_text(text)
    for c in chunks:
        assert len(c["chunk_text"]) <= MAX_SAFE_WORD_CHARS


def test_chunk_indexes_remain_sequential_across_oversized_split():
    paragraph = "This is one paragraph of narrative text repeated to build length. "
    long_body = "\n".join([paragraph * 3 for _ in range(60)])
    text = "Item 1. Business\n" + long_body
    chunks = chunk_text(text)
    assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))


def test_section_label_preserved_across_oversized_split():
    long_paragraph = "A distinct sentence about risk. " * 80
    text = "Item 1A. Risk Factors\n" + long_paragraph
    chunks = chunk_text(text)
    assert all(c["section_label"] == "Item 1A. Risk Factors" for c in chunks)


def test_overlap_carries_tail_of_previous_chunk_into_next():
    paragraph = "Distinctive marker paragraph alpha bravo charlie. "
    long_body = "\n".join([paragraph * 5 for _ in range(50)])
    text = "Item 1. Business\n" + long_body
    chunks = chunk_text(text)
    assert len(chunks) > 1
    tail_of_first = chunks[0]["chunk_text"][-300:]
    assert tail_of_first[-20:] in chunks[1]["chunk_text"]


def test_test_does_not_use_an_oversized_allowed_overshoot():
    """Guard against weakening this suite later: the margin between
    TARGET_TOKENS and the model's real ceiling must stay meaningful, not
    be quietly widened to make failing cases pass."""
    assert HARD_MAX_TOKENS <= 500
    assert TARGET_TOKENS < HARD_MAX_TOKENS


def test_isolated_heading_with_no_body_is_dropped():
    text = "Item 1. Business\nItem 1A. Risk Factors\n" + ("Real risk content sentence. " * 20)
    chunks = chunk_text(text)
    assert not any(c["section_label"] == "Item 1. Business" for c in chunks)
    assert any(c["section_label"] == "Item 1A. Risk Factors" for c in chunks)


def test_every_chunk_traceable_to_index_and_section():
    text = "Item 1. Business\n" + ("Content sentence here. " * 25)
    chunks = chunk_text(text)
    for c in chunks:
        assert "chunk_index" in c
        assert "section_label" in c
        assert "chunk_text" in c
        assert isinstance(c["chunk_text"], str) and len(c["chunk_text"]) >= MIN_CHUNK_CHARS


# --- PART (follow-up): overlap must survive every fallback level, not just paragraphs ---

def test_overlap_present_across_oversized_single_paragraph_sentence_split():
    """A single long paragraph (no \\n at all) big enough to need the
    sentence-boundary fallback -- adjacent resulting chunks must still
    share overlap, not just paragraph-level flushes in _split_long_section."""
    sentence = "Distinctive marker sentence about operational risk exposure. "
    long_paragraph = sentence * 60  # one giant paragraph, zero newlines
    text = "Item 1A. Risk Factors\n" + long_paragraph
    chunks = chunk_text(text)
    assert len(chunks) > 1
    tail_of_first = chunks[0]["chunk_text"][-OVERLAP_CHARS:]
    assert tail_of_first[-20:] in chunks[1]["chunk_text"]


def test_overlap_present_across_word_boundary_fallback_split():
    long_paragraph = " ".join(f"word{i}" for i in range(2000))  # no sentence punctuation at all
    text = "Item 1A. Risk Factors\n" + long_paragraph
    chunks = chunk_text(text)
    assert len(chunks) > 1
    tail_of_first = chunks[0]["chunk_text"][-OVERLAP_CHARS:]
    assert tail_of_first[-20:] in chunks[1]["chunk_text"]


def test_overlap_present_across_hard_character_fallback_split():
    blob = "7" * 3000
    text = "Item 7. MD&A\n" + blob
    chunks = chunk_text(text)
    assert len(chunks) > 1
    # Hard-character overlap is clamped well below MAX_SAFE_WORD_CHARS to
    # guarantee forward progress -- check for that clamped amount, not
    # the full module-level OVERLAP_CHARS.
    clamp = MAX_SAFE_WORD_CHARS // 4
    tail_of_first = chunks[0]["chunk_text"][-clamp:]
    assert tail_of_first in chunks[1]["chunk_text"]


def test_hard_character_overlap_still_terminates_and_makes_progress():
    """Regression guard: a naive full-sized overlap carried into a tightly
    capped (<=80 char) piece could leave no room for new content, risking
    near-zero forward progress. Must still finish in a bounded number of
    chunks for a large blob, not stall."""
    blob = "9" * 20000
    text = "Item 7. MD&A\n" + blob
    chunks = chunk_text(text)
    # ~80 safe chars per piece minus a small overlap still nets real
    # progress per chunk -- this must produce well under 20000 chunks,
    # not one-chunk-per-character.
    assert 0 < len(chunks) < 1000


# --- PART (follow-up): preserve the REAL source separators, not a normalized joiner ---

def test_split_oversized_text_without_overlap_reproduces_input_exactly():
    """With overlap disabled, splitting must be byte-exact -- including
    whatever whitespace actually separated the sentences, not a fixed
    single-space joiner standing in for it."""
    sentence = "This is one ordinary sentence with real content in it. "
    text = (sentence * 15) + "\t" + (sentence * 15) + "  " + (sentence * 15)
    assert _is_oversized_unit(text, TARGET_TOKENS)  # confirm the test is actually exercising a split

    pieces = _split_oversized_text(text, TARGET_TOKENS, overlap_chars=0)
    assert "".join(pieces) == text


def test_oversized_text_preserves_tabs_and_double_spaces_through_chunk_text():
    """Same fidelity requirement, exercised through the public chunk_text
    API (sections -> paragraphs -> oversized fallback) rather than the
    internal helper directly."""
    sentence = "This is one ordinary sentence with real narrative content. "
    body = (sentence * 15) + "\t" + (sentence * 15) + "  " + (sentence * 15)
    text = "Item 1A. Risk Factors\n" + body
    chunks = chunk_text(text)
    assert len(chunks) >= 1
    combined = "".join(c["chunk_text"] for c in chunks)
    assert "\t" in combined
    assert "  " in combined


def test_meaningful_source_content_is_not_lost_when_splitting_preserves_separators():
    """A distinctive marker placed right at the tab/double-space boundary
    must survive into the output, proving content isn't silently dropped
    while fixing the separator-fidelity bug."""
    sentence = "This is one ordinary sentence with real narrative content. "
    body = (sentence * 15) + "MARKER-BEFORE-TAB.\tMARKER-AFTER-TAB." + (sentence * 15)
    text = "Item 1A. Risk Factors\n" + body
    chunks = chunk_text(text)
    combined = "".join(c["chunk_text"] for c in chunks)
    assert "MARKER-BEFORE-TAB." in combined
    assert "MARKER-AFTER-TAB." in combined


# --- PART (follow-up): restored preamble (text before the first Item heading) coverage ---

def test_text_before_first_heading_has_no_section_label():
    text = ("Cover page boilerplate text repeated many times. " * 10) + "\nItem 1. Business\n" + (
        "Real business narrative content goes here and continues on. " * 20
    )
    chunks = chunk_text(text)
    assert chunks[0]["section_label"] is None
    assert any(c["section_label"] == "Item 1. Business" for c in chunks)


def test_meaningful_preamble_text_is_retained_when_it_meets_the_min_content_rule():
    preamble = "This is substantial cover-page content that genuinely exceeds the minimum chunk size rule. " * 5
    text = preamble + "\nItem 1. Business\n" + ("Real business narrative content continues here. " * 20)
    chunks = chunk_text(text)
    preamble_chunks = [c for c in chunks if c["section_label"] is None]
    assert len(preamble_chunks) >= 1
    assert "substantial cover-page content" in preamble_chunks[0]["chunk_text"]


def test_short_preamble_boilerplate_fragment_is_still_filtered():
    """A short preamble fragment below MIN_CHUNK_CHARS must still be
    dropped, exactly like the existing isolated-heading rule -- restoring
    preamble coverage must not accidentally let tiny fragments through."""
    short_preamble = "Form 10-K"  # well under MIN_CHUNK_CHARS
    text = short_preamble + "\nItem 1. Business\n" + ("Real business narrative content continues here. " * 20)
    chunks = chunk_text(text)
    assert not any(c["section_label"] is None for c in chunks)
    assert any(c["section_label"] == "Item 1. Business" for c in chunks)
