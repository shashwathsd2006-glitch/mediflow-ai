# AI Hybrid Routing Report

## Summary
The existing MediFlow AI assistant was extended with deterministic hybrid query routing so one chat endpoint can handle business data questions, uploaded-document questions, general conversation, and out-of-scope/live-data requests. Existing business intelligence, RAG, auth/RBAC, retailer isolation, medical guardrails, and streaming chat behavior were preserved. No mock/hardcoded answer path was added for generated responses; GENERAL and OUT_OF_SCOPE answers are produced by the real local Ollama model (`qwen3:4b` in local demo config).

## Routing Design
Routing is deterministic (regex/keyword intent classifier) to avoid an extra LLM classification call and to avoid unnecessary DB/RAG work.

Categories:
- `BUSINESS_QUERY`: pharmacy operations/data questions (inventory, stock, expiry, orders, sales, invoices, customers, recommendations, dashboard/KPI). Uses existing authorized read-only PostgreSQL tools. If the question also asks for uploaded policy/document guidance, RAG tool planning is included (mixed query).
- `DOCUMENT_QUERY`: uploaded policy/SOP/manual/document questions. Uses `search_knowledge_documents` (real RAG over PostgreSQL chunk metadata + local Ollama embeddings) and returns grounded answer with citations/sources.
- `GENERAL_QUERY`: general knowledge or casual conversation (e.g., "Explain machine learning", "Tell me a joke"). Calls real Ollama directly with a safe general system prompt; no DB tools and no RAG.
- `OUT_OF_SCOPE_QUERY`: requests requiring unavailable live/external capabilities (weather, live news/prices, web browsing, sending email/SMS, etc.) or medical advice. Medical advice remains blocked by the existing guardrail response. Other out-of-scope requests get an honest real Ollama response with explicit no-live-access limitation; no DB/RAG tools.

Safety precedence:
- Medical guardrail remains first (existing behavior/tests preserved).
- Prompt-injection/system-probe/SQL-exec attempts are routed through the guarded business path (strong guardrail prompt; no unsafe tools exposed).
- For GENERAL/OUT_OF_SCOPE, system prompt explicitly forbids inventing MediFlow business records/document citations and instructs honest limitation for live/external requests.

## Files Changed
- `backend/app/services/ai_assistant.py`
  - Added `classify_query()` and route patterns (`BUSINESS_QUERY`, `DOCUMENT_QUERY`, `GENERAL_QUERY`, `OUT_OF_SCOPE_QUERY`).
  - Added hybrid routing in `_turn_events()`: GENERAL/OUT_OF_SCOPE => real Ollama, no DB/RAG tools; BUSINESS/DOCUMENT => existing grounded DB/RAG tool path.
  - Added `_general_system_prompt()` with guardrails (no fabricated business/docs, honest live-data limitation, no secrets/prompt reveal, no medical advice).
  - Included `route` in done payload; added route to exports.
  - Improved deterministic fallback formatting for `search_knowledge_documents` results.
- `backend/app/blueprints/ai.py`
  - Included `route` in `/api/ai/chat` JSON response and `/api/ai/chat/stream` final SSE `done` payload.
- `backend/tests/test_ai_hybrid_routing.py` (new)
  - Classifier tests for all 4 categories.
  - Endpoint routing tests (fake provider, no real LLM) proving:
    - business query uses DB tools
    - document query uses RAG tool
    - general query uses Ollama path with no DB/RAG tools
    - out-of-scope weather query uses no DB/RAG tools and returns honest answer
    - mixed business+document query uses both DB and RAG tools
- `backend/tests/conftest.py`
  - Set `AI_DETERMINISTIC_TOOL_PLAN=False` in test config so tests are stable independent of local `.env` demo tuning (existing tests still pass).

## API/Behavior Notes
- No frontend redesign; frontend unchanged.
- `/api/ai/chat` and `/api/ai/chat/stream` now include `route` (additive field) for observability/debugging.
- Existing response fields preserved (`answer`, `sources`, `tool_calls`, `follow_ups`, `limited`, `conversation_id`).
- DB/RAG are not called for GENERAL/OUT_OF_SCOPE routes (saves latency and avoids unnecessary tool execution).

## Tests Run
Backend (venv):
- `.venv\Scripts\python.exe -m pytest tests/test_ai_hybrid_routing.py -q` => **6 passed**
- `.venv\Scripts\python.exe -m pytest -q` => **exit code 0** (full suite passed; 1 skipped)
- `.venv\Scripts\python.exe -m pyflakes app` => **clean**

Frontend:
- `npm run lint` => **pass** (4 pre-existing warnings: react-refresh/fast-refresh in existing UI/context files, one existing set-state-in-effect warning)
- `npm run build` => **pass** (production build succeeded)

## Real Ollama Smoke Checks (local runtime)
Environment: local Flask backend restarted with updated code, PostgreSQL connected, Ollama `qwen3:4b` (CPU). These are real model calls (slow on CPU).

| Prompt | Route | Tools used | Sources | Result |
|---|---|---:|---:|---|
| "Explain machine learning." | GENERAL_QUERY | none | 0 | Real Ollama answer returned (retry run). No DB/RAG calls. |
| "What is the weather today?" | OUT_OF_SCOPE_QUERY | none | 0 | Real Ollama honest limitation: no live weather/internet access; suggested checking weather service. No DB/RAG calls. |
| "Which medicines are low in stock?" | BUSINESS_QUERY | `get_inventory_summary` | 1 | Grounded DB-backed answer (real Ollama summarization over tool result). |
| "What does our uploaded policy say about near-expiry medicines?" | DOCUMENT_QUERY | `search_knowledge_documents` | 1 | RAG tool used and source returned (real Ollama + real indexed document). |
| "Which medicines are expiring soon, and what does the uploaded policy recommend for handling them?" | BUSINESS_QUERY (mixed) | `get_inventory_recommendations`, `get_expiring_medicines`, `search_knowledge_documents` | 3 | Used both DB and RAG tools; grounded answer with DB+document sources. |

Observed smoke timings (CPU): general 79s, out-of-scope 34s, business 105s, document 106s, mixed 133s. One transient empty model response was observed on the first "Explain machine learning" attempt; route was correct and a retry returned a normal real Ollama answer.

## Limitations
- Local CPU inference with `qwen3:4b` is slow (30s-2+ min depending on prompt/tools), though routing avoids unnecessary DB/RAG/LLM work.
- Classifier is deterministic/rule-based (fast, predictable) but may need tuning for ambiguous phrasing.
- Small local models can occasionally return empty/low-quality text; grounded business/document paths have deterministic fallbacks for empty summaries, but general chat may return an honest fallback message on transient empty output.
- No new external services, no vector DB, no frontend redesign, no DB reset.

## Security/Integrity Confirmation
- No mock answers/hardcoded generated responses added.
- No secrets/API keys/JWTs/passwords committed.
- Read-only tool boundary preserved; no direct LLM SQL.
- Auth/RBAC/retailer isolation preserved.
- Medical guardrail preserved.
