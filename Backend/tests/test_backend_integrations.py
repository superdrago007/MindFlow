from __future__ import annotations

import asyncio
import math
import os
import unittest
from copy import deepcopy
from typing import NamedTuple
from unittest.mock import patch
from uuid import uuid4

import redis
from fastapi import HTTPException

# Supply inert URLs before importing modules that construct clients/engines.
os.environ["DATABASE_URL"] = "postgresql://test_user:test_password@localhost:5432/test_db"
os.environ["REDIS_URL"] = "rediss://default:test_token@localhost:6379/0"
os.environ["GEMINI_API_KEY"] = "test-gemini-key"
os.environ.pop("RENDER", None)

from app.config.db_config import build_database_url
from app.config.redis_config import get_redis_client, validate_redis_url
from app.models.Note_Embedding_Model import NoteEmbedding
from app.routers import forgot_password_router
from app.services import embedding_service
from scripts import reindex_note_embeddings
from app.schemas.Forgot_password_schema import (
    ForgotPasswordEmailRequest,
    ForgotPasswordResetRequest,
    ForgotPasswordVerifyOtpRequest,
)


class DatabaseUrlTests(unittest.TestCase):
    def test_supabase_url_uses_psycopg2_and_tls(self) -> None:
        url = build_database_url(
            "postgres://user:password@aws-0-region.pooler.supabase.com:5432/postgres"
        )
        self.assertEqual(url.drivername, "postgresql+psycopg2")
        self.assertEqual(url.query["sslmode"], "require")
        self.assertEqual(url.port, 5432)

    def test_existing_strong_ssl_mode_is_preserved(self) -> None:
        url = build_database_url(
            "postgresql://user:password@pooler.example:5432/postgres?sslmode=verify-full"
        )
        self.assertEqual(url.query["sslmode"], "verify-full")

    def test_missing_or_non_postgres_url_fails_clearly(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "DATABASE_URL is required"):
            build_database_url(None)
        with self.assertRaisesRegex(RuntimeError, "must use PostgreSQL"):
            build_database_url("mysql://user:password@localhost/database")


class RedisUrlTests(unittest.TestCase):
    def test_upstash_tcp_url_requires_tls_on_render(self) -> None:
        self.assertEqual(
            validate_redis_url("rediss://default:token@host:6379", require_tls=True),
            "rediss://default:token@host:6379",
        )
        with self.assertRaisesRegex(RuntimeError, "must use the rediss:// scheme"):
            validate_redis_url("redis://localhost:6379", require_tls=True)

    def test_rest_url_and_missing_url_are_rejected(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "REDIS_URL is required"):
            validate_redis_url("")
        with self.assertRaisesRegex(RuntimeError, "Redis TCP URL"):
            validate_redis_url("https://example.upstash.io")

    def test_redis_py_client_enables_tls_from_rediss_scheme(self) -> None:
        client = get_redis_client()
        self.assertIs(client.connection_pool.connection_class, redis.connection.SSLConnection)
        self.assertEqual(client.connection_pool.connection_kwargs["socket_timeout"], 5)


class RenderDeploymentTests(unittest.TestCase):
    def test_health_endpoint_returns_success(self) -> None:
        from app.Main_router import app, health_check

        self.assertIn("/healthz", {route.path for route in app.routes})
        self.assertEqual(asyncio.run(health_check()), {"status": "ok"})

    def test_password_reset_endpoints_are_disabled_without_side_effects(self) -> None:
        requests = [
            (forgot_password_router.verify_email, ForgotPasswordEmailRequest(email="person@example.com")),
            (forgot_password_router.send_otp, ForgotPasswordEmailRequest(email="person@example.com")),
            (
                forgot_password_router.verify_otp,
                ForgotPasswordVerifyOtpRequest(email="person@example.com", otp="123456"),
            ),
            (
                forgot_password_router.reset_password,
                ForgotPasswordResetRequest(
                    email="person@example.com",
                    reset_token="a-long-enough-reset-token",
                    new_password="secure-password",
                ),
            ),
        ]

        for endpoint, payload in requests:
            with self.subTest(endpoint=endpoint.__name__):
                with self.assertRaises(HTTPException) as raised:
                    asyncio.run(endpoint(payload))
                self.assertEqual(raised.exception.status_code, 503)
                self.assertEqual(raised.exception.detail, "Password reset is temporarily unavailable.")

    def test_unconfigured_email_does_not_log_recipient_or_otp(self) -> None:
        from app.utils.email_utils import send_email

        with patch.dict(os.environ, {"SMTP_HOST": "", "SMTP_FROM": ""}):
            with self.assertLogs("app.utils.email_utils", level="WARNING") as captured:
                send_email("private@example.com", "Reset", "Your OTP is 123456")

        log_output = "\n".join(captured.output)
        self.assertNotIn("private@example.com", log_output)
        self.assertNotIn("123456", log_output)


