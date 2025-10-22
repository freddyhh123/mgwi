# apps/api/agents.py
import os, uuid, time, json, io, hashlib, logging
from datetime import timedelta
from typing import Optional
from fastapi import APIRouter, UploadFile, File, HTTPException, BackgroundTasks
from pydantic import BaseModel
from psycopg.rows import dict_row
from qdrant_client import QdrantClient, models as qm
from sentence_transformers import SentenceTransformer
from common import db_connect, minio_client, ensure_bucket, S3_BUCKET, QDRANT_URL, QDRANT_COLLECTION

# module logger
logger = logging.getLogger(__name__)

# --- Lazy singletons ---
_mio = minio_client()
_qdr = QdrantClient(url=QDRANT_URL)
_embed_model = os.getenv("EMBED_MODEL", "all-MiniLM-L6-v2")
_embedder: Optional[SentenceTransformer] = None
def _embed(text: str):
    global _embedder
    if _embedder is None:
        _embedder = SentenceTransformer(_embed_model)
    v = _embedder.encode([text], normalize_embeddings=True)[0]
    return v.tolist()

router = APIRouter(prefix="/agents", tags=["agents"])

# ---- Schemas ----
class AgentIn(BaseModel):
    model_config = {"protected_namespaces": ()}
    name: str
    owner: str | None = None
    model_backend: str = "ollama"
    model_name: str = "mistral:7b-instruct"
    collection: str | None = None
    strictness: str = "strict"      # strict | balanced | exploratory
    min_score: float = 0.25
    top_k: int = 6
    min_sources: int = 1
    require_citations: bool = True
    tone: str = "neutral"
    max_ctx_chars: int = 16000

class AskIn(BaseModel):
    question: str
    top_k: int | None = None
    min_score: float | None = None
    max_ctx_chars: int | None = None
    model_options: dict | None = None
    chat_id: str | None = None

