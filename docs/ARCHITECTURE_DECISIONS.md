# Architecture Decision Records (ADRs) & Governance Mapping

## System Overview
`governed-rag-mcp` is a permission-aware Retrieval-Augmented Generation (RAG) service that enforces fine-grained access control inside PostgreSQL (`pgvector` + Row-Level Security) before any retrieved context reaches an LLM or MCP client.

---

## Key Architecture Decisions

### ADR-001: Database-Layer Enforcement via PostgreSQL RLS
* **Decision:** Enforce authorization inside PostgreSQL using `ENABLE` and `FORCE ROW LEVEL SECURITY` on `documents` and `document_chunks`, executed under a restricted `rag_app_user` role.
* **Why:** Application-layer `WHERE` clauses are vulnerable to developer omission and prompt injection. Enforcing policy at the database layer ensures unauthorized chunks never enter the LLM context window.
* **Optimization:** `department` and `classification` are denormalized onto `document_chunks` to keep HNSW cosine similarity scans zero-join and atomic.

### ADR-002: Fail-Closed Transaction Scoping (`set_config`)
* **Decision:** Inject caller identity using parameterized `set_config('app.current_dept', %s, true)` and `set_config('app.current_role', %s, true)` inside every transaction.
* **Why:**
  1. Prevents SQL injection and reserved-keyword collisions (e.g., `current_role`).
  2. `is_local = true` guarantees context evaporates on `COMMIT`, eliminating cross-user leakage across pooled connections.
  3. Combined with `current_setting(..., true)`, missing context resolves to `NULL` and returns **0 internal/restricted rows** (fail-closed).

### ADR-003: Decoupled Identity in MCP Tool Wrapper
* **Decision:** Expose `search_enterprise_knowledge(query, top_k)` via FastMCP without any `role` or `department` parameters in the tool schema.
* **Why:** Prevents prompt-injected agents from spoofing privileged roles. Identity is injected strictly from the trusted runtime environment (environment variables locally; verified JWT/OAuth/mTLS claims in production).

### ADR-004: Append-Only Audit Logging
* **Decision:** Grant `rag_app_user` `INSERT`-only privileges on `access_audit_logs` (no `UPDATE` or `DELETE`).
* **Why:** Provides tamper-resistant evidence of who queried what, under which role/department, and how many chunks were returned—enabling independent audit reperformance.

---

## Governance & Compliance Mapping

| Framework / Standard | Control / Requirement | Implementation in `governed-rag-mcp` |
| :--- | :--- | :--- |
| **ISO/IEC 42001** | Data Asset Ownership & Inventory | `documents.owner_email`, `source_system`, and `ingested_at` track accountable owners and lineage per document. |
| **ISO/IEC 42001** | Evidence & Auditability | `access_audit_logs` records every retrieval event with actor, role, department, query, and chunk count. |
| **NIST AI RMF** | *Govern / Map / Manage* — Access & Risk Mitigation | Automated DLP-style section classification at ingestion (`app/ingest.py`) + database-enforced RLS prevents cross-tenant data leaks. |
| **NIST AI RMF** | *Measure* — Continuous Testing | `evals/test_security.py` runs repeatable `pytest` checks validating fail-closed behavior and prompt-injection resistance. |
| **UK GDPR / Data (Use and Access) Act 2025** | Data Minimization & Erasure | `ON DELETE CASCADE` on `document_chunks.document_id` guarantees retired/deleted source documents leave zero orphaned embeddings. |
| **Least Privilege** | Database Access Control | Application executes queries via `SET LOCAL ROLE rag_app_user` (`SELECT` on knowledge, `INSERT`-only on audit logs). |
