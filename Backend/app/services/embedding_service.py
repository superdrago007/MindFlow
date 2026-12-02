"""
embedding_service.py

Handles everything between a saved note and a row in note_embeddings:
  - generating document and query embeddings with Gemini
  - extracting plain text from Tiptap/ProseMirror JSONB
  - chunking along block boundaries (whole note if short enough)
  - embedding and upserting into note_embeddings
  - the background-task wrapper called from note_service

Gemini's retrieval task types distinguish stored note chunks from search
queries. Both must use the same model and output dimensionality.
"""

import asyncio
import logging
import math
import os
import uuid
from typing import Any

from langchain_google_genai import GoogleGenerativeAIEmbeddings
from sqlalchemy.orm import Session

from app.config.db_config import SessionLocal
from app.models.Note_Embedding_Model import NoteEmbedding
from app.models.Note_Model import Note

logger = logging.getLogger(__name__)

# Chunking thresholds
_CONTENT_CHUNK_WORDS = 200
_CONTENT_CHUNK_OVERLAP_WORDS = 50
EMBEDDING_MODEL_NAME = "models/gemini-embedding-001"
EMBEDDING_DIMENSION = 768

_embedding_client: GoogleGenerativeAIEmbeddings | None = None


def _get_embedding_client() -> GoogleGenerativeAIEmbeddings:
    """Create and reuse the Gemini embeddings client without loading local weights."""
    global _embedding_client
    if _embedding_client is None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set")

        _embedding_client = GoogleGenerativeAIEmbeddings(
            model=EMBEDDING_MODEL_NAME,
            google_api_key=api_key,
        )
    return _embedding_client


# ---------------------------------------------------------------------------
# Tiptap/ProseMirror text extraction
# ---------------------------------------------------------------------------

def _node_type(node: dict) -> str:
    return node.get("type", "")


def _inline_text(node: dict) -> str:
    """Recursively pull plain text out of an inline node tree."""
    if _node_type(node) == "text":
        return node.get("text", "")
    fragments = []
    for child in node.get("content", []):
        fragments.append(_inline_text(child))
    return "".join(fragments)


def _extract_blocks(doc: Any) -> list[dict]:
    """
    Walk the Tiptap doc and return a flat list of blocks, each with:
      - "heading": nearest heading text above this block (or None)
      - "text": plain text of this block
    This structure is what the chunker uses.
    """
    if not isinstance(doc, dict):
        return []

    blocks = []
    current_heading: str | None = None

    for node in doc.get("content", []):
        ntype = _node_type(node)

        if ntype == "heading":
            text = _inline_text(node).strip()
            if text:
                current_heading = text
                blocks.append({"heading": None, "text": text})

        elif ntype in ("paragraph", "bulletList", "orderedList", "taskList", "blockquote", "codeBlock"):
            text = _inline_text(node).strip()
            if text:
                blocks.append({"heading": current_heading, "text": text})

    return blocks


def extract_plain_text(tiptap_doc: Any) -> str:
    """Flat plain text of the whole note — used for word-count check."""
    return " ".join(b["text"] for b in _extract_blocks(tiptap_doc))


# ---------------------------------------------------------------------------
# Chunking
# ---------------------------------------------------------------------------

def _chunk_words(text: str, chunk_size: int, overlap: int) -> list[str]:
    words = text.split()
    if not words:
        return []

    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than 0")

    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be at least 0 and less than chunk_size")

    chunks: list[str] = []
    step = chunk_size - overlap

    for start in range(0, len(words), step):
        chunk = words[start : start + chunk_size]
        if not chunk:
            break

        chunks.append(" ".join(chunk))
        if start + chunk_size >= len(words):
            break

    return chunks


def chunk_note(title_doc: Any, content_doc: Any) -> list[str]:
    """
    Returns a list of chunk strings ready to be embedded.

    Chunk 0 is always the title on its own. A query like "what's in my
    Bank Names note" is really a lookup by name, and a title diluted inside
    a block of proper-noun-heavy content (or, on long notes, orphaned as a
    side effect of the merge buffer) won't match that query reliably. Giving
    the title a clean, standalone vector fixes both.

    Content chunks come after as 200-word sliding windows with 50 words
    of overlap between adjacent chunks.
    """
    title_text = _inline_text(title_doc).strip() if isinstance(title_doc, dict) else ""
    blocks = _extract_blocks(content_doc)
    all_text = " ".join(b["text"] for b in blocks)

    if not title_text and not all_text.strip():
        return []

    chunks: list[str] = []

    if title_text:
        chunks.append(f"Note titled '{title_text}'")

    if not all_text.strip():
        return chunks

    chunks.extend(_chunk_words(all_text, _CONTENT_CHUNK_WORDS, _CONTENT_CHUNK_OVERLAP_WORDS))
    return chunks


# ---------------------------------------------------------------------------
# Core upsert — delete old rows, insert new ones
# ---------------------------------------------------------------------------