@router.post("/", status_code=201)
def create_agent(a: AgentIn):
    import uuid
    aid = str(uuid.uuid4())
    with db_connect() as con, con.cursor() as cur:
        cur.execute("""
          INSERT INTO agents(
            id,name,owner,model_backend,model_name,collection,strictness,
            min_score,top_k,min_sources,require_citations,tone,max_ctx_chars
          ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (
            aid, a.name, a.owner, a.model_backend, a.model_name,
            a.collection or QDRANT_COLLECTION, a.strictness,
            a.min_score, a.top_k, a.min_sources, a.require_citations, a.tone, a.max_ctx_chars
        ))
        con.commit()
    return {"id": aid}


@router.get("/")
def list_agents():
    with db_connect() as con, con.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT id, name, owner, model_backend, model_name, collection, min_score, top_k FROM agents ORDER BY name ASC")
        rows = cur.fetchall()
    return rows


@router.get("/{agent_id}")
def get_agent(agent_id: str):
    with db_connect() as con, con.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM agents WHERE id=%s", (agent_id,))
        row = cur.fetchone()
    if not row: raise HTTPException(404, "Agent not found")
    return row

@router.put("/{agent_id}")
def update_agent(agent_id: str, a: AgentIn):
    with db_connect() as con, con.cursor() as cur:
        cur.execute("""
          UPDATE agents SET
            name=%s, owner=%s, model_backend=%s, model_name=%s, collection=%s,
            strictness=%s, min_score=%s, top_k=%s, min_sources=%s,
            require_citations=%s, tone=%s, max_ctx_chars=%s
          WHERE id=%s
        """, (
            a.name, a.owner, a.model_backend, a.model_name,
            a.collection or QDRANT_COLLECTION, a.strictness,
            a.min_score, a.top_k, a.min_sources, a.require_citations, a.tone, a.max_ctx_chars,
            agent_id
        ))
        con.commit()
    return {"id": agent_id}

@router.post("/{agent_id}/upload")
async def upload_pdf(agent_id: str, file: UploadFile = File(...), background: BackgroundTasks = None):
    if not file.filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Only PDF allowed")
    content = await file.read()
    sha = hashlib.sha256(content).hexdigest()
    key = f"agents/{agent_id}/raw/{sha}"
    # If this sha already exists for this agent, treat the upload as idempotent and return existing info.
    with db_connect() as con, con.cursor() as cur:
        cur.execute("SELECT id, status FROM intake WHERE agent_id=%s AND sha256=%s", (agent_id, sha))
        try:
            existing = cur.fetchone()
        except Exception:
            # psycopg can raise InterfaceError in some cursor states; treat as no existing row
            logger.exception("cursor fetch failed while checking existing intake row")
            existing = None
    if existing:
        # Don't re-upload or schedule normalization; return existing intake info
        return {"ok": True, "key": key, "sha": sha, "existing": True, "intake_id": existing[0], "status": existing[1]}

    try:
        _mio.put_object(S3_BUCKET, key, io.BytesIO(content), length=len(content), content_type="application/pdf")
    except Exception as e:
        raise HTTPException(500, f"MinIO upload failed: {e}")

    # create intake row with status 'raw' so the normalizer will pick it up
    try:
        with db_connect() as con, con.cursor() as cur:
            iid = str(uuid.uuid4())
            cur.execute("""
              INSERT INTO intake(id, agent_id, url, path, sha256, size_bytes, content_type, status, reason)
              VALUES (%s,%s,%s,%s,%s,%s,%s,'raw',%s)
            """, (iid, agent_id, None, key, sha, len(content), "application/pdf", json.dumps({"filename": file.filename})))
            con.commit()
    except Exception as e:
        # On race condition a duplicate may occur; return existing intake row instead of 409
        try:
            import psycopg
            is_unique = (hasattr(e, 'pgcode') and getattr(psycopg.errors, 'UniqueViolation', None) and isinstance(e, psycopg.errors.UniqueViolation)) or ('duplicate key value violates unique constraint' in str(e))
        except Exception:
            is_unique = 'duplicate key value violates unique constraint' in str(e)
        if is_unique:
            with db_connect() as con, con.cursor() as cur:
                cur.execute("SELECT id, status FROM intake WHERE agent_id=%s AND sha256=%s", (agent_id, sha))
                ex = cur.fetchone()
            if ex:
                return {"ok": True, "key": key, "sha": sha, "existing": True, "intake_id": ex[0], "status": ex[1]}
        raise

    # schedule normalization for this agent (non-blocking)
    def _run_norm():
        try:
            from services.ingest import normalize as _normalize
            m = minio_client()
            _normalize.normalize_batch(minio_con=m, limit=100, agent_id=agent_id)
        except Exception:
            logger.exception("normalization thread failed")

    if background is not None:
        logger.info("scheduling normalization for agent=%s sha=%s", agent_id, sha)
        background.add_task(_run_norm)
    else:
        # fall back to a daemon thread so the upload call returns quickly
        import threading
        threading.Thread(target=_run_norm, daemon=True).start()

    return {"ok": True, "key": key, "sha": sha}


@router.post("/{agent_id}/process")
def process_agent(agent_id: str, background: BackgroundTasks = None):
    """Trigger normalize and indexer for the given agent.
    This runs the processing synchronously; for background processing pass a BackgroundTasks
    instance and it will be scheduled.
    """
    from services.ingest import normalize as _normalize
    from services.ingest import indexer as _indexer

    def _run():
        m = minio_client()
        # normalize raw -> pending
        _normalize.normalize_batch(minio_con=m, limit=100, agent_id=agent_id)
        # index approved -> indexed (this expects admin to approve entries via /approve_all)
        _indexer.run_once(batch=100, agent_id=agent_id)

    if background:
        background.add_task(_run)
        return {"ok": True, "queued": True}
    else:
        _run()
        return {"ok": True, "queued": False}

@router.get("/{agent_id}/status")
def status(agent_id: str):
    with db_connect() as con, con.cursor() as cur:
        cur.execute("SELECT count(*) FROM intake WHERE agent_id=%s AND status='pending'", (agent_id,)); pending = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM intake WHERE agent_id=%s AND status='indexed'", (agent_id,)); indexed = cur.fetchone()[0]
    return {"pending": pending, "indexed": indexed}


@router.get("/{agent_id}/pending")
def list_pending(agent_id: str):
    """List pending intake rows for the agent with lightweight metadata."""
    with db_connect() as con, con.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT i.id, i.sha256, i.path, i.reason, p.detected_title, p.doc_type FROM intake i LEFT JOIN pending_doc p ON p.intake_id=i.id WHERE i.agent_id=%s AND i.status IN ('raw','pending') ORDER BY i.fetched_at DESC", (agent_id,))
        rows = cur.fetchall()
    out = []
    for r in rows:
        reason = r.get('reason') or {}
        if isinstance(reason, str):
            try:
                reason = json.loads(reason)
            except Exception:
                reason = {}
        out.append({
            'id': r['id'],
            'sha': r['sha256'],
            'path': r['path'],
            'title': r.get('detected_title') or reason.get('filename') or None,
            'doc_type': r.get('doc_type'),
            'status': 'pending' if r['path'] and r['path'].startswith(f"agents/{agent_id}/pending/") else 'raw'
        })
    return out


@router.get("/{agent_id}/documents")
def list_documents(agent_id: str):
    """List all documents for the agent (raw, pending, approved, indexed) with metadata."""
    with db_connect() as con, con.cursor(row_factory=dict_row) as cur:
        cur.execute("""
          SELECT i.id, i.sha256, i.path, i.size_bytes, i.content_type, i.status, i.reason,
                 p.detected_title, p.doc_type, p.meta, p.text_path
          FROM intake i
          LEFT JOIN pending_doc p ON p.intake_id=i.id
          WHERE i.agent_id=%s AND i.status IN ('raw','pending','approved','indexed')
          ORDER BY i.fetched_at DESC
        """, (agent_id,))
        rows = cur.fetchall()

    out = []
    for r in rows:
        reason = r.get('reason') or {}
        if isinstance(reason, str):
            try:
                reason = json.loads(reason)
            except Exception:
                reason = {}

        meta = r.get('meta') or {}
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except Exception:
                meta = {}

        metadata = {}
        if isinstance(meta, dict):
            # common keys inserted by normalizer
            metadata['pages'] = meta.get('pages')
            metadata['word_count'] = meta.get('word_count') or meta.get('words')
            metadata['chars'] = meta.get('chars') or meta.get('length')

        path = r.get('path')
        status = r.get('status')
        # If the DB already marked this intake as 'indexed', keep that — it's authoritative for counts.
        p_text_path = r.get('text_path')
        if status == 'indexed':
            pass
        elif isinstance(p_text_path, str) and p_text_path.startswith(f"agents/{agent_id}/pending/"):
            # normalizer created pending text, but not yet indexed
            status = 'pending'
        else:
            # fallback: if intake.path clearly points at raw and DB status is not already processed, mark raw
            if path and isinstance(path, str) and path.startswith(f"agents/{agent_id}/raw/") and status not in ('indexed','approved','pending'):
                status = 'raw'

        out.append({
            'id': r['id'],
            'sha': r['sha256'],
            'path': path,
            'title': r.get('detected_title') or reason.get('filename') or None,
            'doc_type': r.get('doc_type'),
            'status': status,
            'metadata': metadata,
        })

    return out


@router.get("/{agent_id}/documents/{sha}/progress")
def document_progress(agent_id: str, sha: str):
    """Return indexing progress for a specific document SHA for this agent.
    Looks up pending_doc.meta.total_chunks and indexed_chunks and returns percent.
    If intake.status is 'indexed' returns 100%.
    """
    with db_connect() as con, con.cursor(row_factory=dict_row) as cur:
        # find intake id for agent+sha
        cur.execute("SELECT id, status FROM intake WHERE agent_id=%s AND sha256=%s", (agent_id, sha))
        ir = cur.fetchone()
        if not ir:
            raise HTTPException(404, "Document not found")
        iid = ir['id']
        status = ir['status']

        # default response
        resp = {"sha": sha, "status": status, "total_chunks": None, "indexed_chunks": None, "percent": 0}

        # if indexed, short-circuit to 100%
        if status == 'indexed':
            resp.update({"percent": 100, "indexed_chunks": None, "total_chunks": None})
            return resp

        cur.execute("SELECT meta FROM pending_doc WHERE intake_id=%s", (iid,))
        prow = cur.fetchone()
        meta = prow['meta'] if prow and prow.get('meta') else None
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except Exception:
                meta = None

        if isinstance(meta, dict):
            total = meta.get('total_chunks')
            indexed = meta.get('indexed_chunks')
            resp['total_chunks'] = total
            resp['indexed_chunks'] = indexed
            try:
                if total and indexed is not None:
                    resp['percent'] = int((indexed / total) * 100)
            except Exception:
                resp['percent'] = 0

        return resp


@router.post("/{agent_id}/reapprove_pending")
def reapprove_pending(agent_id: str, background: BackgroundTasks = None):
    """Admin helper: approve intake rows that are 'pending' AND have an associated pending_doc row.
    This lets you re-approve files that were normalized after an earlier approve_all run.
    """
    with db_connect() as con, con.cursor() as cur:
        cur.execute("""
            UPDATE intake i
            SET status='approved'
            FROM pending_doc p
            WHERE p.intake_id = i.id
              AND i.status = 'pending'
              AND i.agent_id = %s
        """, (agent_id,))
        n = cur.rowcount
        con.commit()

    # schedule processing if requested
    def _run():
        try:
            from services.ingest import normalize as _normalize
            from services.ingest import indexer as _indexer
            m = minio_client()
            # normalize will skip already-normalized rows; indexer will pick up approved rows
            _normalize.normalize_batch(minio_con=m, limit=100, agent_id=agent_id)
            _indexer.run_once(batch=100, agent_id=agent_id)
        except Exception:
            logger.exception("reapprove_pending background run failed")

    if background:
        background.add_task(_run)
    else:
        # run synchronously to give immediate feedback
        _run()

    return {"reapproved": n}


@router.post("/{agent_id}/chats")
def create_chat(agent_id: str, payload: dict):
    """Create a new chat for an agent: { name: 'Chat name', meta: {...} }"""
    name = payload.get('name') if payload is not None else None
    meta = payload.get('meta') if payload is not None else None
    cid = str(uuid.uuid4())
    with db_connect() as con, con.cursor() as cur:
        # allow name to be NULL so frontend may create unnamed chats that the async title generator
        # can fill in later
        cur.execute("INSERT INTO chats (id, agent_id, name, meta) VALUES (%s,%s,%s,%s)", (cid, agent_id, name, json.dumps(meta) if meta else None))
        con.commit()
    return {"id": cid, "name": name}


@router.patch("/{agent_id}/chats/{chat_id}")
def update_chat(agent_id: str, chat_id: str, payload: dict):
    """Update chat metadata (e.g., rename). Accepts { name: 'New name' }"""
    name = payload.get('name') if payload else None
    meta = payload.get('meta') if payload else None
    if name is None and meta is None:
        raise HTTPException(400, "provide 'name' or 'meta'")
    with db_connect() as con, con.cursor() as cur:
        # ensure chat belongs to agent
        cur.execute("SELECT id FROM chats WHERE id=%s AND agent_id=%s", (chat_id, agent_id))
        if not cur.fetchone():
            raise HTTPException(404, "chat not found")
        if name is not None:
            # Enforce a short 4-word limit on chat names
            try:
                import re
                words = re.findall(r"\S+", name or "")
                short_name = " ".join(words[:4])
            except Exception:
                short_name = (name or "")[:120]
            cur.execute("UPDATE chats SET name=%s, updated_at=now() WHERE id=%s", (short_name, chat_id))
        if meta is not None:
            cur.execute("UPDATE chats SET meta=%s, updated_at=now() WHERE id=%s", (json.dumps(meta), chat_id))
        con.commit()
    return {"id": chat_id, "name": name}


@router.get("/{agent_id}/chats")
def list_chats(agent_id: str, limit: int = 100, offset: int = 0):
    with db_connect() as con, con.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT id, name, meta, created_at, last_message_at FROM chats WHERE agent_id=%s ORDER BY last_message_at DESC NULLS LAST, created_at DESC LIMIT %s OFFSET %s", (agent_id, limit, offset))
        rows = cur.fetchall()
    return rows


@router.post("/{agent_id}/chats/{chat_id}/messages")
def append_message(agent_id: str, chat_id: str, payload: dict):
    """Append a message to a chat: { sender: 'user'|'assistant', content: '...' , meta: {...} }"""
    sender = payload.get('sender')
    content = payload.get('content')
    meta = payload.get('meta')
    if not sender or not content:
        raise HTTPException(400, "provide 'sender' and 'content'")
    mid = str(uuid.uuid4())
    with db_connect() as con, con.cursor() as cur:
        # ensure chat belongs to agent
        cur.execute("SELECT id FROM chats WHERE id=%s AND agent_id=%s", (chat_id, agent_id))
        if not cur.fetchone():
            raise HTTPException(404, "chat not found")
        cur.execute("INSERT INTO messages (id, chat_id, sender, content, meta) VALUES (%s,%s,%s,%s,%s)", (mid, chat_id, sender, content, json.dumps(meta) if meta else None))
        cur.execute("UPDATE chats SET last_message_at = now(), updated_at = now() WHERE id=%s", (chat_id,))
        con.commit()
    return {"id": mid, "chat_id": chat_id}


@router.get("/{agent_id}/chats/{chat_id}/messages")
def get_messages(agent_id: str, chat_id: str, limit: int = 100, offset: int = 0):
    """Fetch messages for a chat, ordered by creation time ascending."""
    with db_connect() as con, con.cursor(row_factory=dict_row) as cur:
        # ensure chat belongs to agent
        cur.execute("SELECT id FROM chats WHERE id=%s AND agent_id=%s", (chat_id, agent_id))
        if not cur.fetchone():
            raise HTTPException(404, "chat not found")
        cur.execute(
            "SELECT id, chat_id, sender, content, meta, created_at FROM messages WHERE chat_id=%s ORDER BY created_at ASC LIMIT %s OFFSET %s",
            (chat_id, limit, offset),
        )
        rows = cur.fetchall()
    return rows


@router.delete("/{agent_id}/documents/{sha}")
def delete_document(agent_id: str, sha: str, background: BackgroundTasks = None):
    """Delete a single document intake row (and schedule MinIO object removal).
    This removes the intake row(s) matching the agent and sha. It does not attempt
    to remove indexed vectors (those are separate) but will remove raw/pending objects
    from object storage when possible.
    """
    with db_connect() as con, con.cursor() as cur:
        cur.execute("DELETE FROM intake WHERE agent_id=%s AND sha256=%s", (agent_id, sha))
        n = cur.rowcount
        con.commit()

    if n <= 0:
        raise HTTPException(404, "Document not found")

    def _remove_objects():
        try:
            m = minio_client()
            keys = [f"agents/{agent_id}/raw/{sha}", f"agents/{agent_id}/pending/{sha}.txt", f"agents/{agent_id}/pending/{sha}"]
            for k in keys:
                try:
                    m.remove_object(S3_BUCKET, k)
                except Exception:
                    # ignore removal errors
                    pass
        except Exception:
            pass

    if background is not None:
        background.add_task(_remove_objects)
    else:
        # best-effort remove synchronously
        try:
            _remove_objects()
        except Exception:
            pass

    return {"deleted": n}


@router.post("/{agent_id}/remove")
def remove_documents(agent_id: str, payload: dict, background: BackgroundTasks = None):
    """Remove multiple documents by sha list: { shas: [...] }
    Schedules MinIO removals in background when provided.
    """
    shas = payload.get('shas')
    if not shas or not isinstance(shas, (list, tuple)):
        raise HTTPException(400, "provide 'shas': [...]")

    with db_connect() as con, con.cursor() as cur:
        cur.execute("DELETE FROM intake WHERE agent_id=%s AND sha256 = ANY(%s)", (agent_id, shas))
        n = cur.rowcount
        con.commit()

    if n <= 0:
        return {"deleted": 0}

    def _remove_many():
        try:
            m = minio_client()
            for sha in shas:
                for k in [f"agents/{agent_id}/raw/{sha}", f"agents/{agent_id}/pending/{sha}.txt", f"agents/{agent_id}/pending/{sha}"]:
                    try:
                        m.remove_object(S3_BUCKET, k)
                    except Exception:
                        pass
        except Exception:
            pass

    if background is not None:
        background.add_task(_remove_many)
    else:
        try:
            _remove_many()
        except Exception:
            pass

    return {"deleted": n}


@router.get("/{agent_id}/download/{sha}")
def download_agent_file(agent_id: str, sha: str, pending: bool = False):
    """Return a presigned URL for the file (raw or pending)."""
    m = minio_client()
    key = f"agents/{agent_id}/pending/{sha}.txt" if pending else f"agents/{agent_id}/raw/{sha}"
    try:
        # MinIO client expects a timedelta for the expires parameter in recent versions
        url = m.presigned_get_object(S3_BUCKET, key, expires=timedelta(seconds=3600))
        return {"url": url, "key": key}
    except Exception as e:
        raise HTTPException(404, f"object not found: {e}")


@router.post("/{agent_id}/approve")
def approve_docs(agent_id: str, payload: dict, background: BackgroundTasks = None):
    """Approve selected shas or approve all when payload={'all': True} or payload={'shas': [...]}
    This wraps the existing approve_all route behavior for convenience.
    """
    shas = payload.get('shas')
    if payload.get('all'):
        # call existing approve_all endpoint (which expects agent_id in body)
        from fastapi import Body
        from apps.api.main import approve_all as approve_all_fn
        # approve_all expects application/json with agent_id
        with db_connect() as con, con.cursor() as cur:
            cur.execute("UPDATE intake SET status='approved' WHERE agent_id=%s AND status IN ('pending','raw')", (agent_id,))
            n = cur.rowcount
            con.commit()

        # schedule processing (normalize + indexer) after approval
        def _run():
            try:
                from services.ingest import normalize as _normalize
                from services.ingest import indexer as _indexer
                m = minio_client()
                _normalize.normalize_batch(minio_con=m, limit=100, agent_id=agent_id)
                _indexer.run_once(batch=100, agent_id=agent_id)
            except Exception:
                logger.exception("approve_docs background run failed")

        if background:
            background.add_task(_run)
        else:
            _run()

        return {"approved": n}
    elif shas:
        with db_connect() as con, con.cursor() as cur:
            cur.execute("UPDATE intake SET status='approved' WHERE agent_id=%s AND sha256 = ANY(%s)", (agent_id, shas))
            n = cur.rowcount
            con.commit()

        # schedule processing for these shas
        def _run_selected():
            try:
                from services.ingest import normalize as _normalize
                from services.ingest import indexer as _indexer
                m = minio_client()
                # normalize will process all raw rows for agent; indexer will pick up approved rows
                _normalize.normalize_batch(minio_con=m, limit=100, agent_id=agent_id)
                _indexer.run_once(batch=100, agent_id=agent_id)
            except Exception:
                logger.exception("approve selected background run failed")

        if background:
            background.add_task(_run_selected)
        else:
            _run_selected()

        return {"approved": n}
    else:
        raise HTTPException(400, "provide 'all':true or 'shas':[...]")

# ---- Ask (shared Ollama; per-agent settings) ----
# We try to import your hardened client from main; if not, use direct Ollama HTTP.
try:
    from apps.api.main import _call_model as call_model  # if you exposed it
except Exception:
    import requests, urllib.parse, os
    def call_model(backend, model_name, system_prompt, user_prompt, options=None):
        base = (os.getenv("OLLAMA_URL","http://localhost:11434")).rstrip("/")
        j = {
            "model": model_name,
            "messages": [{"role":"system","content":system_prompt},{"role":"user","content":user_prompt}],
            "stream": False,
            "options": {"num_predict": 256, **(options or {})}
        }
        r = requests.post(f"{base}/api/chat", json=j, timeout=300)
        r.raise_for_status()
        data = r.json()
        content = "".join([c.get("content","") for c in data.get("message",{}) and [data["message"]] or []]) or data.get("response","")
        return {"text": content, "raw": data}

@router.post("/{agent_id}/ask")
def ask(agent_id: str, p: AskIn, background: BackgroundTasks = None):
    with db_connect() as con, con.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM agents WHERE id=%s", (agent_id,))
        agent = cur.fetchone()
    if not agent: raise HTTPException(404, "Agent not found")

    # Retrieve top-K chunks for this agent
    qvec = _embed(p.question)
    coll = agent["collection"] or QDRANT_COLLECTION
    hits = _qdr.search(
        collection_name=coll,
        query_vector=qvec,
        limit=p.top_k or agent["top_k"],
        score_threshold=p.min_score or agent["min_score"],
        query_filter=qm.Filter(must=[qm.FieldCondition(key="agent_id", match=qm.MatchValue(value=agent_id))]),
        with_payload=True,
    )

    ctx_limit = p.max_ctx_chars or agent["max_ctx_chars"]
    chunks, citations, acc = [], [], 0
    for h in hits:
        txt = (h.payload or {}).get("text","")
        if not txt: continue
        if acc + len(txt) > ctx_limit: break
        acc += len(txt); chunks.append(txt)
        citations.append({"score": h.score, "uri": (h.payload or {}).get("uri"), "chunk_id": h.id})

    # log retrieval summary at debug level
    try:
        logger.debug("[ask] agent=%s hits=%d selected_chunks=%d acc_chars=%d", agent_id, len(hits), len(chunks), acc)
        if chunks:
            logger.debug("[ask] sample chunk (first 500 chars): %s", chunks[0][:500])
    except Exception:
        logger.exception("failed to log retrieval summary")

    tone = agent["tone"]; strict = agent["strictness"]
    sys = (
      f"You are a RAG assistant for agent {agent_id}. Tone: {tone}. Strictness: {strict}. "
      + ("Every claim must include a citation. " if agent["require_citations"] else "")
      + "Only answer from the provided context; if insufficient, say you don't know."
    )
    context_str = "\n\n".join(chunks) if chunks else "(no supporting chunks)"
    prompt = f"Question: {p.question}\n\nContext:\n{context_str}"


    # If a chat_id was provided, try to persist the user's question as a message.
    if p.chat_id:
        try:
            mid = str(uuid.uuid4())
            with db_connect() as con, con.cursor() as cur:
                cur.execute("SELECT id FROM chats WHERE id=%s AND agent_id=%s", (p.chat_id, agent_id))
                if cur.fetchone():
                    cur.execute(
                        "INSERT INTO messages (id, chat_id, sender, content, meta) VALUES (%s,%s,%s,%s,%s)",
                        (mid, p.chat_id, 'user', p.question, None)
                    )
                    # Update last_message_at immediately
                    cur.execute("UPDATE chats SET last_message_at = now(), updated_at = now() WHERE id=%s", (p.chat_id,))
                    con.commit()

                    # Schedule async title generation if chat currently has an empty name
                    def _maybe_generate_title(aid, chat_id, question):
                        try:
                            with db_connect() as c2, c2.cursor() as cur2:
                                cur2.execute("SELECT name FROM chats WHERE id=%s", (chat_id,))
                                row = cur2.fetchone()
                                cur_name = row[0] if row and row[0] else None
                                # If the chat already has a meaningful name (not a UI placeholder), skip generation.
                                # Frontend creates placeholders like "New chat 2025-..."; treat those as empty so
                                # the async generator can replace them with a concise model-produced title.
                                if cur_name and not (str(cur_name).startswith("New chat") or str(cur_name).startswith("_untitled")):
                                    return
                                # Build prompt and try Ollama generate/chat
                                import os, requests
                                title_prompt = (
                                    "Create a short, descriptive chat title (6 words or less) for this user question:\n\n"
                                    + (question or "") + "\n\nTitle:"
                                )
                                base = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
                                gen_url = f"{base}/api/generate"
                                payload = {"model": agent["model_name"], "prompt": title_prompt, "stream": False, "options": {"temperature": 0.1}}
                                resp = requests.post(gen_url, json=payload, timeout=30)
                                if resp.status_code == 404:
                                    chat_url = f"{base}/api/chat"
                                    resp = requests.post(chat_url, json={"model": agent["model_name"], "messages": [{"role": "user", "content": title_prompt}], "stream": False}, timeout=30)
                                resp.raise_for_status()
                                data = resp.json() or {}
                                if "response" in data:
                                    title_text = str(data.get("response", ""))
                                elif "message" in data and isinstance(data["message"], dict):
                                    title_text = str(data["message"].get("content", ""))
                                else:
                                    title_text = str(data)
                                title_text = (title_text or "").strip().splitlines()[0]
                                if not title_text:
                                    title_text = (question or "")[:60]
                                # Limit to 4 words for compact chat titles
                                import re
                                words = re.findall(r"\S+", title_text)
                                title_text = " ".join(words[:4])
                                title_text = title_text[:120]
                                cur2.execute("UPDATE chats SET name=%s, updated_at=now() WHERE id=%s", (title_text, chat_id))
                                c2.commit()
                        except Exception:
                            # best-effort only
                            try:
                                with db_connect() as c2, c2.cursor() as cur2:
                                    short = (question or "")[:60]
                                    if short:
                                        import re
                                        words = re.findall(r"\S+", short)
                                        short = " ".join(words[:4])
                                        cur2.execute("UPDATE chats SET name=%s, updated_at=now() WHERE id=%s", (short, chat_id))
                                        c2.commit()
                            except Exception:
                                pass

                    # schedule background generation
                    if background is not None:
                        background.add_task(_maybe_generate_title, agent_id, p.chat_id, p.question)
                    else:
                        import threading
                        threading.Thread(target=_maybe_generate_title, args=(agent_id, p.chat_id, p.question), daemon=True).start()
        except Exception:
            # best-effort persistence: don't fail the ask if DB write fails
            pass

    out = call_model(
        backend=agent["model_backend"],
        model_name=agent["model_name"],
        system_prompt=sys,
        user_prompt=prompt,
        options=p.model_options or {"num_predict": 256}
    )

    answer_text = out.get("text", "")

    # Persist assistant reply into messages if chat_id provided
    if p.chat_id:
        try:
            amid = str(uuid.uuid4())
            with db_connect() as con, con.cursor() as cur:
                cur.execute("SELECT id FROM chats WHERE id=%s AND agent_id=%s", (p.chat_id, agent_id))
                if cur.fetchone():
                    cur.execute(
                        "INSERT INTO messages (id, chat_id, sender, content, meta) VALUES (%s,%s,%s,%s,%s)",
                        (amid, p.chat_id, 'assistant', answer_text, json.dumps(out.get('raw')) if out.get('raw') else None)
                    )
                    cur.execute("UPDATE chats SET last_message_at = now(), updated_at = now() WHERE id=%s", (p.chat_id,))
                    con.commit()
        except Exception:
            pass

    return {"answer": answer_text, "citations": citations}


@router.delete("/{agent_id}")
def delete_agent(agent_id: str, background: BackgroundTasks = None):
    """Delete an agent and its corpus safely.

    Steps:
    - Ensure agent exists
    - Collect all shas for the agent from intake
    - For each sha, check whether other agents reference it; only remove objects when no other agent references same sha
    - Delete intake rows for this agent (this cascades to pending_doc via FK)
    - Remove vectors from Qdrant where payload.agent_id == agent_id
    - Delete agent row
    """
    # verify agent exists
    with db_connect() as con, con.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM agents WHERE id=%s", (agent_id,))
        agent = cur.fetchone()
    if not agent:
        raise HTTPException(404, "Agent not found")

    # gather shas to consider
    with db_connect() as con, con.cursor() as cur:
        cur.execute("SELECT sha256, id FROM intake WHERE agent_id=%s", (agent_id,))
        intake_rows = cur.fetchall()

    shas = [r[0] for r in intake_rows]
    intake_ids = [r[1] for r in intake_rows]

    def _cleanup():
        try:
            m = minio_client()
            # For each sha, only remove objects if no other agents reference it
            with db_connect() as con, con.cursor() as cur:
                for sha in set(shas):
                    cur.execute("SELECT count(*) FROM intake WHERE sha256=%s AND agent_id!=%s", (sha, agent_id))
                    other = cur.fetchone()[0]
                    if other == 0:
                        keys = [f"agents/{agent_id}/raw/{sha}", f"agents/{agent_id}/pending/{sha}.txt", f"agents/{agent_id}/pending/{sha}"]
                        for k in keys:
                            try:
                                m.remove_object(S3_BUCKET, k)
                            except Exception:
                                pass
        except Exception:
            pass

        # remove vectors from qdrant collection(s)
        try:
            coll = agent.get('collection') or QDRANT_COLLECTION
            # delete by filter where agent_id == agent_id
            _qdr.delete(collection_name=coll, where=qm.Filter(must=[qm.FieldCondition(key='agent_id', match=qm.MatchValue(value=agent_id))]))
        except Exception:
            pass

    # delete intake rows and agent row in DB (transactional)
    with db_connect() as con, con.cursor() as cur:
        # delete intake rows
        cur.execute("DELETE FROM intake WHERE agent_id=%s", (agent_id,))
        # delete agent
        cur.execute("DELETE FROM agents WHERE id=%s", (agent_id,))
        con.commit()

    if background is not None:
        background.add_task(_cleanup)
    else:
        _cleanup()

    return {"deleted_agent": agent_id, "deleted_intake_count": len(intake_ids)}
