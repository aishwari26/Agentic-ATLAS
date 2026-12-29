from __future__ import annotations

import hashlib
import logging
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

logger = logging.getLogger(__name__)

RedactionMode = Literal["tokenize", "mask"]

DEFAULT_KNOWN_NAMES: tuple[str, ...] = (
    "John Doe",
    "Jane Smith",
    "Alice Johnson",
    "Bob Williams",
    "Priya Nair",
    "Rohan Mehta",
    "Asha Patel",
    "Vikram Rao",
    "Neha Kulkarni",
    "Arjun Verma",
)

TOKEN_PLACEHOLDER_RE = re.compile(
    r"<((?:EMAIL|PHONE|EMP_ID|NATIONAL_ID|PERSON)_\d+)>",
    re.IGNORECASE,
)

# Priority order matters: lower number wins overlapping spans.
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_AADHAAR_RE = re.compile(r"\b\d{4}[-\s]\d{4}[-\s]\d{4}\b")
_PAN_RE = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
_EMP_ID_RE = re.compile(r"\b(?:EMP[-_]?\d{3,8}|E-\d{4,7})\b", re.IGNORECASE)
_EMP_ID_LABELED_RE = re.compile(
    r"\bemployee\s+(?:id|no\.?|number|#)\s*[:#-]?\s*([A-Z]{0,3}-?\d{3,8})\b",
    re.IGNORECASE,
)
_PHONE_FMT_RE = re.compile(
    r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?"
    r"(?:\(\d{2,4}\)[\s.-]?\d{3,4}[\s.-]?\d{3,4}|\d{3}[\s.-]\d{3}[\s.-]\d{4}|\d{5}[\s.-]\d{5})"
    r"(?!\w)"
)
_PHONE_MOBILE_RE = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")

_MASK_LABELS: dict[str, str] = {
    "EMAIL": "[REDACTED_EMAIL]",
    "NATIONAL_ID": "[REDACTED_NATIONAL_ID]",
    "EMP_ID": "[REDACTED_EMP_ID]",
    "PHONE": "[REDACTED_PHONE]",
    "PERSON": "[REDACTED_PERSON]",
}


def sha256_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def parse_known_names(raw: str | None) -> tuple[str, ...]:
    names: list[str] = list(DEFAULT_KNOWN_NAMES)
    if raw:
        for item in raw.split(","):
            cleaned = item.strip()
            if cleaned and cleaned.lower() not in {n.lower() for n in names}:
                names.append(cleaned)
    return tuple(names)


@dataclass(frozen=True)
class PIIMatch:
    entity_type: str
    start: int
    end: int
    original_hash: str
    token: str


@dataclass(frozen=True)
class _Span:
    entity_type: str
    priority: int
    start: int
    end: int
    value: str


def _compile_names_regex(known_names: Iterable[str]) -> re.Pattern[str] | None:
    cleaned = sorted(
        {n.strip() for n in known_names if n and n.strip()},
        key=len,
        reverse=True,
    )
    if not cleaned:
        return None
    escaped = "|".join(re.escape(name) for name in cleaned)
    return re.compile(rf"\b(?:{escaped})\b", re.IGNORECASE)


