"""Unit tests for pipeline/chunking.py -- section-aware splitting, size and
overlap, and the small-fragment filter. No network, no DB."""

from pipeline.chunking import MIN_CHUNK_CHARS, OVERLAP_CHARS, TARGET_CHUNK_CHARS, chunk_text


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


def test_text_before_first_heading_has_no_section_label():
    text = ("Cover page boilerplate text repeated many times. " * 10) + "\nItem 1. Business\n" + (
        "Real business narrative content goes here and continues on. " * 20
    )
    chunks = chunk_text(text)
    assert chunks[0]["section_label"] is None
    assert any(c["section_label"] == "Item 1. Business" for c in chunks)


def test_headings_split_into_distinct_sections():
    text = (
        "Item 1. Business\n" + ("Business content sentence. " * 30) + "\n"
        "Item 1A. Risk Factors\n" + ("Risk factor sentence. " * 30)
    )
    chunks = chunk_text(text)
    labels = {c["section_label"] for c in chunks}
    assert "Item 1. Business" in labels
    assert "Item 1A. Risk Factors" in labels
    # content from one section must not leak into the other's chunks
    business_chunks = [c for c in chunks if c["section_label"] == "Item 1. Business"]
    risk_chunks = [c for c in chunks if c["section_label"] == "Item 1A. Risk Factors"]
    assert all("Risk factor sentence" not in c["chunk_text"] for c in business_chunks)
    assert all("Business content sentence" not in c["chunk_text"] for c in risk_chunks)


def test_long_section_is_split_into_multiple_chunks_within_target_size():
    paragraph = "This is one paragraph of narrative text repeated to build length. "
    long_body = "\n".join([paragraph * 3 for _ in range(40)])  # well over TARGET_CHUNK_CHARS
    text = "Item 1. Business\n" + long_body
    chunks = chunk_text(text)
    assert len(chunks) > 1
    for c in chunks:
        # modest slack allowed for the paragraph that pushes a chunk over
        # the boundary before a new one starts, but should not balloon.
        assert len(c["chunk_text"]) <= TARGET_CHUNK_CHARS + 500
    # chunk_index is sequential across the whole document, not per-section
    assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))


def test_overlap_carries_tail_of_previous_chunk_into_next():
    paragraph = "Distinctive marker paragraph alpha bravo charlie. "
    long_body = "\n".join([paragraph * 5 for _ in range(50)])
    text = "Item 1. Business\n" + long_body
    chunks = chunk_text(text)
    assert len(chunks) > 1
    # the tail of chunk N should reappear at the start of chunk N+1
    tail_of_first = chunks[0]["chunk_text"][-OVERLAP_CHARS:]
    assert tail_of_first[-20:] in chunks[1]["chunk_text"]


def test_isolated_heading_with_no_body_is_dropped():
    text = "Item 1. Business\nItem 1A. Risk Factors\n" + ("Real risk content sentence. " * 20)
    chunks = chunk_text(text)
    # "Item 1. Business" has no body before the next heading -- must not
    # produce a near-empty chunk.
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
