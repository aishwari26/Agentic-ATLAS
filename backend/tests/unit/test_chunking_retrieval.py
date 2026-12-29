import io
import json
from uuid import uuid4

import httpx
import pytest
from docx import Document as DocxDocument

from app.config import Settings
from app.core.errors import AppError
from app.services.chunking import ParsedSection, chunk_sections, count_tokens
from app.services.embeddings import EmbeddingClient, estimate_embedding_cost
from app.services.ingestion import extract_document_sections, validate_upload_file
from app.services.retrieval import build_or_tsquery, compute_rrf_scores, normalize_sigmoid


def _unit_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "APP_ENV": "test",
        "SECRET_KEY": "unit-test-secret-key-at-least-16-chars",
        "DATABASE_URL": "postgresql+psycopg://atlas:atlas@localhost:5432/atlas",
        "REDIS_URL": "redis://localhost:6379/0",
        "EMBEDDING_API_KEY": "",
        "EMBEDDING_BASE_URL": "",
        "EMBEDDING_MODEL_NAME": "text-embedding-3-small",
        "EMBEDDING_DIMENSION": 4,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_chunk_sections_respects_heading_boundary_and_overlap() -> None:
    para = " ".join(["leave policy applies to all full-time employees."] * 40)
    sections = [
        ParsedSection(section_heading="4.2 Casual Leave", page_number=1, text=para),
        ParsedSection(
            section_heading="4.3 Sick Leave",
            page_number=1,
            text="Employees receive 10 sick leave days per year.",
        ),
    ]
    chunks = chunk_sections(sections, chunk_size_tokens=150, chunk_overlap_tokens=30)
    assert len(chunks) >= 3
    # Last chunk strictly holds Section 4.3 without mixing Section 4.2 content.
    assert chunks[-1].section_heading == "4.3 Sick Leave"
    assert "casual" not in chunks[-1].content.lower()
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert all(c.token_count == count_tokens(c.content) for c in chunks)


def test_extract_markdown_and_docx_sections() -> None:
    md_bytes = (
        "# HR-01 Leave Policy\n\n"
        "## 4.2 Casual Leave\n12 casual leave days per year.\n\n"
        "## 4.3 Sick Leave\n10 sick leave days per year.\n"
    ).encode("utf-8")
    md_sections, pages = extract_document_sections("HR-01_leave_policy.md", md_bytes)
    assert pages == 1
    headings = [s.section_heading for s in md_sections]
    assert "4.2 Casual Leave" in headings
    assert "4.3 Sick Leave" in headings

    docx_doc = DocxDocument()
    docx_doc.add_heading("4.4 Earned Leave", level=2)
    docx_doc.add_paragraph("18 earned leave days per year.")
    buf = io.BytesIO()
    docx_doc.save(buf)
    docx_sections, docx_pages = extract_document_sections("policy.docx", buf.getvalue())
    assert docx_pages >= 1
    assert docx_sections[0].section_heading == "4.4 Earned Leave"
    assert "18 earned leave" in docx_sections[0].text


def test_validate_upload_file_rules() -> None:
    assert validate_upload_file("../folder/HR-01.md", b"# Hello") == "HR-01.md"

    with pytest.raises(AppError) as bad_ext:
        validate_upload_file("script.exe", b"abc")
    assert bad_ext.value.code == "UNSUPPORTED_FILE_TYPE"

    with pytest.raises(AppError) as empty:
        validate_upload_file("doc.txt", b"")
    assert empty.value.code == "EMPTY_FILE"


def test_rrf_and_tsquery_and_sigmoid() -> None:
    a, b, c = uuid4(), uuid4(), uuid4()
    scores, vr, fr = compute_rrf_scores([a, b], [b, c], k=60)
    assert vr == {a: 1, b: 2}
    assert fr == {b: 1, c: 2}
    assert scores[b] > scores[a]
    assert scores[a] > scores[c]

    ts = build_or_tsquery("How many casual leave days do I get? HR-01!")
    assert ts is not None
    assert "casual" in ts and "hr" in ts and "01" in ts and " | " in ts
    assert build_or_tsquery("???") is None

    assert normalize_sigmoid(0.0) == pytest.approx(0.5)
    assert normalize_sigmoid(10.0) > 0.99
    assert normalize_sigmoid(-10.0) < 0.01


def test_embedding_client_unconfigured_raises() -> None:
    client = EmbeddingClient(_unit_settings())
    with pytest.raises(AppError) as exc_info:
        client.embed_query("casual leave")
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "EMBEDDING_NOT_CONFIGURED"


def test_embedding_client_retries_and_validates_dimension() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, json={"error": "temporary"})
        body = json.loads(request.content)
        data = [
            {"index": i, "embedding": [0.1, 0.2, 0.3, 0.4]}
            for i in range(len(body["input"]))
        ]
        return httpx.Response(200, json={"data": data, "usage": {"prompt_tokens": 12}})

    settings = _unit_settings(EMBEDDING_API_KEY="test-key", LLM_MAX_RETRIES=2)
    client = EmbeddingClient(settings, transport=httpx.MockTransport(handler))
    res = client.embed_texts(["hello", "world"])
    assert attempts == 2
    assert len(res.vectors) == 2
    assert res.prompt_tokens == 12
    assert res.cost_usd == estimate_embedding_cost("text-embedding-3-small", 12)

    bad_dim_client = EmbeddingClient(
        _unit_settings(EMBEDDING_API_KEY="test-key", EMBEDDING_DIMENSION=1536),
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(AppError) as dim_err:
        bad_dim_client.embed_texts(["hello"])
    assert dim_err.value.code == "EMBEDDING_DIMENSION_MISMATCH"