class PIITokenizer:
    """Per-request PII tokenizer/redactor. Never log token_map or raw values."""

    def __init__(
        self,
        *,
        mode: RedactionMode = "tokenize",
        known_names: Iterable[str] | None = None,
        token_map: dict[str, str] | None = None,
    ) -> None:
        if mode not in ("tokenize", "mask"):
            raise ValueError(f"Unsupported redaction_mode: {mode!r}")
        self.mode: RedactionMode = mode
        names = tuple(known_names) if known_names is not None else DEFAULT_KNOWN_NAMES
        self._names_re = _compile_names_regex(names)
        # token -> original value (caller may pass GraphDeps.pii_token_map for request lifetime)
        self.token_map: dict[str, str] = token_map if token_map is not None else {}
        self._reverse_map: dict[tuple[str, str], str] = {}
        self._counters: dict[str, int] = {}
        for tok, val in self.token_map.items():
            m = TOKEN_PLACEHOLDER_RE.fullmatch(tok)
            if m:
                inner = m.group(1).upper()
                etype, num_s = inner.rsplit("_", 1)
                num = int(num_s)
                self._reverse_map[(etype, val.strip().lower())] = tok
                self._counters[etype] = max(self._counters.get(etype, 0), num)

    def _find_spans(self, text: str) -> list[_Span]:
        if not text:
            return []
        candidates: list[_Span] = []

        def _add(regex: re.Pattern[str], etype: str, prio: int, group: int = 0) -> None:
            for m in regex.finditer(text):
                start, end = m.span(group)
                val = text[start:end]
                if start < end and val.strip():
                    candidates.append(_Span(etype, prio, start, end, val))

        _add(_EMAIL_RE, "EMAIL", 1)
        _add(_SSN_RE, "NATIONAL_ID", 2)
        _add(_AADHAAR_RE, "NATIONAL_ID", 2)
        _add(_PAN_RE, "NATIONAL_ID", 2)
        _add(_EMP_ID_RE, "EMP_ID", 3)
        _add(_EMP_ID_LABELED_RE, "EMP_ID", 3, group=1)
        _add(_PHONE_FMT_RE, "PHONE", 4)
        _add(_PHONE_MOBILE_RE, "PHONE", 4)
        if self._names_re is not None:
            _add(self._names_re, "PERSON", 5)

        candidates.sort(key=lambda s: (s.start, s.priority, -(s.end - s.start)))
        chosen: list[_Span] = []
        last_end = -1
        for sp in candidates:
            if sp.start >= last_end:
                chosen.append(sp)
                last_end = sp.end
        return chosen

    def _assign_replacement(self, entity_type: str, raw_value: str) -> str:
        if self.mode == "mask":
            return _MASK_LABELS.get(entity_type, "[REDACTED]")
        norm_key = (entity_type, raw_value.strip().lower())
        existing = self._reverse_map.get(norm_key)
        if existing:
            return existing
        idx = self._counters.get(entity_type, 0) + 1
        self._counters[entity_type] = idx
        token = f"<{entity_type}_{idx}>"
        self._reverse_map[norm_key] = token
        self.token_map[token] = raw_value
        return token

    def tokenize_text(self, text: str) -> tuple[str, list[PIIMatch]]:
        spans = self._find_spans(text)
        if not spans:
            return text, []

        parts: list[str] = []
        matches: list[PIIMatch] = []
        cursor = 0
        for sp in spans:
            parts.append(text[cursor : sp.start])
            replacement = self._assign_replacement(sp.entity_type, sp.value)
            parts.append(replacement)
            matches.append(
                PIIMatch(
                    entity_type=sp.entity_type,
                    start=sp.start,
                    end=sp.end,
                    original_hash=sha256_hash(sp.value),
                    token=replacement,
                )
            )
            cursor = sp.end
        parts.append(text[cursor:])
        return "".join(parts), matches

    def detokenize_text(self, text: str) -> str:
        if not text or not self.token_map:
            return text

        def _repl(match: re.Match[str]) -> str:
            key = f"<{match.group(1).upper()}>"
            return self.token_map.get(key, match.group(0))

        return TOKEN_PLACEHOLDER_RE.sub(_repl, text)

    def _redact_obj(self, value: Any) -> tuple[Any, list[PIIMatch]]:
        if isinstance(value, str):
            return self.tokenize_text(value)
        if isinstance(value, dict):
            new_dict: dict[Any, Any] = {}
            found: list[PIIMatch] = []
            for k, v in value.items():
                rv, fm = self._redact_obj(v)
                new_dict[k] = rv
                found.extend(fm)
            return new_dict, found
        if isinstance(value, list):
            new_list: list[Any] = []
            found = []
            for item in value:
                ri, fm = self._redact_obj(item)
                new_list.append(ri)
                found.extend(fm)
            return new_list, found
        return value, []

    def redact_chunks(
        self, chunks: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[tuple[dict[str, Any], list[PIIMatch]]]]:
        redacted_chunks: list[dict[str, Any]] = []
        per_chunk_matches: list[tuple[dict[str, Any], list[PIIMatch]]] = []

        for chunk in chunks:
            copy = dict(chunk)
            chunk_matches: list[PIIMatch] = []
            for field_name in ("content", "section_heading", "document_title"):
                val = copy.get(field_name)
                if isinstance(val, str) and val:
                    red_val, matches = self.tokenize_text(val)
                    copy[field_name] = red_val
                    chunk_matches.extend(matches)
            for meta_key in ("metadata", "metadata_"):
                if isinstance(copy.get(meta_key), dict):
                    red_meta, meta_matches = self._redact_obj(copy[meta_key])
                    copy[meta_key] = red_meta
                    chunk_matches.extend(meta_matches)
            redacted_chunks.append(copy)
            if chunk_matches:
                per_chunk_matches.append((copy, chunk_matches))

        if per_chunk_matches:
            total = sum(len(m) for _, m in per_chunk_matches)
            logger.info("Redacted %d PII span(s) across %d chunk(s)", total, len(per_chunk_matches))
        return redacted_chunks, per_chunk_matches


def summarize_matches(matches: Iterable[PIIMatch]) -> dict[str, int]:
    counts = Counter(m.entity_type for m in matches)
    return dict(sorted(counts.items()))


def redact_for_logs(text: str, *, known_names: Iterable[str] | None = None) -> str:
    """Irreversibly mask PII before storing text in traces, security_events, or logs."""
    if not text:
        return ""
    masked, _ = PIITokenizer(mode="mask", known_names=known_names).tokenize_text(text)
    return masked


def find_residual_tokens(text: str) -> list[str]:
    if not text:
        return []
    seen: list[str] = []
    for m in TOKEN_PLACEHOLDER_RE.finditer(text):
        tok = f"<{m.group(1).upper()}>"
        if tok not in seen:
            seen.append(tok)
    return seen


def mask_residual_tokens(text: str) -> str:
    if not text:
        return text
    return TOKEN_PLACEHOLDER_RE.sub("[REDACTED]", text)
