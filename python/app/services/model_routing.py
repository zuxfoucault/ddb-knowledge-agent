"""Complexity classifier for tiered model routing. Ports ModelRoutingService."""
from __future__ import annotations

import logging
import re
import time

from ..gemini import GeminiClient
from .audit import AuditRecord, AuditService

log = logging.getLogger(__name__)


class ModelRoutingService:
    def __init__(self, gemini: GeminiClient, audit: AuditService, classifier_model: str):
        self.gemini = gemini
        self.audit = audit
        self.classifier_model = classifier_model

    def complexity_score(self, query: str, trace_id: str) -> int:
        prompt = (
            "Evaluate the complexity of the following user query regarding Amazon DynamoDB "
            "on a scale of 1 to 10.\n"
            "1-3: Simple, factual, or basic definition questions.\n"
            "4-6: Intermediate questions involving single-table design basics or specific API usage.\n"
            "7-10: Complex architectural, optimization, or multi-faceted design questions.\n\n"
            "Output ONLY the integer score.\n\n"
            f"Query: {query}\n"
        )
        start = time.monotonic()
        try:
            text, inp, out = self.gemini.generate_text(self.classifier_model, prompt)
            duration = int((time.monotonic() - start) * 1000)
            digits = re.sub(r"[^0-9]", "", text.strip())
            score = int(digits) if digits else 10
            log.info("Query complexity score: %d for query: '%s'", score, query)

            self.audit.record_audit(
                AuditRecord(
                    query_text=query,
                    model_name=self.classifier_model,
                    trace_id=trace_id,
                    input_tokens=inp,
                    output_tokens=out,
                    ttft_ms=duration,
                    total_latency_ms=duration,
                    complexity_score=score,
                )
            )
            return score
        except Exception:
            duration = int((time.monotonic() - start) * 1000)
            log.exception("Error evaluating query complexity, defaulting to complex")
            self.audit.record_audit(
                AuditRecord(
                    query_text=query,
                    model_name=self.classifier_model,
                    trace_id=trace_id,
                    total_latency_ms=duration,
                    complexity_score=10,
                )
            )
            return 10  # default to max -> complex tier
