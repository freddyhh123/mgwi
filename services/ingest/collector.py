import os, re, time, uuid, hashlib,argparse, yaml, os
from urllib.parse import urlparse, urljoin
import requests, yaml
from minio import Minio
from io import BytesIO
from common.config import S3_BUCKET, S3_ENDPOINT, ensure_bucket, db_connect, minio_client, AGENT_ID
import json

session = requests.Session()
session.headers.update({"User-Agent": "corpus-collector/0.1"})

ROBOTS_CACHE = {}
def robots_allowed(netloc, path):
    return True

def load_cfg(seed_path=None, allowlist_path="allowlist.yml"):
    with open(allowlist_path) as f:
        allow = yaml.safe_load(f)

    if seed_path:
        with open(seed_path) as f:
            y = yaml.safe_load(f)
        # Support both formats:
        # - Rich agent YAML: {subject, agent_id, sources:[{url,...}]}
        # - Simple seeds.yml: {seeds:[url,...]}
        if "sources" in y:                   # rich file
            agent_id = y.get("agent_id", os.getenv("AGENT_ID", AGENT_ID))
            urls = [s["url"] for s in y["sources"] if "url" in s]
            meta = {s["url"]: {k:v for k,v in s.items() if k not in ("url")} for s in y["sources"]}
            return allow, urls, agent_id, meta
        elif "seeds" in y:                   # simple file
            return allow, y["seeds"], os.getenv("AGENT_ID", AGENT_ID), {}
        else:
            raise ValueError("Seed YAML missing 'sources' or 'seeds' key.")
    else:
        # legacy path: default seeds.yml
        with open("seeds.yml") as f:
            sy = yaml.safe_load(f)
        return allow, sy["seeds"], os.getenv("AGENT_ID", AGENT_ID), {}

def allowed(url, allow):
    u = urlparse(url)
    if u.netloc not in allow["domains"]:
        return False
    prefixes = allow.get("paths", {}).get(u.netloc, [])
    if not prefixes:
        return True
    return any(u.path.startswith(p) for p in prefixes)

def fetch(url):
    r = session.get(url, timeout=60)
    r.raise_for_status()
    return r.content, r.headers.get("content-type", "application/octet-stream")

DDL = """
CREATE TABLE IF NOT EXISTS agents (
  id UUID PRIMARY KEY,
  name TEXT NOT NULL,
  owner TEXT,
  model_backend TEXT DEFAULT 'ollama',
  model_name TEXT DEFAULT 'mistral:7b-instruct',
  collection TEXT,
  strictness TEXT DEFAULT 'strict',
  min_score REAL DEFAULT 0.25,
  top_k INT DEFAULT 6,
  min_sources INT DEFAULT 1,
  require_citations BOOLEAN DEFAULT TRUE,
  tone TEXT DEFAULT 'neutral',
  max_ctx_chars INT DEFAULT 16000,
  created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS intake (
  id UUID PRIMARY KEY,
  agent_id UUID REFERENCES agents(id) ON DELETE SET NULL,
  url TEXT, domain TEXT, path TEXT,
  fetched_at TIMESTAMPTZ DEFAULT now(),
  sha256 TEXT UNIQUE,
  size_bytes BIGINT, content_type TEXT,
  status TEXT CHECK (status IN ('raw','pending','approved','indexed','rejected','quarantined')),
  reason JSONB
);

CREATE TABLE IF NOT EXISTS pending_doc (
  intake_id UUID PRIMARY KEY REFERENCES intake(id) ON DELETE CASCADE,
  agent_id UUID REFERENCES agents(id) ON DELETE CASCADE,
  detected_title TEXT,
  org TEXT, year INT, tier SMALLINT,
  license TEXT, doc_type TEXT, topics TEXT[],
  text_path TEXT,
  meta JSONB
);

CREATE INDEX IF NOT EXISTS idx_intake_agent_status ON intake(agent_id, status);
CREATE INDEX IF NOT EXISTS idx_pending_agent ON pending_doc(agent_id);

-- seed a default agent & its collection name
INSERT INTO agents (id, name, collection)
VALUES ('00000000-0000-0000-0000-000000000001','Default Agent','docs')
ON CONFLICT (id) DO NOTHING;
"""

def init_db():
    with db_connect() as conn:
        with conn.cursor() as cur:
            cur.execute(DDL)
            conn.commit()

def collect():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", help="Path to rich YAML (subject/sources) or simple seeds.yml")
    parser.add_argument("--allow", default="allowlist.yml")
    args = parser.parse_args()

    allow, seeds, agent_id, seed_meta = load_cfg(args.seeds, args.allow)
    ensure_bucket()
    m = minio_client()

    with db_connect() as conn, conn.cursor() as cur:
        for url in seeds:
            # 1) basic allowlist gate
            if not allowed(url, allow):
                continue

            u = urlparse(url)

            # 2) fetch bytes + content-type
            try:
                resp = session.get(url, timeout=60)
                resp.raise_for_status()
                data = resp.content
                ctype = resp.headers.get("content-type", "application/octet-stream")
            except Exception as e:
                # could log e here
                continue

            # Optional: skip HTML landing pages if you only want PDFs/CSVs
            if "text/html" in (ctype or "").lower():
                continue

            # 3) hash for de-duplication
            sha = hashlib.sha256(data).hexdigest()

            # 4) dedupe check in DB
            cur.execute("SELECT EXISTS (SELECT 1 FROM intake WHERE sha256=%s)", (sha,))
            (exists,) = cur.fetchone()
            if exists:
                continue

            # 5) upload to MinIO under agent prefix
            s3_key = f"agents/{agent_id}/raw/{sha}"
            try:
                m.put_object(S3_BUCKET, s3_key, BytesIO(data), length=len(data))
            except Exception:
                # skip if storage fails
                continue

            # 6) collect lightweight headers/meta (and seed meta if present)
            try:
                head = session.head(url, timeout=30)
                headers = dict(head.headers)
            except Exception:
                headers = {}

            reason_meta = {"headers": headers}
            if url in seed_meta:
                reason_meta["seed"] = seed_meta[url]

            # 7) insert intake row
            iid = str(uuid.uuid4())
            cur.execute(
                """
                INSERT INTO intake (
                    id, agent_id, url, domain, path, sha256, size_bytes, content_type, status, reason
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, 'raw', %s
                )
                ON CONFLICT (sha256) DO NOTHING
                """,
                (iid, agent_id, url, u.netloc, u.path, sha, len(data), ctype, json.dumps(reason_meta)),
            )
            conn.commit()
            time.sleep(0.1)  # politeness delay


if __name__ == "__main__":
    collect()