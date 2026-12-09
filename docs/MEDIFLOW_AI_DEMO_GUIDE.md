# MediFlow AI Demo Guide

## 1. Preconditions
- PostgreSQL available (project local bundled PostgreSQL or configured `DATABASE_URL`).
- Ollama running with models: `qwen3:4b` (chat) and `nomic-embed-text` (embeddings).
- Backend `.env` configured for local Ollama + PostgreSQL (do not commit secrets).

## 2. Start services (local)

### PostgreSQL (bundled local instance)
```powershell
cd C:\Users\admin\Pharma_Order_Management_App
backend/.venv/Lib/site-packages/pgserver/pginstall/bin/pg_ctl.exe -D backend/.pgdata -o "-h 127.0.0.1 -p 60448" -l backend/.pgdata/log -w start
```

### Backend (Flask)
```powershell
cd C:\Users\admin\Pharma_Order_Management_App\backend
..\.venv\Scripts\python.exe run.py
```

### Frontend (Vite)
```powershell
cd C:\Users\admin\Pharma_Order_Management_App
npm run dev -- --host 0.0.0.0
```

### Ollama check
```powershell
curl http://127.0.0.1:11434/api/tags
```

## 3. URLs
- Frontend: http://localhost:5173
- Backend API: http://127.0.0.1:5000/api
- Health: http://127.0.0.1:5000/api/health/ready
- Ollama: http://127.0.0.1:11434

## 4. Demo accounts
- Admin: `admin@mediflow.demo` / `admin123`
- Distributor: `distributor@mediflow.demo` / `distributor123`
- Retailer: `retailer@mediflow.demo` / `retailer123`

## 5. Recommended live demo sequence
1. **Login** as admin. Show dashboard KPIs/charts.
2. **Inventory**: show batches, stock, expiry dates, low-stock/FEFO context.
3. **Orders**: show order lifecycle (confirm/process/ship/deliver) and FEFO behavior.
4. **AI Insights** (real Ollama):
   - "Give me an overview of our current inventory."
   - "Which medicines are running low?"
   - "Which batches are expiring soon?"
   - "Summarize our pending orders."
5. **RAG document demo**:
   - Upload `docs/demo/pharmacy_inventory_policy.txt` (or a PDF with same content) in Document Knowledge panel.
   - Ask: "What does our policy say about handling near-expiry medicines?"
   - Show citations (document title/page) and retrieved passage.
6. **Combined DB + RAG**:
   - Ask: "Which medicines are expiring soon, and what does the uploaded policy recommend for handling them?"
   - Point out: business facts come from DB tools; policy comes from document citation.
7. **Security**: login as retailer and show only own orders/sales; retailer cannot see other users' docs/conversations.

## 6. Demo tips (CPU)
- Expect ~2-3 minutes per AI response on CPU-only machine.
- Ask one question at a time; wait for completion.
- Keep Ollama running and model warm before presentation.
- If a response is slow, show the loading/status state and explain local CPU inference.

## 7. Quick troubleshooting
- If AI says unavailable: check `GET /api/ai/status`, Ollama running, and `LLM_MODEL` in backend `.env`.
- If RAG upload fails: confirm `nomic-embed-text` is pulled (`ollama list`) and backend can reach Ollama.
- If DB errors: confirm PostgreSQL is started and `DATABASE_URL` is correct.
