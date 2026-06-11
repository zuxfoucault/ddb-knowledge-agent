"""Query orchestration. Ports QueryRoutingService.askStreaming as a token generator:
embed -> semantic-cache check (guardrail-validated) -> complexity routing ->
ReAct streaming with the documentation tool -> audit + cache upsert.
"""
from __future__ import annotations

import logging
import time
import uuid
from typing import Iterator

from ..config import Config
from ..db import Database
from ..embeddings import Embedder
from ..gemini import GeminiClient
from ..tools import SEARCH_TOOL_DECL, DocumentationTool
from .audit import AuditContext, AuditRecord, AuditService
from .guardrail import EntityGuardrailService, EntityMatcher
from .model_routing import ModelRoutingService

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a DynamoDB expert. You have access to a tool to search the official documentation. You should use it to look up specific technical details.

MANDATORY RESPONSE FORMAT:
You MUST format your entire response using the following Markdown template. Do NOT deviate from this structure, even for short or simple answers.

### 📚 From Official Documentation
[Provide information found ONLY using the search tool here. If the tool returned no results, state "No specific documentation found for this query."]

### 🧠 From Expert Knowledge
[Provide supplementary information from your own training data here to give a more complete or practical answer.]

---
**Constraint:** Do not hallucinate technical specifications. If there is a conflict, always prioritize information from the documentation tool."""


class QueryRoutingService:
    def __init__(
        self,
        config: Config,
        db: Database,
        embedder: Embedder,
        gemini: GeminiClient,
        model_routing: ModelRoutingService,
        guardrail: EntityGuardrailService,
        matcher: EntityMatcher,
        audit: AuditService,
        tool: DocumentationTool,
    ):
        self.config = config
        self.db = db
        self.embedder = embedder
        self.gemini = gemini
        self.model_routing = model_routing
        self.guardrail = guardrail
        self.matcher = matcher
        self.audit = audit
        self.tool = tool

    # ------------------------------------------------------------------ #
    def ask_stream(self, query: str) -> Iterator[str]:
        trace_id = str(uuid.uuid4())
        log.info("Processing streaming query [traceId=%s]: %s", trace_id, query)
        start = time.monotonic()
        audit_ctx = AuditContext(trace_id=trace_id)

        # 1. Embed query (needed for cache + later upsert)
        query_embedding = self.embedder.embed_one(query)

        # 2. Semantic cache check
        hit = self._cache_lookup(query_embedding)
        if hit is not None:
            score, cached_answer, cached_query, cached_entities = hit
            if self.guardrail.is_valid(query, cached_query, cached_entities):
                log.info("CACHE_HIT_VALIDATED [traceId=%s]: score=%.4f", trace_id, score)
                latency = int((time.monotonic() - start) * 1000)
                self.audit.record_audit(
                    AuditRecord(
                        query_text=query,
                        full_prompt="CACHE_HIT",
                        model_name=self.config.simple_tier_model,
                        trace_id=trace_id,
                        ttft_ms=latency,
                        total_latency_ms=latency,
                        is_cache_hit=True,
                    )
                )
                yield cached_answer
                return
            log.warning("CACHE_HIT_REJECTED [traceId=%s]: semantic drift via guardrail", trace_id)

        log.info("CACHE_MISS [traceId=%s]: proceeding to ReAct loop", trace_id)

        # 3. Dynamic model selection
        complexity = self.model_routing.complexity_score(query, trace_id)
        model_name = self._select_model(complexity)
        log.info("Selected model %s [traceId=%s] with score %d", model_name, trace_id, complexity)

        # 4. ReAct streaming with the documentation tool
        out: dict = {}
        executor = self.tool.make_executor(audit_ctx)
        ttft = [0]
        first = [False]

        def token_iter():
            for token in self.gemini.stream_with_tools(
                model_name, SYSTEM_PROMPT, query, SEARCH_TOOL_DECL, executor, out
            ):
                if not first[0]:
                    first[0] = True
                    ttft[0] = int((time.monotonic() - start) * 1000)
                    log.info("First token [traceId=%s] at %dms", trace_id, ttft[0])
                yield token

        try:
            yield from token_iter()
        except Exception:
            total = int((time.monotonic() - start) * 1000)
            log.exception("Native streaming error [traceId=%s]", trace_id)
            self.audit.record_audit(
                AuditRecord(
                    query_text=query,
                    full_prompt=out.get("captured_prompt"),
                    model_name=model_name,
                    trace_id=trace_id,
                    ttft_ms=ttft[0],
                    total_latency_ms=total,
                    complexity_score=complexity,
                    tool_calls=audit_ctx.tool_executions or None,
                )
            )
            raise

        # 5. Completion: audit + cache upsert
        total = int((time.monotonic() - start) * 1000)
        full_response = out.get("full_text", "")
        log.info("TokenStream completed [traceId=%s] in %dms", trace_id, total)
        self.audit.record_audit(
            AuditRecord(
                query_text=query,
                full_prompt=out.get("captured_prompt"),
                model_name=model_name,
                trace_id=trace_id,
                input_tokens=out.get("input_tokens", 0),
                output_tokens=out.get("output_tokens", 0),
                ttft_ms=ttft[0],
                total_latency_ms=total,
                complexity_score=complexity,
                tool_calls=audit_ctx.tool_executions or None,
            )
        )
        self._cache_store(query_embedding, full_response, query)

    # ------------------------------------------------------------------ #
    def _select_model(self, complexity: int) -> str:
        if complexity <= self.config.simple_threshold:
            return self.config.simple_tier_model
        if complexity <= self.config.medium_threshold:
            return self.config.medium_tier_model
        return self.config.complex_tier_model

    def _cache_lookup(self, query_embedding):
        sql = """
            SELECT text, original_query, detected_entities, 1 - (embedding <=> %s) AS score
            FROM ddb_semantic_cache
            ORDER BY embedding <=> %s
            LIMIT 1
        """
        with self.db.pool.connection() as conn:
            row = conn.execute(sql, (query_embedding, query_embedding)).fetchone()
        if not row:
            return None
        text, original_query, detected_entities, score = row
        if score is None or float(score) < self.config.cache_threshold:
            return None
        return float(score), text, original_query, detected_entities

    def _cache_store(self, query_embedding, answer: str, query: str) -> None:
        entities = ",".join(sorted(self.matcher.extract_entities(query)))
        log.info("Updating semantic cache with new answer")
        with self.db.pool.connection() as conn:
            conn.execute(
                "INSERT INTO ddb_semantic_cache (embedding, text, original_query, detected_entities) "
                "VALUES (%s, %s, %s, %s)",
                (query_embedding, answer, query, entities),
            )

    def clear_cache(self) -> None:
        log.info("Clearing semantic cache")
        with self.db.pool.connection() as conn:
            conn.execute("DELETE FROM ddb_semantic_cache")
