"""Policy corpus ingestion for RecoverAI RAG.

Loads the six synthetic merchant policy markdown files from
``backend/data/policies/``, splits them by Markdown ``##`` section headings
(preserving source_doc and section metadata on every chunk), embeds each chunk
locally with sentence-transformers/all-MiniLM-L6-v2, and persists the chunks
to a ChromaDB collection.

Idempotency: each run drops and recreates the collection before adding
chunks, so re-running ingestion replaces the collection cleanly and never
duplicates chunks.

The policy corpus is SYNTHETIC merchant policy content drafted for RecoverAI
evaluation. It is not official Razorpay policy and must never be labeled as
such in any retrieval output or report.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Callable

POLICIES_DIR = Path(__file__).resolve().parents[2] / "data" / "policies"
COLLECTION_NAME = "policy_chunks"
DEFAULT_PERSIST_DIR = Path(__file__).resolve().parents[2] / "data" / "chroma_db"
MODEL_NAME = "all-MiniLM-L6-v2"

SECTION_HEADING_PATTERN = re.compile(r"^##\s+(?P<title>.+?)\s*$", re.MULTILINE)

PolicyChunk = dict[str, str]


def persist_dir() -> Path:
    """Resolve the ChromaDB persistence directory from env or default."""
    return Path(os.getenv("CHROMA_PERSIST_DIR", str(DEFAULT_PERSIST_DIR)))


def _load_model() -> Any:
    """Load (and cache) the local sentence-transformers embedding model."""
    global _MODEL
    if _MODEL is None:
        from sentence_transformers import SentenceTransformer

        _MODEL = SentenceTransformer(MODEL_NAME)
    return _MODEL


_MODEL: Any = None

_chroma_clients: dict[str, Any] = {}


def get_chroma_client(target_dir: Path | str) -> Any:
    """Return a per-path cached ChromaDB PersistentClient.

    One client per persistence path is essential: opening a second
    PersistentClient on the same path (for example ingestion after retrieval)
    causes SQLite lock errors during collection deletion.
    """
    key = str(Path(target_dir).resolve())
    client = _chroma_clients.get(key)
    if client is None:
        import chromadb
        from chromadb.config import Settings

        client = chromadb.PersistentClient(
            path=key, settings=Settings(anonymized_telemetry=False)
        )
        _chroma_clients[key] = client
    return client



def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower())
    return slug.strip("-") or "section"


def load_policy_chunks(policies_dir: Path = POLICIES_DIR) -> list[PolicyChunk]:
    """Read every policy .md file and split it into header-delimited chunks.

    Each chunk carries: source_doc (file stem), section (## heading text),
    and the section body text including its heading so retrieved chunks are
    self-contained rules.
    """
    if not policies_dir.is_dir():
        raise FileNotFoundError(f"Policy directory not found: {policies_dir}")

    chunks: list[PolicyChunk] = []
    markdown_files = sorted(policies_dir.glob("*.md"))
    if not markdown_files:
        raise FileNotFoundError(f"No .md policy files found in {policies_dir}")

    for path in markdown_files:
        source_doc = path.stem
        raw_text = path.read_text(encoding="utf-8")

        matches = list(SECTION_HEADING_PATTERN.finditer(raw_text))
        if not matches:
            raise ValueError(
                f"Policy file {path.name} has no '##' section headings; "
                "cannot chunk by headers"
            )

        # Preamble (title + synthetic notice) becomes an Overview chunk.
        preamble = raw_text[: matches[0].start()].strip()
        chunks.append(
            {
                "source_doc": source_doc,
                "section": "Overview",
                "text": preamble,
            }
        )

        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(raw_text)
            section_title = match.group("title").strip()
            body = raw_text[match.start() : end].strip()
            chunks.append(
                {
                    "source_doc": source_doc,
                    "section": section_title,
                    "text": body,
                }
            )

    return chunks


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Embed texts locally with all-MiniLM-L6-v2 (L2-normalized vectors)."""
    model = _load_model()
    embeddings = model.encode(texts, show_progress_bar=False, normalize_embeddings=True)
    return [vector.tolist() for vector in embeddings]


def ingest_policies(
    policies_dir: Path = POLICIES_DIR,
    chroma_persist_dir: Path | None = None,
    *,
    embedder: Callable[[list[str]], list[list[float]]] | None = None,
) -> dict[str, Any]:
    """(Re)build the ChromaDB policy collection from the policy corpus.

    Replaces the collection wholesale, guaranteeing idempotent runs with a
    stable chunk count and unique chunk ids.
    """
    import chromadb  # noqa: F401 - retained for explicitness of the backend
    from chromadb.config import Settings  # noqa: F401

    target_dir = chroma_persist_dir or persist_dir()
    chunks = load_policy_chunks(policies_dir)
    texts = [chunk["text"] for chunk in chunks]
    embeddings = (embedder or embed_texts)(texts)

    client = get_chroma_client(target_dir)
    try:
        client.delete_collection(COLLECTION_NAME)
    except Exception:
        pass  # collection absent on first run; nothing to drop
    collection = client.get_or_create_collection(
        name=COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )

    # The recreated collection has a new internal id; drop any cached handle in
    # the retrieval layer so later queries resolve the fresh collection.
    from app.rag import retrieval as _retrieval

    _retrieval.reset_cache()

    ids = [f"{chunk['source_doc']}::{_slugify(chunk['section'])}" for chunk in chunks]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate chunk ids derived from policy sections")

    collection.add(
        ids=ids,
        embeddings=embeddings,
        documents=texts,
        metadatas=[
            {"source_doc": chunk["source_doc"], "section": chunk["section"]}
            for chunk in chunks
        ],
    )

    stored = collection.count()
    if stored != len(chunks):
        raise AssertionError(f"ChromaDB stored {stored} chunks, expected {len(chunks)}")

    per_doc: dict[str, int] = {}
    for chunk in chunks:
        per_doc[chunk["source_doc"]] = per_doc.get(chunk["source_doc"], 0) + 1
    return {
        "policy_files": len(list(policies_dir.glob('*.md'))),
        "chunks": len(chunks),
        "stored_chunks": stored,
        "chunks_per_doc": per_doc,
        "persist_dir": str(target_dir),
    }


def main() -> None:
    """CLI entry point: python -m app.rag.ingestion"""
    result = ingest_policies()
    print(
        "Ingested synthetic merchant policies (not official Razorpay policy): "
        f"{result['policy_files']} files, {result['chunks']} chunks stored in "
        f"{result['persist_dir']}"
    )
    for source_doc, count in sorted(result["chunks_per_doc"].items()):
        print(f"  {source_doc}: {count} chunks")


if __name__ == "__main__":
    main()
