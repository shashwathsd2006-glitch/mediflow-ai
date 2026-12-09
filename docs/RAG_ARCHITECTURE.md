# MediFlow AI RAG Architecture

## Goal
Provide real Retrieval-Augmented Generation over pharmacy business documents, grounded in retrieved passages and scoped to the authenticated user.

## Components
- **Upload/API**: `backend/app/blueprints/ai.py`
  - `POST /api/ai/documents` (multipart file)
  - `GET /api/ai/documents`
  - `DELETE /api/ai/documents/<id>`
  - `POST /api/ai/documents/search`
- **RAG service**: `backend/app/services/rag.py`
- **Models**: `KnowledgeDocument`, `KnowledgeChunk` in `backend/app/models.py`
- **Migration**: `c4d8e2f1a9b0_knowledge_documents_rag.py`
- **AI tool integration**: `search_knowledge_documents` in `backend/app/services/ai_tools.py`
- **Prompt grounding**: `backend/app/services/ai_assistant.py`

## Pipeline
1. **Upload**: user uploads PDF/TXT/MD/DOCX (size/type validated).
2. **Extract**: text extracted (pypdf for PDF, XML parse for DOCX, UTF-8 decode for text/markdown).
3. **Chunk**: whitespace-normalized chunks with configurable size/overlap; page number retained when available.
4. **Embed**: local Ollama `POST /api/embed` with `nomic-embed-text` (configurable).
5. **Store**: document metadata + chunk text + embedding JSON in PostgreSQL; original file stored under `backend/instance/knowledge_documents/<user_id>/`.
6. **Retrieve**: embed query, cosine similarity over owner's indexed chunks, top-k matches above threshold.
7. **Generate**: LLM receives retrieved passages as tool results (untrusted data) and answers with citations.
8. **Cite**: sources include document title and page (e.g., `pharmacy inventory policy, p. 1`).

## Security & isolation
- Endpoints require JWT + `reports:view`.
- All document queries filtered by `owner_user_id`.
- AI tool receives current user and searches only that user's indexed docs.
- Retrieved document text is treated as untrusted data (prompt-injection guardrail).
- No direct LLM SQL access; no mutating AI tools.

## Configuration
- `RAG_EMBEDDING_PROVIDER` (default ollama)
- `RAG_EMBEDDING_MODEL` (default `nomic-embed-text`)
- `RAG_EMBEDDING_BASE_URL` (default Ollama URL)
- `RAG_EMBEDDING_TIMEOUT`
- `RAG_CHUNK_SIZE` / `RAG_CHUNK_OVERLAP`
- `RAG_TOP_K`
- `RAG_MAX_CONTEXT_CHARS`
- `RAG_MAX_UPLOAD_MB`

## Limitations
- Text extraction only for PDFs (no OCR for scanned PDFs).
- Cosine similarity in Python (fine for demo scale).
- Embedding model dimension changes require re-indexing (current MVP stores vectors as JSON per chunk).
