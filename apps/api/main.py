from __future__ import annotations
import os
from fastapi import FastAPI, HTTPException,Body
import psycopg
from pydantic import BaseModel
from typing import List, Dict, Any, Optional
from fastapi import FastAPI
from pydantic import BaseModel
import os, json, re, math, requests
from qdrant_client import QdrantClient, models as qm
from sentence_transformers import SentenceTransformer
from common.config import SQL_NATIVE, db_connect
from fastapi.middleware.cors import CORSMiddleware
from apps.api.agents import router as agents_router

QDRANT_URL        = os.getenv("QDRANT_URL", "http://localhost:6333")
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "docs")
EMBED_MODEL_NAME  = os.getenv("EMBED_MODEL", "all-MiniLM-L6-v2")
SQL_URL = os.getenv("SQL_URL", "postgresql+psycopg://app:app@localhost:5432/app")

# Choose model backend: "ollama" or "openai"
MODEL_BACKEND     = os.getenv("MODEL_BACKEND", "ollama").lower()

OLLAMA_URL   = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3:8b-instruct")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
OPENAI_MODEL   = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

qdrant   = QdrantClient(QDRANT_URL)
embedder = SentenceTransformer(EMBED_MODEL_NAME)

app = FastAPI(title="RAG API", version="0.1.0")
_allow_all = os.getenv("DEV_ALLOW_ALL_ORIGINS", "0") in ("1", "true", "True")
if _allow_all:
    cors_origins = ["*"]
else:
    cors_origins = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
    ]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(agents_router)

class AskReq(BaseModel):
    question: str
    top_k: int = 6
    min_score: float = 0.25     # cosine sim floor (0..1)
    tier_max: int = 1           # allow payload.tier <= this (we store ints)
    max_ctx_chars: int = 16000  # safety cap for context length
    require_citations: bool = True

class HitOut(BaseModel):
    score: float
    source_id: Optional[str] = None
    tier: Optional[int] = None
    year: Optional[int] = None
    text: str

class CitationOut(BaseModel):
    index: int
    source_id: Optional[str] = None
    tier: Optional[int] = None
    year: Optional[int] = None

class AskRes(BaseModel):
    answer: str
    citations: List[CitationOut]
    hits: List[HitOut]
    
def _build_context_blocks(points: List[qm.ScoredPoint], min_score: float) -> List[str]:
    blocks = []
    for i, p in enumerate(points, 1):
        if p.score < min_score:
            continue
        pl = p.payload or {}
        snippet = (pl.get("text") or "")[:4000]
        year    = pl.get("year") or ""
        tier    = pl.get("tier")
        sid     = pl.get("source_id", f"SRC_{i}")
        blocks.append(f"[{i}] (source_id={sid}, tier={tier}, year={year})\n{snippet}")
    return blocks


def _system_preamble() -> str:
    return (
        "You are a cautious analyst. Use ONLY the supplied context.\n"
        "Rules:\n"
        "• Do not invent facts, numbers, or years.\n"
        "• If a detail is not supported by the context, say: 'Unknown based on provided sources.'\n"
        "• Cite claims with [n] where n matches the context block indices.\n"
        "• Keep answers concise and factual.\n"
    )

def _user_prompt(question: str, blocks: List[str]) -> str:
    ctx = "\n\n".join(blocks)
    return (
        f"Question: {question}\n\n"
        f"Context blocks:\n{ctx}\n\n"
        "Answer strictly using the context with inline citations like [1], [2]."
    )
    
def _ollama_generate(prompt: str, *, model: str, base_url: str) -> str:
    gen_url = f"{base_url}/api/generate"
    payload = {"model": model, "prompt": prompt, "stream": False, "options": {"temperature": 0.1}}
    resp = requests.post(gen_url, json=payload, timeout=120)
    if resp.status_code == 404:
        # Fallback to chat API (some setups expose only /api/chat)
        chat_url = f"{base_url}/api/chat"
        chat_payload = {"model": model, "messages":[{"role":"user","content": prompt}], "stream": False}
        resp = requests.post(chat_url, json=chat_payload, timeout=120)
    resp.raise_for_status()
    data = resp.json() or {}
    # normalize possible shapes
    if "response" in data:
        return data["response"].strip()
    if "message" in data and isinstance(data["message"], dict):
        return (data["message"].get("content") or "").strip()
    return json.dumps(data)

