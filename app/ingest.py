import os
import re
from pathlib import Path
from typing import List, Tuple

import psycopg
from pgvector.psycopg import register_vector
from sentence_transformers import SentenceTransformer

# 1. Config
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://rag_admin:local_dev_password@localhost:5432/governed_rag",
)
DATA_DIR = Path("data")
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
CHUNK_SIZE = 900       # characters (~150-200 words)
CHUNK_OVERLAP = 150    # overlap so sentences aren't cut in half


# 2. Automated classification rule (simulates enterprise DLP tagging)
def classify_section(header: str) -> Tuple[str, str]:
    h = header.lower()
    if any(k in h for k in ["remuneration", "compensation", "board", "executive", "director", "acquisition", "restructuring"]):
        return ("exec", "restricted")
    if any(k in h for k in ["legal", "litigation", "regulatory", "compliance", "governance", "risk factor", "audit"]):
        return ("legal", "internal")
    if any(k in h for k in ["financial", "balance sheet", "income statement", "cash flow", "revenue", "debt", "tax", "assets"]):
        return ("finance", "internal")
    return ("general", "public")


# 3. Extract a readable company name from the first heading or folder name
def extract_company_name(text: str, path: Path) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped.lstrip("# ").strip()[:120]
    return path.parent.name[:40]


# 4. Split Markdown into (section_header, chunk_text) pairs
def chunk_markdown(text: str) -> List[Tuple[str, str]]:
    chunks: List[Tuple[str, str]] = []
    current_header = "Overview"
    buffer: List[str] = []

    def flush_buffer():
        full_text = "\n".join(buffer).strip()
        if not full_text:
            return
        start = 0
        while start < len(full_text):
            end = start + CHUNK_SIZE
            piece = full_text[start:end].strip()
            if len(piece) > 80:  # skip tiny noise fragments
                chunks.append((current_header, piece))
            start += CHUNK_SIZE - CHUNK_OVERLAP

    for line in text.splitlines():
        if re.match(r"^#{1,3}\s+", line):
            flush_buffer()
            buffer = []
            current_header = re.sub(r"^#{1,3}\s+", "", line).strip()[:160]
        else:
            buffer.append(line)
    flush_buffer()
    return chunks


# 5. Main ingestion pipeline
def ingest():
    md_files = sorted(DATA_DIR.rglob("*.md"))
    if not md_files:
        print(f"No .md files found inside {DATA_DIR.resolve()}")
        return

    print(f"Found {len(md_files)} Markdown file(s). Loading embedding model '{EMBEDDING_MODEL}'...")
    model = SentenceTransformer(EMBEDDING_MODEL)

    with psycopg.connect(DATABASE_URL, autocommit=False) as conn:
        register_vector(conn)
        with conn.cursor() as cur:
            for file_path in md_files:
                raw_text = file_path.read_text(encoding="utf-8", errors="ignore")
                company_name = extract_company_name(raw_text, file_path)
                rel_name = str(file_path.relative_to(DATA_DIR))

                # Document-level default record (named owner for ISO/IEC 42001)
                cur.execute(
                    """
                    INSERT INTO documents (filename, company_name, department, classification, owner_email)
                    VALUES (%s, %s, 'general', 'public', 'governance-owner@company.local')
                    ON CONFLICT (filename) DO UPDATE SET company_name = EXCLUDED.company_name
                    RETURNING id;
                    """,
                    (rel_name, company_name),
                )
                document_id = cur.fetchone()[0]

                chunks = chunk_markdown(raw_text)
                if not chunks:
                    continue

                print(f"Ingesting '{rel_name}' ({company_name}) -> {len(chunks)} chunks...")
                texts = [c[1] for c in chunks]
                embeddings = model.encode(texts, batch_size=32, show_progress_bar=False)

                for idx, ((header, content), emb) in enumerate(zip(chunks, embeddings)):
                    dept, classification = classify_section(header)
                    cur.execute(
                        """
                        INSERT INTO document_chunks
                            (document_id, chunk_index, section_header, content, embedding, department, classification)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (document_id, chunk_index) DO NOTHING;
                        """,
                        (document_id, idx, header, content, emb.tolist(), dept, classification),
                    )
            conn.commit()

    print("Ingestion complete.")


if __name__ == "__main__":
    ingest()