class RetrievalThresholdTests(unittest.TestCase):
    def test_similarity_threshold_is_configurable_and_range_checked(self) -> None:
        from app.services.retriever_service import _load_similarity_threshold

        with patch.dict(os.environ, {"RETRIEVAL_SIMILARITY_THRESHOLD": "0.42"}):
            self.assertEqual(_load_similarity_threshold(), 0.42)
        with patch.dict(os.environ, {"RETRIEVAL_SIMILARITY_THRESHOLD": "1.1"}):
            with self.assertRaisesRegex(RuntimeError, "between -1 and 1"):
                _load_similarity_threshold()


class EmbeddingTests(unittest.TestCase):
    class FakeGeminiEmbeddings:
        def __init__(self) -> None:
            self.document_kwargs: dict[str, object] = {}
            self.query_kwargs: dict[str, object] = {}

        @staticmethod
        def _vector() -> list[float]:
            return [3.0] + [0.0] * (embedding_service.EMBEDDING_DIMENSION - 1)

        def embed_documents(self, texts: list[str], **kwargs: object) -> list[list[float]]:
            self.document_kwargs = kwargs
            return [self._vector() for _ in texts]

        def embed_query(self, text: str, **kwargs: object) -> list[float]:
            self.query_kwargs = kwargs
            return self._vector()

    def test_documents_and_queries_use_matching_768d_retrieval_tasks(self) -> None:
        client = self.FakeGeminiEmbeddings()
        with patch.object(embedding_service, "_get_embedding_client", return_value=client):
            documents = embedding_service._embed_texts(["note title", "note body"])
            query = embedding_service.embed_query(" find this note ")

        self.assertEqual(len(documents), 2)
        self.assertEqual(len(documents[0]), 768)
        self.assertEqual(len(query), 768)
        self.assertAlmostEqual(math.sqrt(sum(value * value for value in documents[0])), 1.0)
        self.assertAlmostEqual(math.sqrt(sum(value * value for value in query)), 1.0)
        self.assertEqual(client.document_kwargs["task_type"], "RETRIEVAL_DOCUMENT")
        self.assertEqual(client.query_kwargs["task_type"], "RETRIEVAL_QUERY")
        self.assertEqual(client.document_kwargs["output_dimensionality"], 768)
        self.assertEqual(client.query_kwargs["output_dimensionality"], 768)

    def test_wrong_dimension_is_rejected(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "expected 768"):
            embedding_service._normalize_embedding([1.0, 2.0])

    def test_note_upsert_stores_current_model_and_768d_vector(self) -> None:
        note_id = uuid4()
        vector = [1.0] + [0.0] * 767
        title = {"content": [{"type": "text", "text": "Travel"}]}
        content = {"content": [{"type": "paragraph", "content": [{"type": "text", "text": "Plan."}]}]}
        db = _FakeDbSession()
        with patch.object(embedding_service, "_embed_texts", side_effect=lambda texts: [vector[:] for _ in texts]):
            embedding_service.upsert_note_embeddings(note_id, 7, title, content, db)

        self.assertTrue(db.committed)
        self.assertGreaterEqual(len(db.added), 1)
        self.assertTrue(all(row.embedding_model == embedding_service.EMBEDDING_MODEL_NAME for row in db.added))
        self.assertTrue(all(len(row.embedding) == 768 for row in db.added))
        self.assertEqual(NoteEmbedding.embedding.type.dim, 768)

    def test_gemini_failure_does_not_delete_existing_rows(self) -> None:
        db = _FakeDbSession()
        with (
            patch.object(embedding_service.logger, "exception"),
            patch.object(embedding_service, "_embed_texts", side_effect=RuntimeError("API unavailable")),
        ):
            with self.assertRaisesRegex(RuntimeError, "API unavailable"):
                embedding_service.upsert_note_embeddings(
                    uuid4(),
                    7,
                    {"content": [{"type": "text", "text": "Title"}]},
                    {"content": []},
                    db,
                )
        self.assertEqual(db.delete_calls, 0)
        self.assertTrue(db.rolled_back)


