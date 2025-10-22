from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from psycopg import connect
from common.config import db_connect

app = FastAPI(title="Corpus Review API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.get("/pending")
def list_pending(limit: int = 50, agent_id: str | None = Query(default=None)):
    with db_connect() as conn:
        with conn.cursor() as cur:
            if agent_id:
                cur.execute(
                """
                    SELECT i.id, i.url, i.domain, p.year, p.doc_type, p.text_path
                    FROM intake i JOIN pending_doc p ON p.intake_id=i.id
                    WHERE i.status='pending' AND i.agent_id=%s
                    ORDER BY i.fetched_at DESC
                    LIMIT %s
                """, (agent_id, limit))
            else:
                cur.execute(
                """
                    SELECT i.id, i.url, i.domain, p.year, p.doc_type, p.text_path
                    FROM intake i JOIN pending_doc p ON p.intake_id=i.id
                    WHERE i.status='pending'
                    ORDER BY i.fetched_at DESC
                    LIMIT %s
                """, (limit,))
            rows = [dict(id=r[0], url=r[1], domain=r[2], year=r[3], doc_type=r[4], text_path=r[5]) for r in cur.fetchall()]
    return {"items": rows}

@app.post("/approve/{iid}")
def approve(iid: str, title: str | None = None, org: str | None = None, tier: int = 1):
    # move pending -> tier folder, make source_id, queue for indexing
    with db_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT sha256 FROM intake WHERE id=%s AND status='pending'", (iid,))
            row = cur.fetchone()
            if not row:
                raise HTTPException(404, "pending item not found")
            sha = row[0]
            source_id = f"SRC_{sha[:12]}"
            # mark approved; indexer watches intake table for status='approved'
            cur.execute("UPDATE intake SET status='approved', reason=%s WHERE id=%s", (source_id, iid))
            conn.commit()
    return {"ok": True, "source_id": source_id}