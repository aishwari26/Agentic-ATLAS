import re
from dataclasses import dataclass

import tiktoken

ENCODING_NAME = "cl100k_base"
_ENCODER: tiktoken.Encoding | None = None

_PARAGRAPH_SPLIT_RE = re.compile(r"\n\s*\n+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class ParsedSection:
    section_heading: str
    page_number: int | None
    text: str


@dataclass(frozen=True)
class TextChunk:
    chunk_index: int
    section_heading: str
    page_number: int | None
    content: str
    token_count: int


def get_tokenizer() -> tiktoken.Encoding:
    global _ENCODER
    if _ENCODER is None:
        _ENCODER = tiktoken.get_encoding(ENCODING_NAME)
    return _ENCODER


def count_tokens(text: str) -> int:
    if not text:
        return 0
    return len(get_tokenizer().encode(text))


def _split_oversized_text(text: str, max_tokens: int, overlap_tokens: int) -> list[str]:
    """Splits text strictly by token window when a single unit exceeds max_tokens."""
    enc = get_tokenizer()
    tokens = enc.encode(text)
    if len(tokens) <= max_tokens:
        return [text.strip()] if text.strip() else []

    step = max(1, max_tokens - overlap_tokens)
    pieces: list[str] = []
    start = 0
    while start < len(tokens):
        end = min(len(tokens), start + max_tokens)
        decoded = enc.decode(tokens[start:end]).strip()
        if decoded:
            pieces.append(decoded)
        if end >= len(tokens):
            break
        start += step
    return pieces


def _tail_overlap_units(units: list[str], overlap_tokens: int) -> list[str]:
    """Returns trailing units whose combined token count stays near overlap_tokens."""
    if overlap_tokens <= 0 or not units:
        return []
    selected: list[str] = []
    total = 0
    for unit in reversed(units):
        unit_tokens = count_tokens(unit)
        if selected and total + unit_tokens > overlap_tokens:
            break
        selected.append(unit)
        total += unit_tokens
        if total >= overlap_tokens:
            break
    selected.reverse()
    return selected


def _pack_units(
    units: list[str],
    max_tokens: int,
    overlap_tokens: int,
    joiner: str,
) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    current_tokens = 0

    for unit in units:
        unit = unit.strip()
        if not unit:
            continue
        unit_tokens = count_tokens(unit)
        if unit_tokens > max_tokens:
            if current:
                chunks.append(joiner.join(current).strip())
                current = []
                current_tokens = 0
            chunks.extend(_split_oversized_text(unit, max_tokens, overlap_tokens))
            continue

        sep_tokens = 1 if current else 0
        if current and current_tokens + sep_tokens + unit_tokens > max_tokens:
            chunks.append(joiner.join(current).strip())
            overlap_units = _tail_overlap_units(current, overlap_tokens)
            current = list(overlap_units)
            current_tokens = count_tokens(joiner.join(current)) if current else 0

        current.append(unit)
        current_tokens = count_tokens(joiner.join(current))

    if current:
        final = joiner.join(current).strip()
        if final:
            chunks.append(final)
    return chunks


def chunk_sections(
    sections: list[ParsedSection],
    *,
    chunk_size_tokens: int = 650,
    chunk_overlap_tokens: int = 100,
) -> list[TextChunk]:
    """Chunks parsed sections while never merging across section heading boundaries."""
    if chunk_size_tokens <= 0:
        raise ValueError("chunk_size_tokens must be positive.")
    if chunk_overlap_tokens < 0 or chunk_overlap_tokens >= chunk_size_tokens:
        raise ValueError("chunk_overlap_tokens must be >= 0 and < chunk_size_tokens.")

    results: list[TextChunk] = []
    next_index = 0

    for section in sections:
        body = section.text.strip()
        if not body:
            continue

        total_tokens = count_tokens(body)
        if total_tokens <= chunk_size_tokens:
            results.append(
                TextChunk(
                    chunk_index=next_index,
                    section_heading=section.section_heading,
                    page_number=section.page_number,
                    content=body,
                    token_count=total_tokens,
                )
            )
            next_index += 1
            continue

        paragraphs = [p.strip() for p in _PARAGRAPH_SPLIT_RE.split(body) if p.strip()]
        units: list[str] = []
        for para in paragraphs:
            if count_tokens(para) > chunk_size_tokens:
                sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(para) if s.strip()]
                units.extend(sentences)
            else:
                units.append(para)

        packed = _pack_units(units, chunk_size_tokens, chunk_overlap_tokens, "\n\n")
        for piece in packed:
            results.append(
                TextChunk(
                    chunk_index=next_index,
                    section_heading=section.section_heading,
                    page_number=section.page_number,
                    content=piece,
                    token_count=count_tokens(piece),
                )
            )
            next_index += 1

    return results
