-- === agents (per-agent config) ===
CREATE TABLE IF NOT EXISTS agents (
  id UUID PRIMARY KEY,
  name TEXT NOT NULL,
  owner TEXT,
  model_backend TEXT DEFAULT 'ollama',
  model_name TEXT DEFAULT 'mistral:7b-instruct',
  collection TEXT,                       -- qdrant collection name for this agent (e.g., 'docs' or 'agent_<id>')
  strictness TEXT DEFAULT 'strict',      -- strict | balanced | exploratory (free-text for now)
  min_score REAL DEFAULT 0.25,
  top_k INT DEFAULT 6,
  min_sources INT DEFAULT 1,
  require_citations BOOLEAN DEFAULT TRUE,
  tone TEXT DEFAULT 'neutral',           -- terse | neutral | friendly | formal
  max_ctx_chars INT DEFAULT 16000,
  created_at TIMESTAMPTZ DEFAULT now()
);

-- === intake (raw items fetched by collector) ===
CREATE TABLE IF NOT EXISTS intake (
  id UUID PRIMARY KEY,
  agent_id UUID REFERENCES agents(id) ON DELETE SET NULL,
  url TEXT,
  domain TEXT,
  path TEXT,
  fetched_at TIMESTAMPTZ DEFAULT now(),
  sha256 TEXT UNIQUE,
  size_bytes BIGINT,
  content_type TEXT,
  status TEXT CHECK (status IN ('raw','pending','approved','indexed','rejected','quarantined')),
  reason JSONB
);

-- === pending_doc (normalized text + detected metadata) ===
CREATE TABLE IF NOT EXISTS pending_doc (
  intake_id UUID PRIMARY KEY REFERENCES intake(id) ON DELETE CASCADE,
  agent_id UUID REFERENCES agents(id) ON DELETE CASCADE,
  detected_title TEXT,
  org TEXT,
  year INT,
  tier SMALLINT,
  license TEXT,
  doc_type TEXT,          -- pdf | csv | tsv | html | ...
  topics TEXT[],
  text_path TEXT,         -- MinIO key: e.g., agents/<agent_id>/pending/<sha>.txt
  meta JSONB
);

-- Helpful indexes
CREATE INDEX IF NOT EXISTS idx_intake_agent_status ON intake(agent_id, status);
CREATE INDEX IF NOT EXISTS idx_pending_agent ON pending_doc(agent_id);

-- Seed a default agent (so everything works out of the box)
INSERT INTO agents (id, name, collection)
VALUES ('00000000-0000-0000-0000-000000000001','Default Agent','docs')
ON CONFLICT (id) DO NOTHING;
