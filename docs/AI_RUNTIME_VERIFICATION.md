# AI Runtime Verification

Date: 2026-12-09

## Environment (observed)
- OS: Windows (local workspace)
- Python: 3.12 (backend venv)
- PostgreSQL: local bundled PG (started, ready)
- Ollama: running at `http://127.0.0.1:11434`

## Models
- Chat model selected for demo: `qwen3:4b` (Ollama, tool-capable).
- Embedding model: `nomic-embed-text` (Ollama, pulled locally).
- Previous configured model: `qwen3-coder:latest` (30.5B) — real but too slow on CPU (~7 min for one response).

## Live checks
- `GET /api/health/ready` -> ready.
- `POST /api/auth/login` (admin demo) -> success.
- `GET /api/ai/status` -> enabled / provider=ollama / model=qwen3:4b / streaming=true.
- `POST /api/ai/chat` (low stock) -> real grounded answer; source `get_low_stock_medicines`.
- `POST /api/ai/documents/search` (near-expiry policy) -> returned `pharmacy inventory policy, p. 1` passage.
- `POST /api/ai/chat` (RAG policy question) -> real answer with policy citation and `search_knowledge_documents` source.
- `POST /api/ai/chat/stream` (pending orders) -> SSE status + done event; grounded answer; source `get_pending_orders`.

## Latency notes
- CPU-only local inference is slow. Observed ~2-3 minutes per response with `qwen3:4b`.
- Mitigation applied: `AI_DETERMINISTIC_TOOL_PLAN=true` (pre-run deterministic DB/RAG tools, then one LLM summarization call). This keeps answers real and grounded while reducing LLM round-trips.

## Safety notes
- No fake AI responses in live mode.
- No secrets/API keys committed.
- AI tools are read-only; RAG scoped per user.
