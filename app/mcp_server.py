import os
from typing import Any, Dict, List

from mcp.server.fastmcp import FastMCP
from sentence_transformers import SentenceTransformer

from app.db import governed_search

# Initialize the MCP server
mcp = FastMCP("governed-rag-mcp")

# Load the same local embedding model used at ingestion
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
encoder = SentenceTransformer(EMBEDDING_MODEL)

# Trusted runtime identity (NOT controllable by the LLM!)
# In production, this is injected from a verified OAuth/JWT token or mTLS session.
TRUSTED_ACTOR_ID = os.getenv("MCP_ACTOR_ID", "mcp_agent_default")
TRUSTED_ACTOR_ROLE = os.getenv("MCP_ACTOR_ROLE", "").lower().strip()
TRUSTED_ACTOR_DEPT = os.getenv("MCP_ACTOR_DEPT", "").lower().strip()


@mcp.tool()
def search_enterprise_knowledge(query: str, top_k: int = 5) -> List[Dict[str, Any]]:
    """
    Search ingested corporate annual reports under PostgreSQL Row-Level Security (RLS).
    The LLM cannot override the caller's role or department; access is enforced by the database.
    """
    safe_top_k = max(1, min(top_k, 10))
    query_emb = encoder.encode(query).tolist()

    results = governed_search(
        query_text=query,
        query_embedding=query_emb,
        actor_id=TRUSTED_ACTOR_ID,
        actor_role=TRUSTED_ACTOR_ROLE,
        actor_dept=TRUSTED_ACTOR_DEPT,
        top_k=safe_top_k,
    )
    return results


if __name__ == "__main__":
    mcp.run()
