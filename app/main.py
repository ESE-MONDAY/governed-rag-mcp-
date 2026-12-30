from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from sentence_transformers import SentenceTransformer

from app.db import governed_search

app = FastAPI(
    title="Governed RAG MCP Service",
    description="Permission-aware RAG backed by PostgreSQL pgvector + Row-Level Security (RLS).",
    version="0.1.0",
)

# Load local embedding model once at startup (zero API key cost)
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
encoder = SentenceTransformer(EMBEDDING_MODEL)


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=3, max_length=500)
    top_k: int = Field(default=5, ge=1, le=20)


@app.get("/health")
def health():
    return {"status": "ok", "model": EMBEDDING_MODEL}


@app.post("/search")
def search(
    req: SearchRequest,
    x_actor_id: str = Header(default="anonymous"),
    x_actor_role: str = Header(default=""),
    x_actor_dept: str = Header(default=""),
):
    """
    Demo auth headers:
      X-Actor-Id:   user identifier (logged in access_audit_logs)
      X-Actor-Role: e.g. intern, analyst, exec, compliance_admin
      X-Actor-Dept: e.g. engineering, finance, legal, general
    Notice: If headers are omitted, empty strings fail closed to 'public' only!
    """
    try:
        query_emb = encoder.encode(req.query).tolist()
        results = governed_search(
            query_text=req.query,
            query_embedding=query_emb,
            actor_id=x_actor_id,
            actor_role=x_actor_role.lower().strip(),
            actor_dept=x_actor_dept.lower().strip(),
            top_k=req.top_k,
        )
        return {
            "actor": {
                "id": x_actor_id,
                "role": x_actor_role or "none",
                "dept": x_actor_dept or "none",
            },
            "count": len(results),
            "results": results,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
