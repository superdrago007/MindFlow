import os

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import declarative_base, sessionmaker

load_dotenv()


def build_database_url(database_url: str | None) -> URL:
    """Validate and normalize a Supabase Postgres URL for psycopg2 + TLS."""
    if not database_url or not database_url.strip():
        raise RuntimeError("DATABASE_URL is required. Set the Supabase session-pooler URL.")

    url = make_url(database_url.strip())
    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+psycopg2")
    elif url.drivername != "postgresql+psycopg2":
        raise RuntimeError(
            "DATABASE_URL must use PostgreSQL with the psycopg2 driver; "
            "copy the Supabase Session Pooler URL."
        )

    # Supabase accepts encrypted Postgres connections. Preserve stronger
    # verification modes if supplied, but never silently fall back to plaintext.
    sslmode = url.query.get("sslmode", "").lower()
    if sslmode not in {"require", "verify-ca", "verify-full"}:
        query = dict(url.query)
        query["sslmode"] = "require"
        url = url.set(query=query)

    return url


URL_DATABASE = build_database_url(os.getenv("DATABASE_URL"))

engine = create_engine(
    URL_DATABASE,
    pool_pre_ping=True,
    pool_size=3,
    max_overflow=2,
    pool_recycle=1800,
    connect_args={"connect_timeout": 10},
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

