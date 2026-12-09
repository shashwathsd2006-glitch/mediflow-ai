"""Local RAG pipeline for pharmacy business documents.

Design goals:
- real document ingestion and semantic retrieval (no fake answers)
- local Ollama embeddings by default
- PostgreSQL persistence via KnowledgeDocument/KnowledgeChunk
- owner-scoped access control
- no new infrastructure
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import urllib.request
from pathlib import Path

from flask import current_app

from ..extensions import db
from ..models import KnowledgeChunk, KnowledgeDocument, utcnow
from ..utils import next_business_id

ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md", ".docx"}
ALLOWED_MIME_TYPES = {
    "application/pdf",
    "text/plain",
    "text/markdown",
    "text/x-markdown",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/octet-stream",  # some browsers
}


class RAGError(ValueError):
    pass


def _config(name, default=None):
    return current_app.config.get(name, default)


def _docs_dir() -> Path:
    configured = _config("RAG_DOCUMENT_DIR") or ""
    base = Path(configured) if configured else Path(current_app.root_path).parent / "instance" / "knowledge_documents"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _safe_filename(name: str) -> str:
    name = os.path.basename(name or "document").strip().replace("\x00", "")
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip(" ._")
    return name[:120] or "document"


def allowed_document(filename: str, content_type: str | None) -> bool:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return False
    if content_type and content_type not in ALLOWED_MIME_TYPES:
        # allow common plain text browser types
        if not (content_type.startswith("text/") and ext in {".txt", ".md"}):
            return False
    return True


def validate_upload(file_storage) -> tuple[str, str, bytes]:
    if not file_storage or not file_storage.filename:
        raise RAGError("Select a document to upload.")
    filename = _safe_filename(file_storage.filename)
    ext = Path(filename).suffix.lower()
    content_type = (file_storage.content_type or "").split(";")[0].strip().lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise RAGError("Only PDF, TXT, Markdown, or DOCX documents are supported.")
    if content_type and not allowed_document(filename, content_type):
        raise RAGError("The uploaded file type is not supported.")

    data = file_storage.read()
    max_mb = int(_config("RAG_MAX_UPLOAD_MB", 10))
    max_bytes = max_mb * 1024 * 1024
    if not data:
        raise RAGError("The uploaded document is empty.")
    if len(data) > max_bytes:
        raise RAGError(f"Document is too large. Maximum size is {max_mb} MB.")
    return filename, content_type or "application/octet-stream", data


def extract_pages(filename: str, data: bytes) -> list[dict]:
    ext = Path(filename).suffix.lower()
    if ext in {".txt", ".md"}:
        text = data.decode("utf-8", errors="replace").strip()
        if not text:
            raise RAGError("The text document contains no readable content.")
        return [{"page_number": 1, "text": text}]
    if ext == ".pdf":
        return _extract_pdf_pages(data)
    if ext == ".docx":
        text = _extract_docx_text(data)
        if not text.strip():
            raise RAGError("The DOCX document contains no readable text.")
        return [{"page_number": 1, "text": text}]
    raise RAGError("Unsupported document type.")


def _extract_pdf_pages(data: bytes) -> list[dict]:
    try:
        from pypdf import PdfReader
    except Exception as error:  # pragma: no cover
        raise RAGError("PDF extraction dependency is unavailable.") from error

    import io

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as error:
        raise RAGError("The PDF file could not be read. It may be corrupted.") from error

    pages = []
    for index, page in enumerate(reader.pages, start=1):
        try:
            text = (page.extract_text() or "").strip()
        except Exception:
            text = ""
        if text:
            pages.append({"page_number": index, "text": text})
    if not pages:
        raise RAGError(
            "No readable text was extracted from the PDF. Scanned/image-only PDFs "
            "are not supported by the current local extractor."
        )
    return pages


def _extract_docx_text(data: bytes) -> str:
    import io
    import zipfile
    from xml.etree import ElementTree

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            with archive.open("word/document.xml") as handle:
                xml = handle.read()
    except Exception as error:
        raise RAGError("The DOCX file could not be read. It may be corrupted.") from error

    try:
        root = ElementTree.fromstring(xml)
    except Exception as error:
        raise RAGError("The DOCX document content could not be parsed.") from error

    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    parts = []
    for para in root.findall(".//w:p", ns):
        texts = [node.text for node in para.findall(".//w:t", ns) if node.text]
        if texts:
            parts.append("".join(texts).strip())
    return "\n".join(part for part in parts if part).strip()


def chunk_pages(pages: list[dict], chunk_size: int, overlap: int) -> list[dict]:
    chunk_size = max(200, min(int(chunk_size), 8000))
    overlap = max(0, min(int(overlap), chunk_size - 50))
    chunks = []
    for page in pages:
        text = re.sub(r"\s+", " ", (page.get("text") or "")).strip()
        if not text:
            continue
        start = 0
        page_number = page.get("page_number")
        while start < len(text):
            end = min(len(text), start + chunk_size)
            chunk_text = text[start:end].strip()
            if chunk_text:
                chunks.append({"page_number": page_number, "content": chunk_text})
            if end >= len(text):
                break
            start = max(0, end - overlap)
    if not chunks:
        raise RAGError("The document did not produce any indexable text chunks.")
    return chunks


def _ollama_embed(texts: list[str]) -> list[list[float]]:
    base_url = (_config("RAG_EMBEDDING_BASE_URL") or _config("LLM_BASE_URL") or "http://127.0.0.1:11434").rstrip("/")
    model = _config("RAG_EMBEDDING_MODEL") or "nomic-embed-text"
    timeout = int(_config("RAG_EMBEDDING_TIMEOUT", 60))
    payload = json.dumps({"model": model, "input": texts}).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url}/api/embed",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except Exception as error:
        raise RAGError(f"Embedding model request failed: {error.__class__.__name__}.") from error

    vectors = body.get("embeddings")
    if not isinstance(vectors, list):
        # older/alternate shape
        single = body.get("embedding")
        if isinstance(single, list):
            vectors = [single]
    if not isinstance(vectors, list) or len(vectors) != len(texts):
        raise RAGError("The embedding model returned an invalid response.")
    normalized = []
    for vector in vectors:
        if not isinstance(vector, list) or not vector:
            raise RAGError("The embedding model returned an empty vector.")
        normalized.append([float(value) for value in vector])
    return normalized


def _openai_embed(texts: list[str]) -> list[list[float]]:
    base_url = (_config("RAG_EMBEDDING_BASE_URL") or "https://api.openai.com/v1").rstrip("/")
    model = _config("RAG_EMBEDDING_MODEL") or "text-embedding-3-small"
    api_key = _config("RAG_EMBEDDING_API_KEY") or ""
    timeout = int(_config("RAG_EMBEDDING_TIMEOUT", 60))
    if not api_key:
        raise RAGError("An embedding API key is required for the configured provider.")
    payload = json.dumps({"model": model, "input": texts}).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url}/embeddings",
        data=payload,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.loads(response.read().decode("utf-8"))
    except Exception as error:
        raise RAGError(f"Embedding model request failed: {error.__class__.__name__}.") from error
    rows = body.get("data")
    if not isinstance(rows, list) or len(rows) != len(texts):
        raise RAGError("The embedding provider returned an invalid response.")
    rows = sorted(rows, key=lambda row: row.get("index", 0))
    return [[float(v) for v in row["embedding"]] for row in rows]


def embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    provider = (_config("RAG_EMBEDDING_PROVIDER") or _config("LLM_PROVIDER") or "ollama").lower()
    if provider in ("openai", "openai-compatible"):
        return _openai_embed(texts)
    return _ollama_embed(texts)


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return -1.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0 or nb <= 0:
        return -1.0
    return dot / (math.sqrt(na) * math.sqrt(nb))


def index_document_for_user(user, file_storage) -> KnowledgeDocument:
    filename, content_type, data = validate_upload(file_storage)
    sha256 = hashlib.sha256(data).hexdigest()
    ext = Path(filename).suffix.lower()

    existing = KnowledgeDocument.query.filter_by(owner_user_id=user.id, sha256=sha256).first()
    if existing and existing.status == "indexed":
        return existing

    pages = extract_pages(filename, data)
    chunks = chunk_pages(
        pages,
        int(_config("RAG_CHUNK_SIZE", 1200)),
        int(_config("RAG_CHUNK_OVERLAP", 200)),
    )

    doc_id = existing.id if existing else next_business_id("knowledge_document", "DOC", 1000, width=4)
    storage_dir = _docs_dir() / str(user.id)
    storage_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{doc_id}{ext}"
    storage_path = storage_dir / stored_name
    storage_path.write_bytes(data)

    document = existing or KnowledgeDocument(
        id=doc_id,
        owner_user_id=user.id,
        filename=filename,
        content_type=content_type,
        file_size=len(data),
        storage_path=str(storage_path),
        sha256=sha256,
    )
    if existing:
        # re-index existing failed/changed record
        KnowledgeChunk.query.filter_by(document_id=existing.id).delete()
        document.filename = filename
        document.content_type = content_type
        document.file_size = len(data)
        document.storage_path = str(storage_path)
        document.error_message = None
    else:
        db.session.add(document)

    title = Path(filename).stem.replace("_", " ").replace("-", " ").strip() or filename
    document.title = title[:200]
    document.status = "processing"
    document.page_count = len(pages)
    document.chunk_count = 0
    document.embedding_model = _config("RAG_EMBEDDING_MODEL") or "nomic-embed-text"
    document.indexed_at = None
    db.session.flush()

    try:
        vectors = embed_texts([chunk["content"] for chunk in chunks])
        for index, (chunk, vector) in enumerate(zip(chunks, vectors)):
            db.session.add(
                KnowledgeChunk(
                    document_id=document.id,
                    owner_user_id=user.id,
                    chunk_index=index,
                    page_number=chunk.get("page_number"),
                    content=chunk["content"],
                    embedding_json=json.dumps(vector),
                )
            )
        document.chunk_count = len(chunks)
        document.status = "indexed"
        document.indexed_at = utcnow()
        db.session.commit()
        return document
    except Exception as error:
        db.session.rollback()
        # persist failure state without leaving orphan chunks
        failed = KnowledgeDocument.query.filter_by(id=document.id, owner_user_id=user.id).first()
        if failed is None:
            failed = KnowledgeDocument(
                id=doc_id,
                owner_user_id=user.id,
                title=title[:200],
                filename=filename,
                content_type=content_type,
                file_size=len(data),
                storage_path=str(storage_path),
                sha256=sha256,
                page_count=len(pages),
                chunk_count=0,
                embedding_model=_config("RAG_EMBEDDING_MODEL") or "nomic-embed-text",
            )
            db.session.add(failed)
        KnowledgeChunk.query.filter_by(document_id=failed.id).delete(synchronize_session=False)
        failed.status = "failed"
        failed.chunk_count = 0
        failed.error_message = str(error)[:1000]
        failed.indexed_at = None
        db.session.commit()
        raise


def list_documents_for_user(user) -> list[KnowledgeDocument]:
    return (
        KnowledgeDocument.query.filter_by(owner_user_id=user.id)
        .order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id.desc())
        .all()
    )


def get_document_for_user(user, document_id: str) -> KnowledgeDocument | None:
    return KnowledgeDocument.query.filter_by(id=document_id, owner_user_id=user.id).first()


def delete_document_for_user(user, document_id: str) -> bool:
    document = get_document_for_user(user, document_id)
    if document is None:
        return False
    path = Path(document.storage_path)
    db.session.delete(document)
    db.session.commit()
    try:
        if path.exists() and _docs_dir().resolve() in path.resolve().parents:
            path.unlink()
    except Exception:
        pass
    return True


def search_documents_for_user(user, query: str, *, top_k: int | None = None) -> dict:
    query = (query or "").strip()
    if not query:
        raise RAGError("A search question is required.")
    top_k = max(1, min(int(top_k or _config("RAG_TOP_K", 4)), 10))

    docs = KnowledgeDocument.query.filter_by(owner_user_id=user.id, status="indexed").all()
    if not docs:
        return {
            "query": query,
            "matches": [],
            "message": "No indexed documents are available for your account.",
        }

    query_vector = embed_texts([query])[0]
    chunks = (
        KnowledgeChunk.query.join(KnowledgeDocument)
        .filter(KnowledgeChunk.owner_user_id == user.id, KnowledgeDocument.status == "indexed")
        .all()
    )

    scored = []
    for chunk in chunks:
        try:
            vector = json.loads(chunk.embedding_json)
        except Exception:
            continue
        score = _cosine(query_vector, vector)
        if score < 0.15:
            continue
        scored.append((score, chunk))
    scored.sort(key=lambda item: item[0], reverse=True)

    max_chars = int(_config("RAG_MAX_CONTEXT_CHARS", 6000))
    used = 0
    matches = []
    for score, chunk in scored:
        if len(matches) >= top_k:
            break
        snippet = chunk.content.strip()
        remaining = max_chars - used
        if remaining <= 0:
            break
        if len(snippet) > remaining:
            snippet = snippet[:remaining].rstrip() + "..."
        used += len(snippet)
        doc = chunk.document
        matches.append(
            {
                "documentId": doc.id,
                "title": doc.title,
                "filename": doc.filename,
                "pageNumber": chunk.page_number,
                "chunkIndex": chunk.chunk_index,
                "score": round(float(score), 4),
                "snippet": snippet,
                "citation": f"{doc.title}" + (f", p. {chunk.page_number}" if chunk.page_number else ""),
            }
        )

    return {
        "query": query,
        "matchCount": len(matches),
        "matches": matches,
        "message": None if matches else "No relevant document passages were found for that question.",
    }


def serialize_document(document: KnowledgeDocument) -> dict:
    return {
        "document_id": document.id,
        "title": document.title,
        "filename": document.filename,
        "content_type": document.content_type,
        "file_size": document.file_size,
        "status": document.status,
        "page_count": document.page_count,
        "chunk_count": document.chunk_count,
        "embedding_model": document.embedding_model,
        "error_message": document.error_message,
        "indexed_at": document.indexed_at.isoformat() if document.indexed_at else None,
        "created_at": document.created_at.isoformat() if document.created_at else None,
    }
