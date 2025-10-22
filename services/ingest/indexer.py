from qdrant_client import QdrantClient, models
from sentence_transformers import SentenceTransformer
import re, os, json, uuid
from common.config import S3_BUCKET, db_connect, minio_client, AGENT_ID

QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
ENV_COLLECTION = os.getenv("QDRANT_COLLECTION", "docs")
def _get_collection_for_agent(agent_id: str) -> str:
    with db_connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT collection FROM agents WHERE id=%s", (agent_id,))
        row = cur.fetchone()
        return row[0] if row and row[0] else ENV_COLLECTION
    
VEC = QdrantClient(QDRANT_URL)
EMB = SentenceTransformer(os.getenv("EMBED_MODEL", "all-MiniLM-L6-v2"))

def ensure_collection(collection_name: str):
    try:
        VEC.get_collection(collection_name)
    except Exception:
        VEC.recreate_collection(
            collection_name=collection_name,
            vectors_config=models.VectorParams(size=384, distance=models.Distance.COSINE),)

def extract_source_id(reason, sha):
    try:
        meta = json.loads(reason) if isinstance(reason, str) else (reason or {})
        sid = meta.get("source_id")
        if sid:
            return sid
    except Exception:
        pass
    return f"SRC_{sha[:12]}"

def chunk(text: str, nwords: int = 300):
    ws = re.split(r"\s+", text)
    for i in range(0, len(ws), nwords):
        yield " ".join(ws[i : i + nwords])

