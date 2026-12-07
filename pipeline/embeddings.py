"""Local embedding model wrapper -- BAAI/bge-small-en-v1.5 via
sentence-transformers. Runs entirely on CPU, no Anthropic or any paid API.

Model weights (~130MB) download once to the standard HuggingFace cache
(~/.cache/huggingface/hub by default, or $HF_HOME if set) the first time
this process embeds anything; every call after that -- including in later
runs -- loads from that local cache, no network. Within a single process,
the model is loaded once (module-level singleton guarded by a lock), not
once per document or per chunk.

bge's documented asymmetric usage: queries get a retrieval instruction
prefix; passages/documents do not get that prefix, but DO get their
section heading prepended (build_passage_input) so the embedded vector
reflects topic context the heading carries that the body text alone
might not restate -- see tests/test_embeddings.py for a case where a
chunk body on its own could plausibly match either of two sections, but
disambiguates correctly once the heading is included. chunk_text as
stored/displayed is never modified by this -- only the text handed to the
embedding model is. Vectors are L2-normalized (normalize_embeddings=True)
so plain cosine similarity -- and pgvector's `vector_cosine_ops` -- are
directly comparable across every stored vector.
"""

import logging
import threading
from typing import List, Optional

logger = logging.getLogger(__name__)

MODEL_NAME = "BAAI/bge-small-en-v1.5"
EMBEDDING_DIM = 384
QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "

_model = None
_model_lock = threading.Lock()


def _get_model():
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:  # re-check inside the lock (double-checked locking)
                from sentence_transformers import SentenceTransformer

                logger.info("loading embedding model %s (cached locally after first download)", MODEL_NAME)
                _model = SentenceTransformer(MODEL_NAME)
    return _model


def build_passage_input(section_label: Optional[str], chunk_text: str) -> str:
    """What actually gets embedded for a chunk: section heading + body, so
    retrieval can match on the topic context the heading carries. The
    stored/displayed chunk_text is never touched -- only this derived
    string, built right before the embed_passages() call, differs from it.
    Skips prepending when the body already starts with the heading
    (common for the first chunk of a section) to avoid a pointless
    duplicate line."""
    if not section_label:
        return chunk_text
    label = section_label.strip()
    if not label:
        return chunk_text
    if chunk_text.strip().lower().startswith(label.lower()):
        return chunk_text
    return f"{label}\n{chunk_text}"


def embed_passages(texts: List[str]) -> List[List[float]]:
    """Embeddings for document chunks -- no instruction prefix (bge's own
    recommendation: passages are embedded as-is; only queries get one)."""
    if not texts:
        return []
    model = _get_model()
    vectors = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return [v.tolist() for v in vectors]


def embed_query(text: str) -> List[float]:
    """Embedding for a search query, with bge's recommended retrieval
    instruction prefix."""
    model = _get_model()
    vector = model.encode([QUERY_INSTRUCTION + text], normalize_embeddings=True, show_progress_bar=False)[0]
    return vector.tolist()


def to_pgvector_literal(vector: List[float]) -> str:
    """psycopg has no built-in adapter for pgvector's `vector` type; the
    documented, verified-working approach is a bracketed literal cast with
    `::vector` in the SQL, not a Python list passed directly."""
    return "[" + ",".join(f"{x:.8f}" for x in vector) + "]"
