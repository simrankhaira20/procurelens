"""Tests for pipeline/embeddings.py against the REAL local model -- not
mocked. The model is small (~130MB) and runs on CPU; after the first
download (cached by sentence-transformers/huggingface_hub) these run with
no network access. No Anthropic or any paid API is touched anywhere here.
"""

import numpy as np

from pipeline.embeddings import (
    EMBEDDING_DIM,
    build_passage_input,
    embed_passages,
    embed_query,
    to_pgvector_literal,
)


def test_embedding_dimension_is_384():
    vectors = embed_passages(["A short piece of text."])
    assert len(vectors) == 1
    assert len(vectors[0]) == 384
    assert EMBEDDING_DIM == 384


def test_embeddings_are_l2_normalized():
    vectors = embed_passages(["Some sample passage text for normalization check."])
    norm = np.linalg.norm(vectors[0])
    assert abs(norm - 1.0) < 1e-4


def test_query_embedding_is_also_384_dim_and_normalized():
    vector = embed_query("What are the company's main risk factors?")
    assert len(vector) == 384
    assert abs(np.linalg.norm(vector) - 1.0) < 1e-4


def test_empty_passage_list_returns_empty_list():
    assert embed_passages([]) == []


def test_similar_texts_are_closer_than_unrelated_texts():
    """Sanity check that the model is actually doing something meaningful,
    not just returning constant/degenerate vectors."""
    base = embed_passages(["The company's revenue grew significantly this fiscal year."])[0]
    similar = embed_passages(["Revenue increased substantially during the fiscal year."])[0]
    unrelated = embed_passages(["The cafeteria menu changed to include more vegetarian options."])[0]

    def cosine(a, b):
        a, b = np.array(a), np.array(b)
        return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))

    assert cosine(base, similar) > cosine(base, unrelated)


def test_batch_embedding_matches_individual_embedding():
    texts = ["First passage.", "Second passage."]
    batch = embed_passages(texts)
    individual_first = embed_passages([texts[0]])[0]
    assert np.allclose(batch[0], individual_first, atol=1e-5)


def test_to_pgvector_literal_format():
    literal = to_pgvector_literal([0.1, -0.2, 0.3])
    assert literal.startswith("[") and literal.endswith("]")
    assert literal.count(",") == 2


# --- build_passage_input: section context in passage embeddings (PART A.3) ---

def test_build_passage_input_prepends_section_label():
    result = build_passage_input("Item 1A. Risk Factors", "We face many risks.")
    assert result == "Item 1A. Risk Factors\nWe face many risks."


def test_build_passage_input_does_not_duplicate_heading_already_in_body():
    body = "Item 1A. Risk Factors\nWe face many risks."
    result = build_passage_input("Item 1A. Risk Factors", body)
    assert result == body  # not prefixed a second time
    assert result.count("Item 1A. Risk Factors") == 1


def test_build_passage_input_unchanged_when_no_section_label():
    body = "Some body text with no heading."
    assert build_passage_input(None, body) == body
    assert build_passage_input("", body) == body


def test_chunk_text_is_not_mutated_by_build_passage_input():
    """The stored/displayed chunk_text must stay exactly as chunking
    produced it -- only the string handed to the embedding model differs."""
    body = "We face many risks."
    original = body
    build_passage_input("Item 1A. Risk Factors", body)
    assert body == original


def test_section_context_actually_changes_the_embedded_vector():
    """Proves section context is genuinely included in the embedding
    input, not just concatenated and ignored: the SAME generic body text,
    embedded under two different headings, must produce different
    vectors -- and the heading must measurably shift which query it's
    closest to."""
    generic_body = "We face numerous challenges that could adversely affect our operations and results."

    cyber_input = build_passage_input("Item 1C. Cybersecurity", generic_body)
    facilities_input = build_passage_input("Properties and Employee Facilities", generic_body)
    assert cyber_input != facilities_input  # different embedding inputs

    cyber_vec, facilities_vec = embed_passages([cyber_input, facilities_input])
    plain_vec = embed_passages([generic_body])[0]
    assert cyber_vec != plain_vec  # heading measurably changed the vector
    assert facilities_vec != plain_vec
    assert cyber_vec != facilities_vec  # and differently per heading

    query_vec = np.array(embed_query("cybersecurity data breach risk"))

    def cosine(a, b):
        a, b = np.array(a), np.array(b)
        return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))

    assert cosine(query_vec, np.array(cyber_vec)) > cosine(query_vec, np.array(facilities_vec))


def test_passage_input_with_realistic_long_label_stays_under_model_ceiling():
    """Regression for the actual gap found reprocessing the real corpus:
    chunking.py sizes chunk_text alone to HARD_MAX_TOKENS, but
    build_passage_input adds the heading on top -- a body right at the
    body ceiling, plus the longest real heading seen in the corpus, must
    still land under the model's real 512-token max_seq_length."""
    from pipeline.chunking import HARD_MAX_TOKENS, MAX_SEQ_TOKENS, count_tokens

    longest_real_label = (
        "ITEM 5. MARKET FOR REGISTRANT'S COMMON EQUITY, RELATED STOCKHOLDER "
        "MATTERS, AND ISSUER PURCHASES OF EQUITY SECURITIES"
    )
    body_at_ceiling = "risk disclosure sentence. " * 80  # pack well past HARD_MAX_TOKENS before truncating
    while count_tokens(body_at_ceiling) > HARD_MAX_TOKENS:
        body_at_ceiling = body_at_ceiling[: -len("risk disclosure sentence. ")]

    passage_input = build_passage_input(longest_real_label, body_at_ceiling)
    assert count_tokens(passage_input) <= MAX_SEQ_TOKENS
