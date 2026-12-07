"""Tests for pipeline/embeddings.py against the REAL local model -- not
mocked. The model is small (~130MB) and runs on CPU; after the first
download (cached by sentence-transformers/huggingface_hub) these run with
no network access. No Anthropic or any paid API is touched anywhere here.
"""

import numpy as np

from pipeline.embeddings import EMBEDDING_DIM, embed_passages, embed_query, to_pgvector_literal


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