def run_once(batch: int = 20, agent_id: str | None = None):
    m = minio_client()

    # pull approved rows + agent_id + year + text_path from pending_doc
    with db_connect() as conn, conn.cursor() as cur:
        if agent_id:
            cur.execute(
                """
                SELECT i.id, i.sha256, i.reason, i.agent_id, p.year, p.text_path
                FROM intake i
                JOIN pending_doc p ON p.intake_id = i.id
                WHERE i.status = 'approved' AND i.agent_id = %s
                LIMIT %s
                """,
                (agent_id, batch),
            )
        else:
            cur.execute(
                """
                SELECT i.id, i.sha256, i.reason, i.agent_id, p.year, p.text_path
                FROM intake i
                JOIN pending_doc p ON p.intake_id = i.id
                WHERE i.status = 'approved'
                LIMIT %s
                """,
                (batch,),
            )
        rows = cur.fetchall()

    print(f"[indexer] rows fetched: {len(rows)}")

    for iid, sha, reason, row_agent_id, year, text_path in rows:
        # load normalized text from MinIO using the stored path
        obj = m.get_object(S3_BUCKET, text_path)
        text = obj.read().decode("utf-8", "ignore")
        y = int(year) if year is not None else None
        src_id = extract_source_id(reason, sha)

        points = []
        for j, c in enumerate(chunk(text)):
            # encode with normalization to match the embedding used in the ask handler
            try:
                vec = EMB.encode([c], normalize_embeddings=True)[0].tolist()
            except TypeError:
                # fallback for older sentence-transformers versions that don't accept normalize_embeddings
                vec = EMB.encode([c])[0].tolist()
            point_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{sha}:{j}"))  # valid UUID
            points.append(
                models.PointStruct(
                    id=point_id,
                    vector=vec,
                    payload={
                        # use the intake row's agent id so retrieval filters work correctly
                        "agent_id": str(row_agent_id or AGENT_ID),
                        "source_id": src_id,
                        "tier": 1,
                        "year": y,
                        "text": c,
                    },
                )
            )

        if not points:
            # nothing to index; mark as indexed to avoid infinite loops
            with db_connect() as conn2, conn2.cursor() as cur2:
                cur2.execute("UPDATE intake SET status='indexed' WHERE id=%s", (iid,))
                conn2.commit()
            print(f"[indexer] no chunks: {iid} sha={sha[:8]} (marked indexed)")
            continue

        # ensure collection for agent and upsert in smaller batches to avoid very large HTTP payloads
        # choose collection for the intake's agent
        coll = _get_collection_for_agent(row_agent_id or AGENT_ID)
        ensure_collection(coll)
        upsert_batch = int(os.getenv("INDEXER_UPSERT_BATCH", "64"))

        # record progress counters in pending_doc.meta (preserve existing meta)
        try:
            with db_connect() as conn2, conn2.cursor() as cur2:
                cur2.execute("SELECT meta FROM pending_doc WHERE intake_id = %s", (iid,))
                prow = cur2.fetchone()
                existing_meta = prow[0] if prow and prow[0] else {}
                try:
                    if isinstance(existing_meta, str):
                        existing_meta = json.loads(existing_meta)
                except Exception:
                    existing_meta = {}
                existing_meta = existing_meta or {}
                existing_meta['total_chunks'] = len(points)
                existing_meta['indexed_chunks'] = 0
                cur2.execute("UPDATE pending_doc SET meta=%s WHERE intake_id=%s", (json.dumps(existing_meta), iid))
                conn2.commit()
        except Exception as e:
            print(f"[indexer] warning: could not initialize progress meta for {src_id}: {e}")

        success = 0
        for i in range(0, len(points), upsert_batch):
            batch_pts = points[i : i + upsert_batch]
            try:
                VEC.upsert(collection_name=coll, points=batch_pts)
                success += len(batch_pts)
                # update indexed_chunks in DB after successful batch upsert
                try:
                    with db_connect() as conn2, conn2.cursor() as cur2:
                        cur2.execute("SELECT meta FROM pending_doc WHERE intake_id = %s", (iid,))
                        prow = cur2.fetchone()
                        em = prow[0] if prow and prow[0] else {}
                        try:
                            if isinstance(em, str):
                                em = json.loads(em)
                        except Exception:
                            em = {}
                        em = em or {}
                        em['indexed_chunks'] = success
                        cur2.execute("UPDATE pending_doc SET meta=%s WHERE intake_id=%s", (json.dumps(em), iid))
                        conn2.commit()
                except Exception as e:
                    print(f"[indexer] warning: could not update progress meta for {src_id}: {e}")
            except Exception as e:
                # fallback: try per-point upsert to isolate failures (best-effort)
                print(f"[indexer] upsert batch failed for {src_id} ({i}-{i+len(batch_pts)}): {e}; retrying per-point")
                for p in batch_pts:
                    try:
                        VEC.upsert(collection_name=coll, points=[p])
                        success += 1
                        try:
                            with db_connect() as conn2, conn2.cursor() as cur2:
                                cur2.execute("SELECT meta FROM pending_doc WHERE intake_id = %s", (iid,))
                                prow = cur2.fetchone()
                                em = prow[0] if prow and prow[0] else {}
                                try:
                                    if isinstance(em, str):
                                        em = json.loads(em)
                                except Exception:
                                    em = {}
                                em = em or {}
                                em['indexed_chunks'] = success
                                cur2.execute("UPDATE pending_doc SET meta=%s WHERE intake_id=%s", (json.dumps(em), iid))
                                conn2.commit()
                        except Exception as e2:
                            print(f"[indexer] warning: could not update progress meta for point {getattr(p,'id', '<no-id>')} in {src_id}: {e2}")
                    except Exception as e2:
                        print(f"[indexer] upsert failed for point {getattr(p,'id', '<no-id>')} in {src_id}: {e2}")
        print(f"[indexer] upserted {success} chunks for {src_id}")

        # mark done
        with db_connect() as conn2, conn2.cursor() as cur2:
            cur2.execute("UPDATE intake SET status='indexed' WHERE id=%s", (iid,))
            conn2.commit()
            # ensure progress meta marks completion
            try:
                with db_connect() as conn2, conn2.cursor() as cur2:
                    cur2.execute("SELECT meta FROM pending_doc WHERE intake_id = %s", (iid,))
                    prow = cur2.fetchone()
                    em = prow[0] if prow and prow[0] else {}
                    try:
                        if isinstance(em, str):
                            em = json.loads(em)
                    except Exception:
                        em = {}
                    em = em or {}
                    em['indexed_chunks'] = em.get('total_chunks', success)
                    cur2.execute("UPDATE pending_doc SET meta=%s WHERE intake_id=%s", (json.dumps(em), iid))
                    conn2.commit()
            except Exception:
                pass

if __name__ == "__main__":
    run_once(batch=50)
