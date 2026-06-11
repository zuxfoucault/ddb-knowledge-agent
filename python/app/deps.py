"""Composition root: builds the service graph once (equivalent to Spring's
@Configuration beans + constructor injection)."""
from __future__ import annotations

import logging

from .config import Config, get_config
from .db import Database, get_db
from .embeddings import Embedder
from .gemini import GeminiClient
from .services.audit import AuditService
from .services.guardrail import EntityGuardrailService, EntityMatcher, EntityVerifier
from .services.hybrid_search import HybridSearchService
from .services.ingestion import IngestionService
from .services.model_routing import ModelRoutingService
from .services.query_routing import QueryRoutingService
from .tools import DocumentationTool

log = logging.getLogger(__name__)


class Container:
    def __init__(self):
        self.config: Config = get_config()
        if not self.config.google_api_key:
            raise RuntimeError(
                "GOOGLE_API_KEY is not set. Export it before starting the app "
                "(the Gemini models require it, just like the Java ${GOOGLE_API_KEY})."
            )

        self.db: Database = get_db()
        self.embedder = Embedder()
        self.gemini = GeminiClient(self.config.google_api_key)

        self.audit = AuditService(self.db, self.config.pricing)
        self.matcher = EntityMatcher()
        self.verifier = EntityVerifier(self.gemini, self.config.classifier_model)
        self.guardrail = EntityGuardrailService(self.matcher, self.verifier)

        self.hybrid_search = HybridSearchService(self.db, self.embedder)
        self.tool = DocumentationTool(self.hybrid_search)
        self.model_routing = ModelRoutingService(self.gemini, self.audit, self.config.classifier_model)

        self.ingestion = IngestionService(self.db, self.embedder)
        self.query_routing = QueryRoutingService(
            config=self.config,
            db=self.db,
            embedder=self.embedder,
            gemini=self.gemini,
            model_routing=self.model_routing,
            guardrail=self.guardrail,
            matcher=self.matcher,
            audit=self.audit,
            tool=self.tool,
        )

    def startup(self) -> None:
        self.db.init()
        # Warm the embedding model so the first request isn't slow (parity with the
        # Java app, which loads AllMiniLmL6V2 at boot).
        self.embedder.embed_one("warmup")
        log.info("Container ready")

    def shutdown(self) -> None:
        self.db.close()


_container: Container | None = None


def get_container() -> Container:
    global _container
    if _container is None:
        _container = Container()
    return _container
