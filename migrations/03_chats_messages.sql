-- Migration: 03_chats_messages.sql
-- Add chats and messages tables for per-agent chat history

CREATE TABLE IF NOT EXISTS chats (
  id UUID PRIMARY KEY,
  agent_id UUID NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  created_at TIMESTAMPTZ DEFAULT now(),
  updated_at TIMESTAMPTZ DEFAULT now(),
  meta JSONB,
  last_message_at TIMESTAMPTZ,
  CONSTRAINT chats_agent_name_unique UNIQUE (agent_id, name)
);

CREATE INDEX IF NOT EXISTS idx_chats_agent_lastmsg ON chats (agent_id, last_message_at DESC);

CREATE TABLE IF NOT EXISTS messages (
  id UUID PRIMARY KEY,
  chat_id UUID NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  sender TEXT NOT NULL,
  content TEXT NOT NULL,
  created_at TIMESTAMPTZ DEFAULT now(),
  meta JSONB,
  tokens INTEGER,
  embedding_id UUID
);

CREATE INDEX IF NOT EXISTS idx_messages_chat_created ON messages (chat_id, created_at);
