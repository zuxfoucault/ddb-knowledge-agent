"""Semantic-cache entity guardrail.

Ports EntityMatcher (regex), EntityVerifier (LLM fallback) and EntityGuardrailService.
A cache hit is only honoured if the new query targets the same DynamoDB entities as the
cached one: exact regex-set match, else an LLM equivalence check.
"""
from __future__ import annotations

import logging
import re

from ..gemini import GeminiClient

log = logging.getLogger(__name__)

# Verbatim port of the Java KEYWORD_PATTERN (case-insensitive).
_KEYWORD_PATTERN = re.compile(
    r"\b(GSI|LSI|Global Secondary Index|Local Secondary Index|TTL|Time To Live|DAX|Streams|"
    r"PITR|Global Tables|RCU|WCU|On-Demand|Provisioned|PartiQL|BatchWriteItem|BatchGetItem|"
    r"PutItem|GetItem|UpdateItem|DeleteItem|Query|Scan|CreateTable|UpdateTable|DeleteTable|"
    r"DescribeTable|Transactions|TransactWriteItems|TransactGetItems|IAM|Resource-based policy|"
    r"ConditionExpression|FilterExpression|ProjectionExpression|Partition Key|Sort Key|"
    r"Hash Key|Range Key|LSN|SequenceNumber)\b",
    re.IGNORECASE,
)


class EntityMatcher:
    def extract_entities(self, text: str | None) -> set[str]:
        if not text:
            return set()
        return {m.group().upper() for m in _KEYWORD_PATTERN.finditer(text)}


class EntityVerifier:
    def __init__(self, gemini: GeminiClient, classifier_model: str):
        self.gemini = gemini
        self.classifier_model = classifier_model

    def are_equivalent(self, query1: str, query2: str) -> bool:
        prompt = (
            "You are a technical validator for Amazon DynamoDB.\n"
            "Compare the two user queries below.\n"
            "Determine if they target the same specific API, feature, index type (GSI vs LSI), "
            "or technical constraint.\n"
            "If they ask about different things (e.g., one about GSI and another about LSI), "
            "they are NOT equivalent.\n"
            'If they use different words for the same thing (e.g., "partition key" vs "PK"), '
            "they ARE equivalent.\n\n"
            f"Query 1: {query1}\n"
            f"Query 2: {query2}\n\n"
            'Output ONLY "EQUIVALENT" or "DIFFERENT".'
        )
        text, _, _ = self.gemini.generate_text(self.classifier_model, prompt)
        return text.strip().upper() == "EQUIVALENT"


class EntityGuardrailService:
    def __init__(self, matcher: EntityMatcher, verifier: EntityVerifier):
        self.matcher = matcher
        self.verifier = verifier

    def is_valid(self, new_query: str, cached_query: str | None, cached_entities_str: str | None) -> bool:
        new_entities = self.matcher.extract_entities(new_query)
        cached_entities = self.matcher.extract_entities(cached_entities_str or "")

        # Tier 1: exact regex set match
        if new_entities == cached_entities:
            log.info("Guardrail: exact entity match: %s", new_entities)
            return True

        # Tier 2: LLM fallback
        log.info("Guardrail: entity mismatch (%s vs %s), falling back to LLM", new_entities, cached_entities)
        equivalent = self.verifier.are_equivalent(new_query, cached_query or "")
        log.info("Guardrail: LLM verification: %s", "EQUIVALENT" if equivalent else "DIFFERENT")
        return equivalent
