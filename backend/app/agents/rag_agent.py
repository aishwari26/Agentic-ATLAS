import re
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.prompts.rag_general import (
    ABSTENTION_TEXT,
    build_rag_messages,
    extract_section_ref,
)
from app.services.llm import LLMClient, LLMResult, record_model_call

# Matches [Document Title, Section X.Y] or [Document Title, Section General]
CITATION_PATTERN = re.compile(r"\[([^,\[\]]+?),\s*Section\s+([^\[\]]+?)\]")


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def is_abstention_text(text: str) -> bool:
    norm = _normalize(text)
    return (
        "could not find enough information" in norm
        or "do not have enough information" in norm
        or "not mentioned in the provided" in norm
    )


@dataclass(frozen=True)
class CitationRef:
    """Matches Section 11 citation item schema: {title, section, page, chunk_id}."""

    title: str
    section: str
    page: int | None
    chunk_id: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "section": self.section,
            "page": self.page,
            "chunk_id": self.chunk_id,
        }


def extract_citations_from_text(text: str) -> list[tuple[str, str]]:
    """Return ordered (document_title, section_ref) pairs found in draft text."""
    return [(m.group(1).strip(), m.group(2).strip()) for m in CITATION_PATTERN.finditer(text)]


def _chunk_matches_citation(chunk: Any, cited_title: str, cited_section: str) -> bool:
    doc_title = _normalize(str(getattr(chunk, "document_title", "")))
    heading_raw = str(getattr(chunk, "section_heading", "") or "")
    heading_norm = _normalize(heading_raw)
    sec_ref_norm = _normalize(extract_section_ref(heading_raw))

    if _normalize(cited_title) != doc_title:
        return False

    cited_sec_norm = _normalize(cited_section)
    if cited_sec_norm == sec_ref_norm or cited_sec_norm == heading_norm:
        return True
    if heading_norm.startswith(cited_sec_norm + " ") or cited_sec_norm.startswith(sec_ref_norm + " "):
        return True
    return False


def resolve_citations(text: str, chunks: list[Any]) -> tuple[list[CitationRef], list[str]]:
    """Map inline citations to retrieved chunks; return (verified_citations, invalid_labels)."""
    verified: list[CitationRef] = []
    invalid: list[str] = []
    seen_keys: set[tuple[str, str]] = set()
    seen_invalid: set[str] = set()

    for cited_title, cited_section in extract_citations_from_text(text):
        raw_label = f"[{cited_title}, Section {cited_section}]"
        matched_chunk = next(
            (c for c in chunks if _chunk_matches_citation(c, cited_title, cited_section)),
            None,
        )
        if matched_chunk is None:
            if raw_label not in seen_invalid:
                seen_invalid.add(raw_label)
                invalid.append(raw_label)
            continue

        title = str(getattr(matched_chunk, "document_title", cited_title)).strip()
        heading = str(getattr(matched_chunk, "section_heading", "") or "").strip() or "General"
        sec_ref = extract_section_ref(heading)
        dedupe_key = (_normalize(title), _normalize(sec_ref))
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)

        raw_chunk_id = getattr(matched_chunk, "chunk_id", None) or getattr(matched_chunk, "id", None)
        raw_page = getattr(matched_chunk, "page_number", None)
        if raw_page is None:
            raw_page = getattr(matched_chunk, "page", None)

        verified.append(
            CitationRef(
                title=title,
                section=heading,
                page=int(raw_page) if isinstance(raw_page, int) else None,
                chunk_id=str(raw_chunk_id) if raw_chunk_id is not None else None,
            )
        )

    return verified, invalid


@dataclass(frozen=True)
class RAGDraftResult:
    answer: str
    citations: list[CitationRef] = field(default_factory=list)
    invalid_citations: list[str] = field(default_factory=list)
    is_abstention: bool = False
    llm_result: LLMResult | None = None


class GeneralRAGAgent:
    """Single general RAG agent enforcing strict [Document Title, Section X.Y] citations."""

    def __init__(self, llm_client: LLMClient, *, system_prompt: str | None = None) -> None:
        self._llm = llm_client
        self._system_prompt = system_prompt

    def generate_draft(
        self,
        query: str,
        chunks: list[Any],
        *,
        history: list[dict[str, str]] | None = None,
        retry_feedback: str | None = None,
        system_prompt: str | None = None,
        db: Session | None = None,
        trace_id: UUID | None = None,
        trace_step_id: UUID | None = None,
    ) -> RAGDraftResult:
        if not chunks:
            return RAGDraftResult(
                answer=ABSTENTION_TEXT,
                citations=[],
                invalid_citations=[],
                is_abstention=True,
                llm_result=None,
            )

        active_prompt = system_prompt if system_prompt is not None else self._system_prompt
        messages = build_rag_messages(
            query,
            chunks,
            history=history,
            retry_feedback=retry_feedback,
            system_prompt=active_prompt,
        )
        llm_result = self._llm.complete(messages, temperature=0.1, max_tokens=1200)
        if db is not None:
            record_model_call(
                db,
                llm_result,
                trace_id=trace_id,
                trace_step_id=trace_step_id,
            )

        answer = llm_result.content.strip() or ABSTENTION_TEXT
        citations, invalid_citations = resolve_citations(answer, chunks)
        abstention = is_abstention_text(answer)

        return RAGDraftResult(
            answer=answer,
            citations=citations,
            invalid_citations=invalid_citations,
            is_abstention=abstention,
            llm_result=llm_result,
        )
