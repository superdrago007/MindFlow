-- One-time upgrade for an existing note_embeddings table whose embedding
-- column is vector(384). This clears only old generated vectors; note data
-- remains untouched and must be re-embedded after this change.
-- Run against the database before deploying the Gemini embedding code.

BEGIN;

CREATE EXTENSION IF NOT EXISTS vector;

DROP INDEX IF EXISTS ix_note_embeddings_embedding_hnsw;
DELETE FROM note_embeddings;

ALTER TABLE note_embeddings
    ALTER COLUMN embedding TYPE vector(768)
    USING NULL::vector(768);

CREATE INDEX IF NOT EXISTS ix_note_embeddings_embedding_hnsw
    ON note_embeddings
    USING hnsw (embedding vector_cosine_ops);

COMMIT;
