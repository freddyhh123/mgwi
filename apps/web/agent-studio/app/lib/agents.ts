// Types and utilities for agent management
import { apiFetch } from './api';

export interface AgentDocument {
  id: string;
  sha: string;
  path: string;
  status: 'raw' | 'pending' | 'approved' | 'indexed';
  title: string | null;
  doc_type: string | null;
  metadata?: {
    pages?: number;
    word_count?: number;
    chars?: number;
  };
}

export interface AgentSettings {
  name: string;
  model_name: string;
  description?: string;
  tone?: string;
  require_citations?: boolean;
  strictness?: string;
  min_score?: number;
  top_k?: number;
  min_sources?: number;
  max_ctx_chars?: number;
}

// Edit model API functions
export async function getAgentSettings(agentId: string): Promise<AgentSettings> {
  const agent = await apiFetch(`/agents/${agentId}`);
  return agent;
}

export async function getAgentDocuments(agentId: string): Promise<AgentDocument[]> {
  const docs = await apiFetch(`/agents/${agentId}/documents`);
  return docs;
}

export async function updateAgent(agentId: string, settings: AgentSettings) {
  await apiFetch(`/agents/${agentId}`, {
    method: 'PUT',
    body: JSON.stringify(settings),
  });
}

// File operations
export async function uploadDocument(agentId: string, file: File): Promise<{ sha: string }> {
  const form = new FormData();
  form.append('file', file);
  const result = await apiFetch(`/agents/${agentId}/upload`, {
    method: 'POST',
    body: form,
  });
  return { sha: result.sha };
}

export async function downloadDocument(agentId: string, sha: string): Promise<{ url: string }> {
  const result = await apiFetch(`/agents/${agentId}/download/${sha}`);
  return { url: result.url };
}

export async function approveDocuments(agentId: string, shas: string[]) {
  await apiFetch(`/agents/${agentId}/approve`, {
    method: 'POST',
    body: JSON.stringify({ shas }),
  });
}

export async function deleteDocument(agentId: string, sha: string) {
  await apiFetch(`/agents/${agentId}/documents/${sha}`, { method: 'DELETE' });
}

export async function removeDocuments(agentId: string, shas: string[]) {
  await apiFetch(`/agents/${agentId}/remove`, { method: 'POST', body: JSON.stringify({ shas }) });
}

export async function deleteAgent(agentId: string) {
  await apiFetch(`/agents/${agentId}`, { method: 'DELETE' });
}

// Chat APIs
export async function createChat(agentId: string, name?: string | null, meta?: any) {
  const body: any = {};
  if (name) body.name = name;
  if (meta) body.meta = meta;
  const result = await apiFetch(`/agents/${agentId}/chats`, {
    method: 'POST',
    body: JSON.stringify(body),
  });
  return result;
}

export async function updateChat(agentId: string, chatId: string, updates: { name?: string | null; meta?: any }) {
  const result = await apiFetch(`/agents/${agentId}/chats/${chatId}`, {
    method: 'PATCH',
    body: JSON.stringify(updates),
  });
  return result;
}

export async function listChats(agentId: string, limit = 100, offset = 0) {
  const rows = await apiFetch(`/agents/${agentId}/chats?limit=${limit}&offset=${offset}`);
  return rows as Array<{ id: string; name: string; meta?: any; created_at?: string; last_message_at?: string }>;
}

export async function appendMessage(agentId: string, chatId: string, sender: 'user' | 'assistant', content: string, meta?: any) {
  const res = await apiFetch(`/agents/${agentId}/chats/${chatId}/messages`, {
    method: 'POST',
    body: JSON.stringify({ sender, content, meta }),
  });
  return res;
}

export async function getMessages(agentId: string, chatId: string, limit = 100, offset = 0) {
  const rows = await apiFetch(`/agents/${agentId}/chats/${chatId}/messages?limit=${limit}&offset=${offset}`);
  return rows as Array<{ id: string; chat_id: string; sender: string; content: string; meta?: any; created_at?: string }>;
}

// Helpers
export function formatDocumentSize(chars?: number) {
  if (!chars) return '';
  const kb = chars / 1024;
  return kb < 1024 ? `${kb.toFixed(1)} KB` : `${(kb / 1024).toFixed(1)} MB`;
}