import argparse
import logging
import re
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import cast, func, select, update
from sqlalchemy.dialects.postgresql import JSONB

from app.config import get_settings
from app.core.logging import configure_logging
from app.db.models import (
    Document,
    DocumentChunk,
    DocumentDepartment,
    DocumentStatus,
    User,
    UserRole,
)
from app.db.session import SessionLocal
from app.services.embeddings import EmbeddingClient
from app.services.ingestion import (
    compute_content_hash,
    create_document_record,
    ingest_document,
    normalize_access_level,
)

logger = logging.getLogger(__name__)

_SKIP_PREFIXES = ("HR-99", "IT-99")
_VERSION_RE = re.compile(r"\*\*Version:\*\*\s*([0-9]+(?:\.[0-9]+)*)", re.IGNORECASE)
_ACCESS_RE = re.compile(r"\*\*Access Level:\*\*\s*(internal|restricted)", re.IGNORECASE)


def _infer_department(filename: str) -> DocumentDepartment:
    upper = filename.upper()
    if upper.startswith("HR-"):
        return DocumentDepartment.HR
    if upper.startswith("IT-"):
        return DocumentDepartment.IT
    if upper.startswith("FIN-"):
        return DocumentDepartment.FINANCE
    return DocumentDepartment.GENERAL


def _extract_title(content: str, fallback_stem: str) -> str:
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()
    return fallback_stem.replace("_", " ").replace("-", " ").title()


def _extract_version_tuple(content: str) -> tuple[int, ...]:
    match = _VERSION_RE.search(content)
    if not match:
        return (1, 0)
    return tuple(int(part) for part in match.group(1).split("."))


def _extract_access_level(content: str) -> str:
    match = _ACCESS_RE.search(content)
    return normalize_access_level(match.group(1) if match else "internal")


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest Acme Corp seed documents.")
    default_docs_dir = Path(__file__).resolve().parents[2] / "data" / "documents"
    parser.add_argument("--docs-dir", type=Path, default=default_docs_dir)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    settings = get_settings()
    configure_logging(settings.APP_ENV)

    docs_dir: Path = args.docs_dir
    if not docs_dir.exists():
        logger.error("Documents directory does not exist", extra={"docs_dir": str(docs_dir)})
        sys.exit(1)

    files = [
        p
        for p in docs_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() in {".md", ".txt", ".pdf", ".docx"}
        and not p.name.upper().startswith(_SKIP_PREFIXES)
    ]
    if not files:
        logger.error("No eligible documents found", extra={"docs_dir": str(docs_dir)})
        sys.exit(1)

    records = []
    for file_path in files:
        content_bytes = file_path.read_bytes()
        text_preview = content_bytes.decode("utf-8", errors="replace")
        records.append(
            {
                "path": file_path,
                "bytes": content_bytes,
                "title": _extract_title(text_preview, file_path.stem),
                "department": _infer_department(file_path.name),
                "version_tuple": _extract_version_tuple(text_preview),
                "access_level": _extract_access_level(text_preview),
                "content_hash": compute_content_hash(content_bytes),
            }
        )

    # Ensures v1.0 always ingests before v2.0 for same-title documents (e.g., FIN-02).
    records.sort(
        key=lambda r: (
            r["department"].value,
            r["title"].lower(),
            r["version_tuple"],
            r["path"].name,
        )
    )

    if args.dry_run:
        for r in records:
            print(
                f"{r['department'].value:7s} | v{'.'.join(map(str, r['version_tuple'])):3s} "
                f"| {r['access_level']:10s} | {r['title']} ({r['path'].name})"
            )
        print(f"Total eligible: {len(records)}")
        return

    embedding_client = EmbeddingClient(settings)
    ingested = skipped = failed = 0

    with SessionLocal() as db:
        admin = db.scalar(
            select(User)
            .where(User.role == UserRole.ADMIN, User.is_active.is_(True))
            .order_by(User.created_at.asc())
        )
        if admin is None:
            logger.error("No active admin user found. Run `python -m app.db.seed` first.")
            sys.exit(1)

        for r in records:
            existing = db.scalar(
                select(Document).where(
                    func.lower(Document.title) == r["title"].lower(),
                    Document.department == r["department"],
                    Document.content_hash == r["content_hash"],
                    Document.status == DocumentStatus.READY,
                )
            )
            if existing is not None:
                if existing.access_level != r["access_level"]:
                    existing.access_level = r["access_level"]
                    db.execute(
                        update(DocumentChunk)
                        .where(DocumentChunk.document_id == existing.id)
                        .values(
                            metadata_=DocumentChunk.metadata_.op("||")(
                                cast({"access_level": r["access_level"]}, JSONB)
                            )
                        )
                    )
                    db.commit()
                skipped += 1
                continue

            doc = create_document_record(
                db,
                filename=r["path"].name,
                title=r["title"],
                department=r["department"],
                content_bytes=r["bytes"],
                uploaded_by=admin.id,
                access_level=r["access_level"],
            )
            try:
                ingest_document(
                    db,
                    doc.id,
                    r["bytes"],
                    settings,
                    embedding_client=embedding_client,
                )
                ingested += 1
            except Exception as exc:
                failed += 1
                logger.error(
                    "Failed to ingest seed document",
                    extra={"file": r["path"].name, "error": str(exc)},
                )

    print(f"Seed ingestion finished: ingested={ingested}, skipped={skipped}, failed={failed}")
    if failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