class ReindexTests(unittest.TestCase):
    def _rows(self, count: int) -> list[_ReindexRow]:
        return [
            _ReindexRow(
                uuid4(),
                index + 1,
                {"content": [{"type": "text", "text": f"Title {index}"}]},
                {"content": [{"type": "paragraph", "content": [{"type": "text", "text": "Body"}]}]},
            )
            for index in range(count)
        ]

    def test_dry_run_counts_without_embedding_or_writes(self) -> None:
        fake_db = _FakePagedSession(self._rows(2))
        with (
            patch.object(reindex_note_embeddings, "SessionLocal", return_value=fake_db),
            patch.object(reindex_note_embeddings, "chunk_note", return_value=["chunk"]),
            patch.object(reindex_note_embeddings, "_current_chunk_count", return_value=0),
            patch.object(reindex_note_embeddings, "upsert_note_embeddings") as upsert,
        ):
            stats = reindex_note_embeddings.reindex_notes(dry_run=True, page_size=1)

        self.assertEqual(stats["needed"], 2)
        self.assertEqual(stats["reindexed"], 0)
        upsert.assert_not_called()
        self.assertTrue(fake_db.closed)

    def test_existing_complete_embeddings_are_skipped(self) -> None:
        fake_db = _FakePagedSession(self._rows(1))
        with (
            patch.object(reindex_note_embeddings, "SessionLocal", return_value=fake_db),
            patch.object(reindex_note_embeddings, "chunk_note", return_value=["chunk"]),
            patch.object(reindex_note_embeddings, "_current_chunk_count", return_value=1),
            patch.object(reindex_note_embeddings, "upsert_note_embeddings") as upsert,
        ):
            stats = reindex_note_embeddings.reindex_notes()

        self.assertEqual(stats["already_current"], 1)
        self.assertEqual(stats["needed"], 0)
        upsert.assert_not_called()

    def test_failed_note_does_not_prevent_later_notes_from_processing(self) -> None:
        fake_db = _FakePagedSession(self._rows(2))
        with (
            patch.object(reindex_note_embeddings, "SessionLocal", return_value=fake_db),
            patch.object(reindex_note_embeddings, "chunk_note", return_value=["chunk"]),
            patch.object(reindex_note_embeddings, "_current_chunk_count", return_value=0),
            patch.object(reindex_note_embeddings.logger, "exception"),
            patch.object(
                reindex_note_embeddings,
                "upsert_note_embeddings",
                side_effect=[RuntimeError("temporary failure"), None],
            ),
        ):
            stats = reindex_note_embeddings.reindex_notes(page_size=2)

        self.assertEqual(stats["failed"], 1)
        self.assertEqual(stats["reindexed"], 1)

    def test_interrupted_run_resumes_only_missing_embeddings_without_changing_notes(self) -> None:
        rows = self._rows(2)
        original_rows = deepcopy(rows)
        first_id, second_id = rows[0][0], rows[1][0]
        current_counts = {first_id: 0, second_id: 0}
        first_failure_pending = True

        def first_run_upsert(note_id: object, *_args: object) -> None:
            nonlocal first_failure_pending
            if note_id == first_id and first_failure_pending:
                first_failure_pending = False
                raise RuntimeError("simulated interruption")
            current_counts[note_id] = 1

        with (
            patch.object(reindex_note_embeddings, "SessionLocal", side_effect=[_FakePagedSession(rows), _FakePagedSession(rows)]),
            patch.object(reindex_note_embeddings, "chunk_note", return_value=["chunk"]),
            patch.object(
                reindex_note_embeddings,
                "_current_chunk_count",
                side_effect=lambda _db, note_id: current_counts[note_id],
            ),
            patch.object(reindex_note_embeddings.logger, "exception"),
            patch.object(reindex_note_embeddings, "upsert_note_embeddings", side_effect=first_run_upsert) as upsert,
        ):
            first_stats = reindex_note_embeddings.reindex_notes(page_size=2)
            second_stats = reindex_note_embeddings.reindex_notes(page_size=2)

        self.assertEqual(first_stats["failed"], 1)
        self.assertEqual(first_stats["reindexed"], 1)
        self.assertEqual(second_stats["already_current"], 1)
        self.assertEqual(second_stats["reindexed"], 1)
        self.assertEqual(upsert.call_count, 3)
        self.assertEqual(rows, original_rows)


class _FakeDbQuery:
    def __init__(self, session: "_FakeDbSession") -> None:
        self.session = session

    def filter(self, *_args: object) -> "_FakeDbQuery":
        return self

    def delete(self, **_kwargs: object) -> int:
        self.session.delete_calls += 1
        return 0


class _FakeDbSession:
    def __init__(self) -> None:
        self.added: list[NoteEmbedding] = []
        self.committed = False
        self.rolled_back = False
        self.delete_calls = 0
        self.closed = False

    def query(self, *_args: object) -> _FakeDbQuery:
        return _FakeDbQuery(self)

    def add(self, row: NoteEmbedding) -> None:
        self.added.append(row)

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


class _ReindexRow(NamedTuple):
    note_id: object
    user_id: int
    title: dict[str, object]
    content: dict[str, object]


class _FakePagedQuery:
    def __init__(self, session: "_FakePagedSession") -> None:
        self.session = session
        self.limit_count = len(session.rows)

    def order_by(self, *_args: object) -> "_FakePagedQuery":
        return self

    def filter(self, *_args: object) -> "_FakePagedQuery":
        return self

    def limit(self, count: int) -> "_FakePagedQuery":
        self.limit_count = count
        return self

    def all(self) -> list[_ReindexRow]:
        start = self.session.offset
        end = min(start + self.limit_count, len(self.session.rows))
        self.session.offset = end
        return self.session.rows[start:end]


class _FakePagedSession:
    def __init__(self, rows: list[_ReindexRow]) -> None:
        self.rows = rows
        self.offset = 0
        self.closed = False

    def query(self, *_args: object) -> _FakePagedQuery:
        return _FakePagedQuery(self)

    def close(self) -> None:
        self.closed = True


if __name__ == "__main__":
    unittest.main()