def _openai_generate(prompt: str) -> str:
    # minimal REST call; avoids SDK dependency
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY not set")
    headers = {
        "Authorization": f"Bearer {OPENAI_API_KEY}",
        "Content-Type": "application/json",
    }
    data = {
        "model": OPENAI_MODEL,
        "messages": [
            {"role": "system", "content": _system_preamble()},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.1,
    }
    r = requests.post("https://api.openai.com/v1/chat/completions", headers=headers, json=data, timeout=120)
    r.raise_for_status()
    js = r.json()
    return js["choices"][0]["message"]["content"].strip()

def _call_model(
    question: str,
    points: List[qm.ScoredPoint],
    min_score: float,
    max_ctx_chars: int,
    *,
    backend: str,
    model_name: str
    ) -> str:
    blocks = _build_context_blocks(points, min_score)
    # cap context for safety
    total = 0
    pruned = []
    for b in blocks:
        if total + len(b) > max_ctx_chars:
            break
        pruned.append(b)
        total += len(b)
    prompt = _user_prompt(question, pruned)
    # include system content for Ollama too (prefix pattern)
    full_prompt = _system_preamble() + "\n\n" + prompt
    try:
        if backend == "openai":
            # system prompt is added inside _openai_generate
            return _openai_generate(prompt.replace("\0",""))
        # default: ollama
        return _ollama_generate(full_prompt.replace("\0",""), model=model_name, base_url=OLLAMA_URL)
    except requests.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"ollama_http_error {e.response.status_code}: {e.response.text[:200]}")
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"model_error: {type(e).__name__}: {str(e)[:200]}")


def _has_citations(txt: str) -> bool:
    return bool(re.search(r"\[(\d{1,3})\]", txt))

def _collect_unique_citations(points: List[qm.ScoredPoint], min_score: float) -> List[CitationOut]:
    out: List[CitationOut] = []
    seen = set()
    idx = 0
    for i, p in enumerate(points, 1):
        if p.score < min_score:
            continue
        pl = p.payload or {}
        sid = pl.get("source_id")
        if sid in seen:
            continue
        seen.add(sid)
        idx += 1
        out.append(CitationOut(
            index=i,
            source_id=sid,
            tier=pl.get("tier"),
            year=pl.get("year"),
        ))
    return out

@app.get("/health")
def health():
    try:
        cols = [c.name for c in qdrant.get_collections().collections]
        return {"ok": True, "collections": cols}
    except Exception as e:
        return {"ok": False, "error": str(e)}

class PipelineQuery(BaseModel):
    product: str
    detail_level: str = "high"

@app.post("/pipeline")
def pipeline(q: PipelineQuery):
    # TODO: wire: retrieve -> synthesize -> validate
    return {
        "product": q.product,
        "steps": [],
        "notes": "RAG not wired yet. This is a stub to verify plumbing."
    }

@app.post("/ask", response_model=AskRes)
def ask(req: AskReq):
    # 1) embed query
    qvec = embedder.encode(req.question).tolist()

    # 2) retrieve
    hits: List[qm.ScoredPoint] = qdrant.search(
        collection_name=QDRANT_COLLECTION,
        query_vector=qvec,
        limit=max(int(req.top_k), 1),
        with_payload=True,
        with_vectors=False,
    )

    # 3) soft-score + tier filter (tier <= tier_max if present)
    min_score = float(req.min_score)
    tier_max = int(req.tier_max) if req.tier_max is not None else None
    filtered = []
    for h in hits:
        if h.score < min_score:
            continue
        tier = (h.payload or {}).get("tier")
        if tier_max is not None and isinstance(tier, (int, float)) and tier > tier_max:
            continue
        filtered.append(h)

    # package hit previews
    hit_out: List[HitOut] = []
    for h in filtered:
        pl = h.payload or {}
        hit_out.append(HitOut(
            score=float(h.score),
            source_id=pl.get("source_id"),
            tier=pl.get("tier"),
            year=pl.get("year"),
            text=(pl.get("text") or "")[:800],
        ))

    if not filtered:
        return AskRes(
            answer="I don’t have sufficient evidence in the indexed corpus to answer. "
                   "Try approving/indexing more documents or lower min_score.",
            citations=[],
            hits=[]
        )

    # 4) call model with strict prompt
    backend = MODEL_BACKEND  # use globals for the default /ask route
    model_name = OLLAMA_MODEL if backend == "ollama" else OPENAI_MODEL
    answer = _call_model(
        question=req.question,
        points=filtered,
        min_score=min_score,
        max_ctx_chars=int(req.max_ctx_chars),
        backend=backend,
        model_name=model_name,
    )

    # 5) enforce citations if requested
    if req.require_citations and not _has_citations(answer):
        answer = "Unknown based on provided sources."

    # 6) collect citation metadata (unique by source)
    citations = _collect_unique_citations(filtered, min_score)

    return AskRes(answer=answer, citations=citations, hits=hit_out)

@app.post("/approve_all")
def approve_all(agent_id: str = Body(..., embed=True), only_pdf: bool = True):
    cond = "AND (p.doc_type='pdf' OR i.content_type LIKE 'application/pdf%')" if only_pdf else ""
    with db_connect() as conn, conn.cursor() as cur:
        cur.execute(f"""
            UPDATE intake i
            SET status='approved'
            FROM pending_doc p
            WHERE p.intake_id=i.id
              AND i.status='pending'
              AND i.agent_id=%s
              {cond}
        """, (agent_id,))
        n = cur.rowcount
        conn.commit()
    return {"approved": n}

@app.get("/__routes")
def __routes():
    return [r.path for r in app.router.routes]

