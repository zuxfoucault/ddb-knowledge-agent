"""PostgreSQL access: a psycopg3 connection pool with pgvector registered on each
connection, plus idempotent schema creation.

Unlike the Java app (spring.sql.init mode=always, which DROPs and recreates the tables
on every boot), this creates the tables only if they are missing, so the shared
database is never wiped on startup. Use src/main/resources/schema.sql for a full reset.
"""
from __future__ import annotations

import logging

from pgvector.psycopg import register_vector
from psycopg_pool import ConnectionPool

from .config import get_config

log = logging.getLogger(__name__)

# Mirrors schema.sql but idempotent (no DROP). The generated tsvector column and the
# HNSW / GIN indexes match the Java schema so hybrid search behaves identically.
_SCHEMA_DDL = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS ddb_knowledge_chunks (
    embedding_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    embedding VECTOR(384),
    text TEXT,
    metadata JSONB,
    content_tokens tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
);
CREATE INDEX IF NOT EXISTS ddb_knowledge_chunks_embedding_idx
    ON ddb_knowledge_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS ddb_knowledge_chunks_metadata_idx
    ON ddb_knowledge_chunks USING gin (metadata);
CREATE INDEX IF NOT EXISTS ddb_knowledge_chunks_content_tokens_idx
    ON ddb_knowledge_chunks USING gin (content_tokens);

CREATE TABLE IF NOT EXISTS ddb_semantic_cache (
    embedding_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    original_query TEXT,
    detected_entities TEXT,
    text TEXT,
    embedding VECTOR(384),
    metadata JSONB,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ddb_semantic_cache_embedding_idx
    ON ddb_semantic_cache USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS request_audit_logs (
    audit_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    trace_id UUID,
    query_text TEXT,
    full_prompt TEXT,
    model_name TEXT,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    total_tokens INTEGER DEFAULT 0,
    input_cost NUMERIC(18, 10) DEFAULT 0,
    output_cost NUMERIC(18, 10) DEFAULT 0,
    total_cost NUMERIC(18, 10) DEFAULT 0,
    ttft_ms BIGINT,
    total_latency_ms BIGINT,
    is_cache_hit BOOLEAN DEFAULT FALSE,
    complexity_score INTEGER,
    tool_calls JSONB,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_audit_created_at ON request_audit_logs(created_at);
"""


def _configure(conn) -> None:
    register_vector(conn)


class Database:
    def __init__(self, conninfo: str):
        # open=False so construction never blocks; opened explicitly in init().
        self.pool = ConnectionPool(conninfo, min_size=1, max_size=8, configure=_configure, open=False)

    def init(self) -> None:
        self.pool.open()
        self.pool.wait(timeout=30)
        self.ensure_schema()

    def ensure_schema(self) -> None:
        with self.pool.connection() as conn:
            conn.execute(_SCHEMA_DDL)
        log.info("Schema ensured (idempotent)")

    def close(self) -> None:
        self.pool.close()


_db: Database | None = None


def get_db() -> Database:
    global _db
    if _db is None:
        _db = Database(get_config().db_conninfo)
    return _db