def _embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []

    client = _get_embedding_client()
    vectors: list[list[float]] = []
    # Gemini accepts at most 100 texts per embedding request.
    for start in range(0, len(texts), 100):
        batch = texts[start : start + 100]
        vectors.extend(
            client.embed_documents(
                batch,
                task_type="RETRIEVAL_DOCUMENT",
                output_dimensionality=EMBEDDING_DIMENSION,
            )
        )

    if len(vectors) != len(texts):
        raise RuntimeError(f"Gemini returned {len(vectors)} embeddings for {len(texts)} input texts")
    return [_normalize_embedding(vector) for vector in vectors]


def _normalize_embedding(vector: list[float]) -> list[float]:
    """Validate and L2-normalize a reduced-dimension Gemini embedding."""
    if len(vector) != EMBEDDING_DIMENSION:
        raise RuntimeError(
            f"Gemini returned an embedding with dimension {len(vector)}; "
            f"expected {EMBEDDING_DIMENSION}"
        )

    values = [float(value) for value in vector]
    if not all(math.isfinite(value) for value in values):
        raise RuntimeError("Gemini returned a non-finite embedding value")

    norm = math.sqrt(math.fsum(value * value for value in values))
    if norm == 0:
        raise RuntimeError("Gemini returned a zero-length embedding")
    return [value / norm for value in values]


def embed_query(question: str) -> list[float]:
    """Embed a search query in the same Gemini vector space as note chunks."""
    vector = _get_embedding_client().embed_query(
        question.strip(),
        task_type="RETRIEVAL_QUERY",
        output_dimensionality=EMBEDDING_DIMENSION,
    )
    return _normalize_embedding(vector)


def upsert_note_embeddings(note_id: uuid.UUID, user_id: int, title_doc: Any, content_doc: Any, db: Session) -> None:
    """
    Delete this note's existing embeddings, then embed and insert fresh ones.
    Called synchronously — always run inside asyncio.to_thread / run_in_threadpool
    so it doesn't block the event loop.
    """
    try:
        chunks = chunk_note(title_doc, content_doc)
        if not chunks:
            db.query(NoteEmbedding).filter(NoteEmbedding.note_id == note_id).delete(synchronize_session=False)
            db.commit()
            logger.info("note_id=%s produced no chunks — cleared stale embeddings", note_id)
            return

        # Generate first, before opening a database write transaction. If Gemini
        # fails, previously indexed chunks remain available for retrieval.
        vectors = _embed_texts(chunks)

        # Replace any old-model or stale chunks only after generation succeeds.
        db.query(NoteEmbedding).filter(NoteEmbedding.note_id == note_id).delete(synchronize_session=False)

        for idx, (chunk_text, vector) in enumerate(zip(chunks, vectors)):
            db.add(
                NoteEmbedding(
                    note_id=note_id,
                    user_id=user_id,
                    chunk_index=idx,
                    chunk_text=chunk_text,
                    embedding_model=EMBEDDING_MODEL_NAME,
                    embedding=vector,
                )
            )

        db.commit()
        logger.info("Upserted %d chunk(s) for note_id=%s", len(chunks), note_id)

    except Exception:
        db.rollback()
        logger.exception("Failed to upsert embeddings for note_id=%s", note_id)
        raise


# ---------------------------------------------------------------------------
# Background task wrapper — called from note_service after a successful save
# ---------------------------------------------------------------------------

def upsert_saved_note_embeddings(note_id: uuid.UUID, user_id: int) -> None:
    """
    Re-load the committed note, then rebuild its embeddings.
    """
    db = SessionLocal()
    try:
        note = (
            db.query(Note)
            .filter(Note.note_id == note_id, Note.user_id == user_id)
            .first()
        )
        if note is None:
            logger.warning("Skipping embedding for missing note_id=%s user_id=%s", note_id, user_id)
            return

        upsert_note_embeddings(note.note_id, user_id, note.title, note.content, db)
    finally:
        db.close()


async def embed_saved_note_in_background(note_id: uuid.UUID, user_id: int) -> None:
    """
    Runs saved-note embedding in a worker thread so note saves stay responsive.
    """
    try:
        await asyncio.to_thread(upsert_saved_note_embeddings, note_id, user_id)
    except Exception:
        # Embedding failure must never surface to the user — the note is
        # already saved. Log and move on.
        logger.exception("Background embedding failed for note_id=%s — note saved but not indexed", note_id)


def _upsert_payload_note_embeddings(note_id: uuid.UUID, user_id: int, title_doc: Any, content_doc: Any) -> None:
    db = SessionLocal()
    try:
        upsert_note_embeddings(note_id, user_id, title_doc, content_doc, db)
    finally:
        db.close()


async def embed_note_in_background(note_id: uuid.UUID, user_id: int, title_doc: Any, content_doc: Any) -> None:
    """
    Creates its own DB session (since the request session will be closed
    by the time this runs) and runs the blocking embedding request in a
    thread so it doesn't stall the event loop.
    """
    try:
        await asyncio.to_thread(_upsert_payload_note_embeddings, note_id, user_id, title_doc, content_doc)
    except Exception:
        # Embedding failure must never surface to the user — the note is
        # already saved. Log and move on.
        logger.exception("Background embedding failed for note_id=%s — note saved but not indexed", note_id)
