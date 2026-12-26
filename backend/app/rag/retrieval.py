"""Policy chunk retrieval for RecoverAI RAG.

Reads the persisted ChromaDB policy collection (built by app.rag.ingestion)
and returns the top-k most similar policy chunks for a query, with source_doc,
section, distance, and a normalized similarity score.

All retrieved content is synthetic merchant policy text for RecoverAI
evaluation; it is never official Razorpay policy.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from app.rag.ingestion import (
    COLLECTION_NAME,
    DEFAULT_PERSIST_DIR,
    _load_model,
    get_chroma_client,
)

RetrievedChunk = dict[str, Any]

_collection: Any = None


def persist_dir() -> Path:
    """Resolve the ChromaDB persistence directory from env or default."""
    return Path(os.getenv("CHROMA_PERSIST_DIR", str(DEFAULT_PERSIST_DIR)))


def reset_cache() -> None:
    """Drop the cached collection handle (safe after re-ingestion).

    The shared PersistentClient is intentionally kept alive: closing or
    recreating clients on the same path triggers SQLite lock errors.
    """
    global _collection
    _collection = None


def get_collection() -> Any:
    """Return the ChromaDB policy collection handle via the shared client."""
    global _collection
    if _collection is None:
        _collection = get_chroma_client(persist_dir()).get_collection(COLLECTION_NAME)
    return _collection


def _similarity_from_distance(distance: float) -> float:
    """Convert cosine-space ChromaDB distance to a [0, 1] similarity."""
    return max(0.0, min(1.0, 1.0 - distance / 2.0))


def retrieve_policies(query: str, top_k: int = 3) -> list[RetrievedChunk]:
    """Return the top-k policy chunks most similar to ``query``.

    Each result dict carries: text, source_doc, section, distance, similarity.
    Raises RuntimeError when the collection has not been ingested yet.
    """
    if top_k < 1:
        raise ValueError("top_k must be >= 1")

    try:
        collection = get_collection()
    except Exception as exc:  # chroma raises when the collection is missing
        raise RuntimeError(
            "Policy collection not found; run `python -m app.rag.ingestion` first"
        ) from exc

    query_embedding = _load_model().encode(
        [query], show_progress_bar=False, normalize_embeddings=True
    )[0].tolist()

    result = collection.query(
        query_embeddings=[query_embedding],
        n_results=top_k,
        include=["documents", "metadatas", "distances"],
    )

    documents = result.get("documents") or [[]]
    metadatas = result.get("metadatas") or [[]]
    distances = result.get("distances") or [[]]

    retrieved: list[RetrievedChunk] = []
    for text, metadata, distance in zip(documents[0], metadatas[0], distances[0]):
        retrieved.append(
            {
                "text": text,
                "source_doc": metadata.get("source_doc"),
                "section": metadata.get("section"),
                "distance": float(distance),
                "similarity": _similarity_from_distance(float(distance)),
            }
        )
    return retrieved
