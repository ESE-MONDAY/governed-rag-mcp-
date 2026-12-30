import os
from typing import List, Dict, Any

import psycopg
from pgvector.psycopg import register_vector

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://rag_admin:local_dev_password@localhost:5432/governed_rag",
)


def governed_search(
    query_text: str,
    query_embedding: List[float],
    actor_id: str,
    actor_role: str,
    actor_dept: str,
    top_k: int = 5,
) -> List[Dict[str, Any]]:
    """
    Execute a vector similarity search under PostgreSQL Row-Level Security (RLS)
    and write an append-only audit log entry.
    """
    with psycopg.connect(DATABASE_URL, autocommit=False) as conn:
        register_vector(conn)
        with conn.cursor() as cur:
            # 1. Drop superuser/owner privileges -> RLS is now enforced
            cur.execute("SET LOCAL ROLE rag_app_user;")

            # 2. Inject caller identity strictly for THIS transaction
            #    (SET LOCAL prevents context bleed across pooled connections)
            cur.execute("SELECT set_config('app.current_dept', %s, true);", (actor_dept,))
            cur.execute("SELECT set_config('app.current_role', %s, true);", (actor_role,))

            # 3. Vector similarity search (cosine distance: <=>)
            #    Notice: NO manual WHERE clause for permissions—Postgres enforces it!
            cur.execute(
                """
                SELECT
                    c.id,
                    d.company_name,
                    c.section_header,
                    c.department,
                    c.classification,
                    c.content,
                    1 - (c.embedding <=> %s::vector) AS similarity
                FROM document_chunks c
                JOIN documents d ON d.id = c.document_id
                ORDER BY c.embedding <=> %s::vector
                LIMIT %s;
                """,
                (query_embedding, query_embedding, top_k),
            )
            rows = cur.fetchall()

            # 4. Append-only audit log (ISO/IEC 42001 evidence / reperformance)
            cur.execute(
                """
                INSERT INTO access_audit_logs
                    (actor_id, actor_role, actor_dept, query_text, returned_chunks)
                VALUES (%s, %s, %s, %s, %s);
                """,
                (actor_id, actor_role, actor_dept, query_text, len(rows)),
            )

            conn.commit()

    return [
        {
            "chunk_id": str(r[0]),
            "company_name": r[1],
            "section_header": r[2],
            "department": r[3],
            "classification": r[4],
            "content": r[5],
            "similarity": round(float(r[6]), 4),
        }
        for r in rows
    ]
