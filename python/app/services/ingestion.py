"""Document ingestion. Ports IngestionService: load top-level *.md files, split with a
recursive 1000/200 splitter, embed, and insert into ddb_knowledge_chunks.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from langchain_text_splitters import RecursiveCharacterTextSplitter
from psycopg.types.json import Jsonb

from ..config import get_config
from ..db import Database
from ..embeddings import Embedder

log = logging.getLogger(__name__)


class IngestionService:
    def __init__(self, db: Database, embedder: Embedder):
        self.db = db
        self.embedder = embedder
        self.splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)

    def ingest(self, directory_path: str, chunking_strategy: str) -> int:
        path = get_config().resolve_docs_path(directory_path)
        log.info("Starting ingestion from %s with strategy %s", path, chunking_strategy)
        if not path.is_dir():
            raise FileNotFoundError(f"Docs directory not found: {path}")

        md_files = sorted(p for p in path.glob("*.md") if p.is_file())
        log.info("Loaded %d Markdown documents", len(md_files))
        if not md_files:
            log.warning("No documents found in %s. Skipping ingestion.", path)
            return 0

        timestamp = datetime.now(timezone.utc).isoformat()

        texts: list[str] = []
        metadatas: list[dict] = []
        for f in md_files:
            content = f.read_text(encoding="utf-8", errors="replace")
            chunks = self.splitter.split_text(content)
            for idx, chunk in enumerate(chunks):
                texts.append(chunk)
                metadatas.append(
                    {
                        "file_name": f.name,
                        "chunking_strategy": chunking_strategy,
                        "timestamp": timestamp,
                        "index": idx,
                    }
                )

        log.info("Split into %d chunks; embedding...", len(texts))
        vectors = self.embedder.embed_many(texts)

        rows = [(vectors[i], texts[i], Jsonb(metadatas[i])) for i in range(len(texts))]
        with self.db.pool.connection() as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO ddb_knowledge_chunks (embedding, text, metadata) VALUES (%s, %s, %s)",
                    rows,
                )
        log.info("Ingestion completed: %d chunks inserted", len(rows))
        return len(rows)

    def remove_all(self) -> None:
        log.info("Removing all documents from the knowledge store")
        with self.db.pool.connection() as conn:
            conn.execute("DELETE FROM ddb_knowledge_chunks")
