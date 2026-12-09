# MediFlow AI — Exhibition Readiness Report

Date: 2026-12-09  
Branch: `main` (local working changes, **not committed/pushed**)

## Summary
MediFlow AI was audited and extended in-place (no replacement app, no frontend redesign). The existing pharma order-management system was kept intact and augmented with a real local RAG pipeline and a demo-stable AI execution path.

## What was already implemented (verified)
- Flask + SQLAlchemy + JWT + RBAC backend with PostgreSQL.
- Core modules: auth, medicines, inventory/batches, orders (FEFO allocation), invoices/payments, analytics/reports, notifications.
- AI assistant foundations: `/api/ai/chat`, `/api/ai/chat/stream`, `/api/ai/status`, conversation/message persistence, read-only tool registry (9 business tools), prompt-injection/medical guardrails, provider abstraction (Ollama/OpenAI-compatible), SSE streaming endpoint.
- Frontend React/Vite Soft UI pages including AI Insights.

## What was missing / risky
- No real RAG (no document ingestion/chunking/embeddings/vector search/citations).
- No document upload/list/delete/search API or UI.
- Local CPU LLM latency risk: `qwen3-coder:latest` (30.5B) was real but too slow (~7 min/request). `qwen3:4b` worked for tool-calling but full multi-round chat was slow on CPU.
- Needed exhibition runbook/readiness/RAG/runtime docs.

## What was implemented/fixed
- **Real RAG pipeline (local, additive):**
  - New models: `KnowledgeDocument`, `KnowledgeChunk` (`backend/app/models.py`).
  - Alembic migration: `backend/migrations/versions/c4d8e2f1a9b0_knowledge_documents_rag.py` (applied).
  - New service: `backend/app/services/rag.py` (PDF/TXT/MD/DOCX extraction, validation, chunking, Ollama embeddings via `/api/embed`, cosine similarity search, owner scoping, persistence, deletion).
  - New tool: `search_knowledge_documents` (read-only) added to AI tool registry/schemas/labels/deterministic planner.
  - New API endpoints (JWT + `reports:view`, owner-scoped): `GET/POST /api/ai/documents`, `DELETE /api/ai/documents/<id>`, `POST /api/ai/documents/search`.
  - Frontend AI Insights: Document Knowledge (RAG) panel (upload/list/delete/status/search/citations) and RAG starter prompt.
  - Config: RAG settings in `backend/app/config.py` and `backend/.env.example`; `pypdf` added to `backend/requirements.txt`; `backend/instance/` gitignored.
- **AI latency/stability fix for CPU demo:**
  - Added `AI_DETERMINISTIC_TOOL_PLAN` (config/env). When enabled, MediFlow pre-runs deterministic read-only tools (DB/RAG) and makes one real LLM summarization call. This preserves real Ollama responses + real grounding and avoids slow multi-round tool-selection on CPU.
  - Local demo `.env` set to `LLM_MODEL=qwen3:4b`, `AI_DETERMINISTIC_TOOL_PLAN=true`, `LLM_NUM_CTX=4096`, `LLM_MAX_TOKENS=700`, `AI_MAX_TOOL_RESULT_CHARS=4500` (local only, not committed).
- **Prompt/grounding:** system prompt updated to require document citations and to separate business facts from document-policy citations.

## Verification (actual)
- `pytest -q`: **118 passed, 1 skipped, 0 failed** (exit 0).
- `python -m pyflakes app`: clean.
- `npm run lint`: pass (4 pre-existing warnings).
- `npm run build`: pass.
- `flask db heads` / `flask db current`: `c4d8e2f1a9b0 (head)`.

## Runtime verification (actual local)
- PostgreSQL: ready (local bundled instance on configured port).
- Ollama: running. Models available included `qwen3:4b` and `nomic-embed-text`.
- Backend: `/api/health/ready` returned ready.
- Auth: admin demo login succeeded.
- AI status: enabled, provider `ollama`, model `qwen3:4b`, streaming true.
- RAG smoke: indexed `pharmacy_inventory_policy.txt` (DOC-1001) for admin, 1 chunk, embedding `nomic-embed-text`; semantic search returned policy passage (score ~0.79) with citation.
- Document API: upload endpoint returned `201 indexed`; list/search/delete verified.
- Real AI chat (Ollama, grounded):
  - "Which medicines are running low?" → real answer with low-stock items from DB; source `get_low_stock_medicines` (~186s on CPU).
  - "What does our uploaded policy say about handling near-expiry medicines?" → real answer citing `pharmacy inventory policy, p. 1` and quarantining rule; sources included `search_knowledge_documents` (~183s).
  - Streaming endpoint `/api/ai/chat/stream` returned SSE status + done with grounded answer and source (`get_pending_orders`).

## Security checks (preserved/confirmed)
- JWT required on AI/RAG endpoints; `reports:view` permission enforced.
- Conversation ownership enforced; document queries/CRUD scoped by `owner_user_id`.
- Read-only AI tools only; no SQL tool; no mutating tools.
- Medical/prompt-injection guardrails preserved.
- Uploaded docs treated as untrusted data in prompt; file type/size validation; stored under per-user local folder.

## Known limitations
- CPU-only LLM latency is high (qwen3:4b real responses ~2-3 minutes). Deterministic-first mode reduces calls to 1 but cannot make CPU fast.
- Streaming currently emits status + final answer reliably; incremental token deltas may be limited in deterministic-first path (answer still returned).
- PDF extraction is text-extraction based (pypdf); scanned/image-only PDFs are not OCR'd.
- RAG uses local cosine similarity over stored chunk vectors (suitable for demo scale), not pgvector.
- Frontend automated UI E2E was not run via browser automation; API/runtime flows were verified directly.

## Exhibition readiness (honest)
- **Ready:** core app, auth/RBAC, PostgreSQL integration, real Ollama responses, real RAG ingestion/search/citations, combined DB+RAG grounding, docs/startup.
- **Use with care:** allow 2-3 minutes per AI answer on this CPU; keep Ollama warm; use prepared demo questions.
