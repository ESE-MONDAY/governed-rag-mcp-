-- 1. Enable pgvector for semantic search inside PostgreSQL
CREATE EXTENSION IF NOT EXISTS vector;

-- 2. Parent table: document metadata & governance fields
CREATE TABLE IF NOT EXISTS documents (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    filename        TEXT NOT NULL UNIQUE,
    company_name    TEXT NOT NULL,
    industry        TEXT,
    department      TEXT NOT NULL CHECK (department IN ('general', 'finance', 'legal', 'exec', 'engineering')),
    classification  TEXT NOT NULL CHECK (classification IN ('public', 'internal', 'restricted')),
    owner_email     TEXT NOT NULL,          -- ISO/IEC 42001: named owner per asset
    source_system   TEXT NOT NULL DEFAULT 'kaggle_enterprise_rag_md',
    ingested_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 3. Child table: chunked text + 384-dim embeddings (all-MiniLM-L6-v2)
CREATE TABLE IF NOT EXISTS document_chunks (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id     UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_index     INTEGER NOT NULL,
    section_header  TEXT,                   -- Preserves Markdown heading context
    content         TEXT NOT NULL,
    embedding       vector(384) NOT NULL,
    department      TEXT NOT NULL,          -- Denormalized for fast, zero-join RLS
    classification  TEXT NOT NULL,          -- Denormalized for fast, zero-join RLS
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (document_id, chunk_index)
);

-- 4. Vector index (HNSW) for fast cosine similarity search
CREATE INDEX IF NOT EXISTS idx_chunks_embedding
    ON document_chunks
    USING hnsw (embedding vector_cosine_ops);

-- 5. Audit log table (append-only evidence for compliance/reperformance)
CREATE TABLE IF NOT EXISTS access_audit_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    actor_id        TEXT NOT NULL,
    actor_role      TEXT NOT NULL,
    actor_dept      TEXT NOT NULL,
    query_text      TEXT NOT NULL,
    returned_chunks INTEGER NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 6. Create a restricted application role (so the app NEVER runs as superuser!)
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'rag_app_user') THEN
        CREATE ROLE rag_app_user NOLOGIN;
    END IF;
END $$;

GRANT USAGE ON SCHEMA public TO rag_app_user;
GRANT SELECT ON documents, document_chunks TO rag_app_user;
GRANT INSERT ON access_audit_logs TO rag_app_user;

-- 7. Enable & FORCE Row-Level Security on both tables
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;

ALTER TABLE document_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_chunks FORCE ROW LEVEL SECURITY;

-- 8. RLS Policy on document_chunks (the exact gatekeeper before the LLM sees anything)
CREATE POLICY chunks_access_policy ON document_chunks
    FOR SELECT
    TO rag_app_user
    USING (
        -- Rule A: Everyone can read 'public' chunks
        classification = 'public'

        -- Rule B: 'internal' chunks require matching department
        OR (
            classification = 'internal'
            AND department = current_setting('app.current_dept', true)
        )

        -- Rule C: 'restricted' chunks require privileged role
        OR (
            classification = 'restricted'
            AND current_setting('app.current_role', true) IN ('exec', 'compliance_admin')
        )
    );

-- Mirror the same policy on documents table
CREATE POLICY documents_access_policy ON documents
    FOR SELECT
    TO rag_app_user
    USING (
        classification = 'public'
        OR (
            classification = 'internal'
            AND department = current_setting('app.current_dept', true)
        )
        OR (
            classification = 'restricted'
            AND current_setting('app.current_role', true) IN ('exec', 'compliance_admin')
        )
    );
