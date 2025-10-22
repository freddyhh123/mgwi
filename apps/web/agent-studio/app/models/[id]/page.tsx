"use client";
import { useEffect, useMemo, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { Agent, AgentStatus, apiFetch } from "../../lib/api";
import {
  deleteAgent,
  listChats,
  createChat,
  getMessages,
  updateChat,
} from "../../lib/agents";
import Nav from "../../components/nav";

interface Message {
  role: "user" | "assistant";
  content: string;
  citations?: Array<{ score?: number; uri: string }>; // score can be undefined
  id?: string;
  created_at?: string;
}

type RouteParams = { id: string };

export default function ModelPage() {
  const { id } = useParams<RouteParams>();
  const router = useRouter();

  const [agent, setAgent] = useState<Agent | null>(null);
  const [status, setStatus] = useState<AgentStatus | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [asking, setAsking] = useState(false);
  const [chats, setChats] = useState<Array<{ id: string; name: string }>>([]);
  const [selectedChat, setSelectedChat] = useState<string | null>(null);
  // UI state
  const [newChatName, setNewChatName] = useState("");
  const [editingChatName, setEditingChatName] = useState<string | null>(null);
  const [editingNameValue, setEditingNameValue] = useState<string>("");

  // --- helpers --------------------------------------------------------------
  const hasSelectedChat = useMemo(
    () => !!(selectedChat && selectedChat.trim()),
    [selectedChat]
  );

  function normalizeAndDedupe(rows: any[]): Message[] {
    const out: Message[] = [];
    const seen = new Set<string>();
    for (const r of rows || []) {
      const citations = Array.isArray(r?.meta?.citations)
        ? r.meta.citations.map((c: any) => ({
            uri: String(c?.uri ?? ""),
            score:
              typeof c?.score === "number"
                ? c.score
                : Number.isFinite(Number(c?.score))
                ? Number(c.score)
                : undefined,
          }))
        : [];
      const m: Message = {
        id: r.id,
        role: r.sender === "assistant" ? "assistant" : "user",
        content: String(r.content ?? ""),
        citations,
        created_at: r.created_at,
      };
      const key = m.id ?? `${m.role}:${m.created_at ?? ""}:${m.content}`;
      if (key && !seen.has(key)) {
        seen.add(key);
        out.push(m);
      }
    }
    return out;
  }

  // Refresh chats helper used in multiple places
  async function refreshChats() {
    if (!id) return;
    try {
      const cs = await listChats(id);
      const safe = cs || [];
      setChats(safe);
      // if nothing selected, pick the first
      if (!selectedChat && safe.length > 0) {
        setSelectedChat((prev) => prev ?? safe[0].id);
      }
    } catch (e) {
      console.error("Failed to refresh chats", e);
    }
  }

  // Load agent details + chats
  useEffect(() => {
    if (!id) return;
    let cancelled = false;
    (async () => {
      try {
        const [a, s] = await Promise.all([
          apiFetch(`/agents/${id}`),
          apiFetch(`/agents/${id}/status`),
        ]);
        if (!cancelled) {
          setAgent(a);
          setStatus(s);
        }
      } catch (e) {
        console.error("Failed to load agent/status", e);
      }
      try {
        // use the helper to populate chats
        await refreshChats();
        if (!cancelled) {
          // nothing else; refreshChats manages state
        }
      } catch (e) {
        console.error("Failed to load chats", e);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [id]);

  // Ask the agent
  async function ask() {
    if (asking) return; // prevent double-submits
    const question = input.trim();
    if (!question) return;

    setInput("");
    setAsking(true);

    try {
      // If there's no selected chat, create one with a temporary unique placeholder name
      let chatId = selectedChat;
      if (!chatId && id) {
        try {
          // short timestamp to keep names readable and unique
          const ts = new Date().toISOString().replace(/[:.]/g, "-");
          const placeholder = `New chat ${ts}`;
          const res = await createChat(id, placeholder);
          const newId = res?.id as string;
          if (newId) {
            setChats((prev) => [{ id: newId, name: placeholder }, ...prev]);
            setSelectedChat(newId);
            chatId = newId;
          }
        } catch (e) {
          console.warn("failed to create placeholder chat, continuing without it", e);
          chatId = null;
        }
      }

      // optimistic local append for the user message
      setMessages((prev) => [...prev, { role: "user", content: question }]);

      const resp = await apiFetch(`/agents/${id}/ask`, {
        method: "POST",
        body: JSON.stringify({ question, chat_id: chatId ?? undefined }),
      });

      if (chatId) {
        // Refresh canonical messages from server to avoid duplicates
        try {
          const rows = await getMessages(id, chatId as string);
          const deduped = normalizeAndDedupe(rows || []);
          setMessages(deduped);
        } catch (e) {
          console.warn("failed to refresh messages", e);
        }
      } else {
        // No chat thread selected: show the direct response
        const content =
          (resp && (resp.answer || resp.message || resp.content)) ||
          "(no answer returned)";
        const citations: Message["citations"] = Array.isArray(resp?.citations)
          ? resp.citations
          : [];
        setMessages((prev) => [
          ...prev,
          { role: "assistant", content, citations },
        ]);
      }

      // Refresh chat list multiple times (immediate, short, and later) to pick up async title generation
      void refreshChats();
      setTimeout(() => void refreshChats(), 1000);
      setTimeout(() => void refreshChats(), 2500);
      setTimeout(() => void refreshChats(), 6000);
    } catch (e: any) {
      setMessages((prev) => [
        ...prev,
        {
          role: "assistant",
          content: `Error: ${e?.message || String(e)}`,
        },
      ]);
    } finally {
      setAsking(false);
    }
  }

  // Load messages whenever the selected chat changes
  useEffect(() => {
    if (!hasSelectedChat || !id) return;
    let mounted = true;
    (async () => {
      try {
        const rows = await getMessages(id, selectedChat as string);
        if (!mounted) return;
        const deduped = normalizeAndDedupe(rows || []);
        setMessages(deduped);
      } catch (e) {
        console.error("failed to load messages", e);
      }
    })();
    return () => {
      mounted = false;
    };
  }, [hasSelectedChat, selectedChat, id]);

  // create unnamed chat (frontend placeholder will be inserted)
  async function handleNewChat() {
    if (!id) return;
    try {
      const res = await createChat(id, null);
      const newId = res?.id as string;
      const placeholder = `New chat ${new Date().toISOString().replace(/[:.]/g, "-")}`;
  setChats((prev) => [{ id: newId, name: placeholder }, ...prev]);
      setSelectedChat(newId);
  void refreshChats();
  setTimeout(() => void refreshChats(), 2500);
  setTimeout(() => void refreshChats(), 6000);
    } catch (e) {
      console.error("failed to create chat", e);
      alert("Failed to create chat");
    }
  }

  function beginEditChat(chatId: string) {
    const c = chats.find((c) => c.id === chatId);
    setEditingChatName(chatId);
    setEditingNameValue(c?.name || "");
  }

  async function saveChatName() {
    if (!editingChatName) return;
    try {
      await updateChat(id!, editingChatName, { name: editingNameValue });
      setChats((prev) => prev.map((c) => (c.id === editingChatName ? { ...c, name: editingNameValue } : c)));
      setEditingChatName(null);
      setEditingNameValue("");
      void refreshChats();
    } catch (e) {
      console.error("failed to rename chat", e);
      alert('Failed to rename chat');
    }
  }

  if (!agent) {
    return (
      <div className="min-h-screen bg-gradient-to-b from-neutral-50 to-neutral-100 dark:from-neutral-950 dark:to-neutral-900 text-neutral-900 dark:text-neutral-100">
        <Nav />
        <main className="max-w-6xl mx-auto px-4 py-8">
          <div className="text-center py-12 text-neutral-500">Loading...</div>
        </main>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gradient-to-b from-neutral-50 to-neutral-100 dark:from-neutral-950 dark:to-neutral-900 text-neutral-900 dark:text-neutral-100">
      <Nav />
      <main className="max-w-6xl mx-auto px-4 py-8">
        <div className="flex justify-between items-start mb-8 gap-3">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">{agent.name}</h1>
            <p className="text-sm text-neutral-500">
              {agent.model_name} • {status?.indexed ?? 0} docs indexed
              {typeof status?.pending === "number" && status.pending > 0
                ? ` • ${status.pending} pending`
                : ""}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => router.push(`/studio/${id}/edit`)}
              className="px-3 py-2 text-sm border border-neutral-300 dark:border-neutral-700 rounded-xl hover:bg-white/50 dark:hover:bg-neutral-800/50"
            >
              Edit Model
            </button>
            <button
              onClick={async () => {
                if (!confirm("Delete this model and its corpus? This cannot be undone."))
                  return;
                try {
                  await deleteAgent(id);
                  router.push("/models");
                } catch (e) {
                  console.error(e);
                  alert("Failed to delete model");
                }
              }}
              className="px-3 py-2 text-sm border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-950 text-red-600 dark:text-red-400 rounded-xl"
            >
              Delete Model
            </button>
          </div>
        </div>

        <div className="grid grid-cols-[280px_1fr] gap-6">
          {/* Sidebar */}
          <aside className="border rounded p-3 bg-neutral-50 dark:bg-neutral-900">
            <style>{`
              .scroll-text {
                transition: transform 0.3s linear;
                will-change: transform;
                display: inline-block;
                padding-right: 8px;
              }
              .group:hover .scroll-text {
                animation: scroll-left 6s linear infinite;
              }
              @keyframes scroll-left {
                0% { transform: translateX(0); }
                50% { transform: translateX(-30%); }
                100% { transform: translateX(0); }
              }
            `}</style>
            <div className="flex items-center justify-between mb-3">
              <div className="text-sm font-semibold">Chats</div>
              <button onClick={() => handleNewChat()} className="px-2 py-1 text-sm border rounded">New</button>
            </div>
            <div className="space-y-2 overflow-y-auto max-h-[60vh]">
              {chats.map((c) => (
                <div key={c.id} className={`p-2 rounded cursor-pointer border ${selectedChat === c.id ? 'bg-white dark:bg-neutral-800 border-neutral-300' : 'bg-transparent'}`} onClick={() => setSelectedChat(c.id)}>
                  <div className="flex items-center justify-between gap-2">
                    <div className="text-sm overflow-hidden whitespace-nowrap group">
                      <span className="scroll-text inline-block">{c.name || '(untitled)'}</span>
                    </div>
                    <div className="flex gap-1">
                      <button onClick={(e) => { e.stopPropagation(); beginEditChat(c.id); }} className="text-xs px-2 py-1 border rounded">Edit</button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
            {selectedChat && (
              <div className="mt-3">
                {editingChatName === selectedChat ? (
                  <div className="flex gap-2">
                    <input value={editingNameValue} onChange={(e) => setEditingNameValue(e.target.value)} className="flex-1 px-2 py-1 border rounded" />
                    <button onClick={saveChatName} className="px-2 py-1 border rounded">Save</button>
                    <button onClick={() => setEditingChatName(null)} className="px-2 py-1 border rounded">Cancel</button>
                  </div>
                ) : null}
              </div>
            )}
          </aside>

          {/* Chat messages area */}
          <div>
            <div className="space-y-6">
              {messages.map((msg, i) => (
              <div
                key={msg.id ?? `${msg.created_at ?? ""}:${i}`}
                className={`flex ${
                  msg.role === "assistant" ? "justify-start" : "justify-end"
                }`}
              >
                <div
                  className={`rounded-2xl px-4 py-2 max-w-[80%] ${
                    msg.role === "assistant"
                      ? "bg-white dark:bg-neutral-900 border border-neutral-200 dark:border-neutral-800"
                      : "bg-neutral-900 dark:bg-white text-white dark:text-neutral-900"
                  }`}
                >
                  <div className="whitespace-pre-wrap break-words">{msg.content}</div>
                  {msg.citations && msg.citations.length > 0 && (
                    <div className="mt-2 pt-2 border-t border-neutral-200 dark:border-neutral-800 space-y-1">
                      {msg.citations.map((cite, j) => (
                        <div key={`${cite.uri}:${j}`} className="text-xs text-neutral-500 break-words">
                          <a
                            href={cite.uri}
                            target="_blank"
                            rel="noreferrer"
                            className="underline break-words"
                          >
                            [{j + 1}] {cite.uri}
                          </a>
                          {typeof cite.score === "number" && (
                            <> (score: {cite.score.toFixed(3)})</>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
              ))}
            </div>

            {/* Input */}
            <div className="sticky bottom-4 mt-4">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void ask();
              }}
              className="flex gap-2"
            >
              <input
                type="text"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder="Ask a question..."
                className="flex-1 rounded-xl border border-neutral-300 dark:border-neutral-700 bg-white/70 dark:bg-neutral-900 px-4 py-2 text-sm outline-none focus:ring-2 focus:ring-neutral-800/20 dark:focus:ring-white/20"
              />
              <button
                type="submit"
                disabled={asking || !input.trim()}
                className="inline-flex items-center justify-center gap-2 rounded-xl px-4 py-2 text-sm font-medium border border-neutral-300 dark:border-neutral-700 bg-neutral-900 text-white dark:bg-white dark:text-neutral-900 hover:opacity-90 disabled:opacity-50"
                aria-busy={asking}
              >
                {asking ? "Thinking..." : "Ask"}
              </button>
            </form>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
}