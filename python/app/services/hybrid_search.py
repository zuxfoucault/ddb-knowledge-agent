"""Hybrid retrieval: pgvector cosine + Postgres full-text, fused with Reciprocal Rank
Fusion. Ports HybridSearchService + KeywordSearchRepository.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from ..db import Database
from ..embeddings import Embedder

log = logging.getLogger(__name__)

_RRF_K = 60.0

_VECTOR_SQL = """
    SELECT embedding_id::text AS id, text, metadata, 1 - (embedding <=> %s) AS score
    FROM ddb_knowledge_chunks
    ORDER BY embedding <=> %s
    LIMIT %s
"""

# Verbatim port of KeywordSearchRepository.search
_KEYWORD_SQL = """
    SELECT embedding_id::text AS id, text, metadata,
           ts_rank(content_tokens, plainto_tsquery('english', %s)) AS score
    FROM ddb_knowledge_chunks
    WHERE content_tokens @@ plainto_tsquery('english', %s)
    ORDER BY score DESC
    LIMIT %s
"""


@dataclass
class Match:
    id: str
    text: str
    metadata: dict[str, Any]
    score: float


class HybridSearchService:
    def __init__(self, db: Database, embedder: Embedder):
        self.db = db
        self.embedder = embedder

    def _vector_search(self, query: str, limit: int) -> list[Match]:
        vec = self.embedder.embed_one(query)
        with self.db.pool.connection() as conn:
            rows = conn.execute(_VECTOR_SQL, (vec, vec, limit)).fetchall()
        return [Match(r[0], r[1], r[2] or {}, float(r[3])) for r in rows]

    def _keyword_search(self, query: str, limit: int) -> list[Match]:
        with self.db.pool.connection() as conn:
            rows = conn.execute(_KEYWORD_SQL, (query, query, limit)).fetchall()
        return [Match(r[0], r[1], r[2] or {}, float(r[3])) for r in rows]

    def search(self, query: str, max_results: int) -> list[Match]:
        vector_results = self._vector_search(query, max_results * 2)
        keyword_results = self._keyword_search(query, max_results * 2)

        # RRF: score(d) = sum(1 / (60 + rank(d, type)))
        rrf: dict[str, float] = {}
        match_map: dict[str, Match] = {}
        for results in (vector_results, keyword_results):
            for i, m in enumerate(results):
                rrf[m.id] = rrf.get(m.id, 0.0) + 1.0 / (_RRF_K + (i + 1))
                match_map.setdefault(m.id, m)

        ranked = sorted(rrf.items(), key=lambda kv: kv[1], reverse=True)[:max_results]
        out: list[Match] = []
        for doc_id, fused_score in ranked:
            base = match_map[doc_id]
            out.append(Match(base.id, base.text, base.metadata, fused_score))
        return out
