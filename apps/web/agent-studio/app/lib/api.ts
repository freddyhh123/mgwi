"use client";

// normalize API base (strip trailing slash)
export const API_BASE = (typeof process !== 'undefined' && process.env && process.env.NEXT_PUBLIC_API_BASE) || undefined;
// runtime-safe base (fallback to localhost:8000 when API_BASE is not available in the client)
export const BASE = (API_BASE || "http://localhost:8000").replace(/\/$/, "");

// Shared fetch wrapper with proper headers
export async function apiFetch(path: string, init?: RequestInit) {
  const isFormData = (init && init.body instanceof FormData);
  const headers = isFormData
    ? (init?.headers || {})
    : { "Content-Type": "application/json", ...(init?.headers || {}) };
  const r = await fetch(`${BASE}${path}`, {
    ...init,
    headers,
  });
  if (!r.ok) {
    const text = await r.text().catch(() => "(no body)");
    throw new Error(`API error ${r.status}: ${text}`);
  }
  return r.json();
}

// Common types
export interface Agent {
  id: string;
  name: string;
  model_name: string;
  top_k: number;
  min_score: number;
  max_ctx_chars: number;
  tone?: string;
  require_citations?: boolean;
  system_prompt?: string;
  created_at?: string;
}

export interface AgentStatus {
  pending: number;
  indexed: number;
  total: number;
}