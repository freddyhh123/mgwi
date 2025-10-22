-- Migration to change intake table uniqueness constraint from sha256 to (agent_id, sha256)

ALTER TABLE intake DROP CONSTRAINT IF EXISTS intake_sha256_key;

-- Add a new unique constraint on (agent_id, sha256)
ALTER TABLE intake ADD CONSTRAINT intake_agent_sha256_key UNIQUE (agent_id, sha256);
