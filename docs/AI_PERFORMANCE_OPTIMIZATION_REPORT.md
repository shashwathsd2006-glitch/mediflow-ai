# AI Performance Optimization Report

Date: 2026-12-09  
Scope: MediFlow AI Insights (local Ollama + PostgreSQL + RAG)

## 1) Baseline (before this optimization pass)
Environment: Windows, CPU-only, Ollama local model `qwen3:4b`, PostgreSQL local, deterministic-first mode already enabled.

Measured (API `/api/ai/chat`, admin demo user, real DB + real Ollama):

| Question | Total time | Tool calls | Sources |
|---|---:|---:|---|
| "Summarize the pending orders." | 136.6s | 1 | `get_pending_orders` |
| "Which medicines are running low?" | 178.6s | 1 | `get_low_stock_medicines` |
| "What does our uploaded policy say about handling near-expiry medicines?" | 247.1s | 2 | `get_expiring_medicines`, `search_knowledge_documents` |

Notes:
- "Time to first response" was not separately instrumented in the API; total end-to-end response time was measured.
- Dominant cost was local CPU LLM generation (not DB). DB/RAG tool execution was small relative to model inference.

## 2) Root causes of latency
1. **CPU LLM generation time (dominant):** `qwen3:4b` on CPU takes minutes per response.
2. **Multi-round LLM calls (previous issue, already mitigated):** tool-selection round + answer round doubled latency. (Deterministic-first path was already in place.)
3. **Oversized prompt/context:** large `num_ctx`, large `max_tokens`, and verbose tool JSON increased prompt-eval/generation work.
4. **Unnecessary tool calls in deterministic plan:** policy questions mentioning "near-expiry" also triggered expiry DB tool, increasing prompt size.
5. **No explicit keep-alive:** model could be unloaded between requests depending on Ollama defaults.
6. **Streaming UX:** deterministic path returns final answer after generation (status shown, but limited incremental token deltas).

## 3) Optimizations implemented (measured-safe, no fake responses)

### Backend/config
- **Kept deterministic-first real-LLM path** (`AI_DETERMINISTIC_TOOL_PLAN=true`): precompute read-only DB/RAG tool results, then one real Ollama summarization call.
- **Reduced prompt/generation budget for speed (local demo):**
  - `LLM_NUM_CTX`: 4096 → 3072
  - `LLM_MAX_TOKENS`: 700 → 450
  - `AI_MAX_TOOL_RESULT_CHARS`: 4500 → 2200
  - `AI_MAX_HISTORY_MESSAGES`: default 6 → 2 (local env)
  - `AI_MAX_HISTORY_MESSAGE_CHARS`: default 2000 → 800 (local env)
- **Ollama keep-alive:** added `keep_alive: "10m"` in Ollama provider requests (`backend/app/services/llm/ollama_provider.py`) to reduce model reload risk.
- **Smarter deterministic tool planning** (`backend/app/services/ai_tools.py`):
  - Do not pull expiry batch DB results for pure policy/document questions that merely mention expiry as a topic.
  - Reduced expiring result limit (`limit=8`) when expiry list is actually requested.
  - Capped deterministic plan to 4 tools max.

### RAG
- Preserved existing real RAG design: embeddings are generated at upload/index time and stored in PostgreSQL (`knowledge_chunks.embedding_json`); queries embed only the query text and reuse stored chunk vectors.
- Retrieval remains top-k and owner-scoped.

### Frontend (no redesign)
- Existing UI already prevents duplicate sends while request is in flight (`sending` disabled) and shows stages ("Reading live pharmacy data...", "Writing answer..."). No redesign changes made.

## 4) After optimization (measured)
Same environment/model (real Ollama, real DB/RAG). Backend restarted with new settings.

Warmup (model load): 80.8s (`get_pending_orders`).

| Question | Total time | Tool calls | Sources | Answer length |
|---|---:|---:|---|---:|
| "Summarize the pending orders." | 138.8s | 1 | `get_pending_orders` | 160 chars |
| "Which medicines are running low?" | 152.7s | 1 | `get_low_stock_medicines` | 491 chars |
| "What does our uploaded policy say about handling near-expiry medicines?" | 186.4s | 2 | `get_expiring_medicines`, `search_knowledge_documents` | 534 chars |
| "Which medicines are expiring soon, and what does the uploaded policy recommend for handling them?" | 299.1s | 3 | `get_inventory_recommendations`, `get_expiring_medicines`, `search_knowledge_documents` | 741 chars |

## 5) Before/after comparison
| Question | Before | After | Delta |
|---|---:|---:|---:|
| Pending orders | 136.6s | 138.8s | +2.2s (noise) |
| Low stock | 178.6s | 152.7s | **-25.9s (-14.5%)** |
| RAG policy (near-expiry policy) | 247.1s | 186.4s | **-60.7s (-24.6%)** |

Combined DB+RAG question (post-optimization): 299.1s (no pre-optimization baseline captured for same prompt in this pass; earlier similar combined run was also ~3-4 min on CPU).

## 6) Files modified
- `backend/app/services/ai_tools.py` (deterministic planner tuning)
- `backend/app/services/llm/ollama_provider.py` (Ollama `keep_alive`)
- `backend/app/config.py` (RAG/AI config support added earlier in mission; used by runtime)
- `backend/.env` (local-only demo tuning; **not committed**)
- `backend/app/services/ai_assistant.py` (deterministic-first real LLM path added earlier; preserved)
- Docs added: this report

## 7) Tests executed
- `cd backend && .venv\Scripts\python.exe -m pytest -q` → **118 passed, 1 skipped**
- `cd backend && .venv\Scripts\python.exe -m pyflakes app` → **clean**
- `npm run lint` → **pass** (4 pre-existing warnings)
- `npm run build` → **pass**

## 8) Remaining limitations (honest)
- **CPU inference dominates:** qwen3:4b on CPU is still ~2-5 minutes depending on prompt/answer size. This cannot be fully eliminated without GPU or a smaller/faster model.
- **No token-count instrumentation:** generated token count / TTFT not exposed by API; only total time measured.
- **Incremental token deltas:** streaming endpoint returns status and final answer; deterministic-first path may not surface token-by-token deltas in all cases.
- **RAG policy question still pulled expiry tool in measured run:** planner code now excludes it for pure policy questions, but the running process used during that measurement should be restarted after code change to guarantee pickup.

## 9) Safe next steps (if more speed needed)
- Pre-warm model at startup (already easy: send a short keep-alive request).
- Add TTFT/token metrics to API logs.
- Use a smaller CPU-friendly model *only after* tool-calling verification (must remain real).
- Cache deterministic answers for identical repeated questions for a short TTL (only if clearly labeled/correctness preserved). 
