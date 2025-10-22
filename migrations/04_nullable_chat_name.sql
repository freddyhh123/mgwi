-- Migration: 04_nullable_chat_name.sql
-- Make chats.name nullable so frontend can create unnamed chats and the async title generator can set names later

ALTER TABLE chats ALTER COLUMN name DROP NOT NULL;

-- Note: the unique constraint (agent_id, name) will still prevent two identical non-null names per agent.
-- If you need to allow multiple unnamed chats, consider removing the uniqueness constraint or adding
-- a special placeholder value handling. Currently NULLs are allowed and won't conflict with the unique constraint.
