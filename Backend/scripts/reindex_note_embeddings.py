"""Resume-safe backfill for Gemini note embeddings.

Run from the backend directory:
    python -m scripts.reindex_note_embeddings --dry-run
    python -m scripts.reindex_note_embeddings

The command only updates note_embeddings. It never changes note content or
database schema. A failed note can be retried by running the command again.
"""

from __future__ import annotations

import argparse
import logging
import os
from typing import Any
from uuid import UUID

from sqlalchemy import func

from app.config.db_config import SessionLocal
from app.models.Note_Link_Model import NoteLink  # noqa: F401 — register all ORM tables
from app.models.Note_Embedding_Model import NoteEmbedding
from app.models.Note_Model import Note
from app.models.Note_Tag_Model import NoteTag  # noqa: F401 — register the note_tags table
from app.models.Refresh_Token_Model import Refresh_Token  # noqa: F401 — register all ORM models
from app.models.Tag_Model import Tag  # noqa: F401 — resolve Note/Tag relationships
from app.models.User_Model import User  # noqa: F401 — register all ORM models
from app.services.embedding_service import (
    EMBEDDING_MODEL_NAME,
    chunk_note,
    upsert_note_embeddings,
)

logger = logging.getLogger("reindex_note_embeddings")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Rebuild missing Gemini 768-dimensional note embeddings.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Count notes needing work without calling Gemini or writing to the database.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-embed notes even when their current Gemini chunk count is complete.",
    )
    parser.add_argument(
        "--page-size",
        type=int,
        default=100,
        help="Number of note rows to read at a time (default: 100).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum notes to scan; useful for a small live smoke run.",
    )
    return parser


def _current_chunk_count(db: Any, note_id: UUID) -> int:
    count = (
        db.query(func.count(NoteEmbedding.note_embedding_id))
        .filter(
            NoteEmbedding.note_id == note_id,
            NoteEmbedding.embedding_model == EMBEDDING_MODEL_NAME,
        )
        .scalar()
    )
    return int(count or 0)


def reindex_notes(
    *,
    dry_run: bool = False,
    force: bool = False,
    page_size: int = 100,
    limit: int | None = None,
) -> dict[str, int]:
    if page_size < 1:
        raise ValueError("page_size must be at least 1")
    if limit is not None and limit < 1:
        raise ValueError("limit must be at least 1")
    if not dry_run and not os.getenv("GEMINI_API_KEY", "").strip():
        raise RuntimeError("GEMINI_API_KEY is required to generate note embeddings")

    stats = {"scanned": 0, "needed": 0, "reindexed": 0, "already_current": 0, "empty": 0, "failed": 0}
    last_note_id: UUID | None = None
    db = SessionLocal()
    try:
        while limit is None or stats["scanned"] < limit:
            query = db.query(Note.note_id, Note.user_id, Note.title, Note.content).order_by(Note.note_id)
            if last_note_id is not None:
                query = query.filter(Note.note_id > last_note_id)
            remaining = page_size if limit is None else min(page_size, limit - stats["scanned"])
            rows = query.limit(remaining).all()
            if not rows:
                break

            # Save the cursor before commits expire any ORM state.
            last_note_id = rows[-1].note_id
            for note_id, user_id, title, content in rows:
                stats["scanned"] += 1
                chunks = chunk_note(title, content)
                if not chunks:
                    stats["empty"] += 1
                    continue

                current_count = _current_chunk_count(db, note_id)
                if not force and current_count == len(chunks):
                    stats["already_current"] += 1
                    continue

                stats["needed"] += 1
                if dry_run:
                    continue

                try:
                    upsert_note_embeddings(note_id, user_id, title, content, db)
                    stats["reindexed"] += 1
                    logger.info("Reindexed note_id=%s (%d chunks)", note_id, len(chunks))
                except Exception:
                    stats["failed"] += 1
                    logger.exception("Reindex failed for note_id=%s; it can be retried", note_id)
        return stats
    finally:
        db.close()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = _parser().parse_args()
    try:
        stats = reindex_notes(
            dry_run=args.dry_run,
            force=args.force,
            page_size=args.page_size,
            limit=args.limit,
        )
    except (RuntimeError, ValueError) as exc:
        logger.error("%s", exc)
        return 2

    logger.info(
        "Reindex summary: scanned=%d needed=%d reindexed=%d already_current=%d empty=%d failed=%d%s",
        stats["scanned"],
        stats["needed"],
        stats["reindexed"],
        stats["already_current"],
        stats["empty"],
        stats["failed"],
        " (dry run; no writes performed)" if args.dry_run else "",
    )
    return 1 if stats["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
