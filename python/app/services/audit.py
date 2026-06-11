"""Audit logging + cost accounting.

Mirrors the Java AuditService + PricingConfig + AuditContext. Costs are derived from
the pricing table (model key sanitized by removing dots, then exact match, then longest
prefix match). Inserts run on a background thread so they never block streaming
(equivalent to Spring's @Async).
"""
from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from psycopg.types.json import Jsonb

from ..db import Database

log = logging.getLogger(__name__)

_CENT = Decimal("1e-10")
_MILLION = Decimal(1_000_000)


@dataclass
class AuditContext:
    """Per-request capture of the high-fidelity prompt and tool executions."""
    trace_id: str
    captured_prompt: str | None = None
    tool_executions: list[dict[str, Any]] = field(default_factory=list)

    def add_tool_execution(self, name: str, query: str, result: str) -> None:
        self.tool_executions.append(
            {
                "name": name,
                "query": query,
                "result": result,
                "timestamp": datetime.now().isoformat(),
            }
        )


@dataclass
class AuditRecord:
    query_text: str
    model_name: str
    trace_id: str
    full_prompt: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    ttft_ms: int = 0
    total_latency_ms: int = 0
    is_cache_hit: bool = False
    complexity_score: int | None = None
    tool_calls: list[dict[str, Any]] | None = None


class AuditService:
    def __init__(self, db: Database, pricing: dict[str, dict[str, float]]):
        self.db = db
        self.pricing = pricing

    # --- pricing -------------------------------------------------------- #
    def find_prices(self, model_name: str | None) -> tuple[float, float]:
        if not self.pricing or not model_name:
            return 0.0, 0.0
        sanitized = model_name.replace(".", "")
        if sanitized in self.pricing:
            p = self.pricing[sanitized]
            return p["input"], p["output"]
        best_key = None
        for key in self.pricing:
            if sanitized.startswith(key) and (best_key is None or len(key) > len(best_key)):
                best_key = key
        if best_key is not None:
            p = self.pricing[best_key]
            return p["input"], p["output"]
        return 0.0, 0.0

    @staticmethod
    def _cost(tokens: int, price_per_1m: float) -> Decimal:
        return (Decimal(tokens) * Decimal(str(price_per_1m)) / _MILLION).quantize(_CENT, ROUND_HALF_UP)

    # --- recording ------------------------------------------------------ #
    def record_audit(self, rec: AuditRecord) -> None:
        """Fire-and-forget; matches Spring @Async."""
        threading.Thread(target=self._insert, args=(rec,), daemon=True).start()

    def _insert(self, rec: AuditRecord) -> None:
        try:
            in_price, out_price = self.find_prices(rec.model_name)
            input_cost = self._cost(rec.input_tokens, in_price)
            output_cost = self._cost(rec.output_tokens, out_price)
            total_cost = input_cost + output_cost

            trace = uuid.UUID(rec.trace_id) if rec.trace_id else None
            tool_calls = Jsonb(rec.tool_calls) if rec.tool_calls is not None else None

            sql = """
                INSERT INTO request_audit_logs
                (query_text, full_prompt, model_name, input_tokens, output_tokens, total_tokens,
                 input_cost, output_cost, total_cost, ttft_ms, total_latency_ms, is_cache_hit,
                 trace_id, complexity_score, tool_calls)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """
            with self.db.pool.connection() as conn:
                conn.execute(
                    sql,
                    (
                        rec.query_text,
                        rec.full_prompt,
                        rec.model_name,
                        rec.input_tokens,
                        rec.output_tokens,
                        rec.input_tokens + rec.output_tokens,
                        input_cost,
                        output_cost,
                        total_cost,
                        rec.ttft_ms,
                        rec.total_latency_ms,
                        rec.is_cache_hit,
                        trace,
                        rec.complexity_score,
                        tool_calls,
                    ),
                )
            log.info(
                "Audit recorded model=%s in=%d out=%d cost=%s cache_hit=%s",
                rec.model_name, rec.input_tokens, rec.output_tokens, total_cost, rec.is_cache_hit,
            )
        except Exception:
            log.exception("Failed to record audit")
