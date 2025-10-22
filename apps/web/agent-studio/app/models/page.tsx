"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Agent, AgentStatus, apiFetch } from "../lib/api";
import { deleteAgent } from "../lib/agents";
import Nav from "../components/nav";

function AgentCard({ agent, status, onDelete }: { agent: Agent; status?: AgentStatus; onDelete?: (id: string) => void }) {
  const router = useRouter();
  return (
    <Link
      href={`/models/${agent.id}`}
      className="block p-6 rounded-2xl border border-neutral-200 dark:border-neutral-800 hover:border-neutral-300 dark:hover:border-neutral-700"
    >
      <div className="flex justify-between items-start">
        <div>
          <h3 className="font-medium">{agent.name}</h3>
          <p className="text-sm text-neutral-500 mt-1">{agent.model_name}</p>
        </div>
        {status && (
          <div className="text-right text-sm">
            <div>{status.indexed} docs indexed</div>
            <div className="text-neutral-500">{status.pending} pending</div>
          </div>
        )}
      </div>
      <div className="mt-4 text-sm text-neutral-600 dark:text-neutral-400">
        <div>top_k: {agent.top_k}</div>
        <div>min_score: {agent.min_score}</div>
      </div>
      <div className="mt-4 flex gap-2 justify-end">
        <button
          onClick={(e) => {
            e.stopPropagation();
            e.preventDefault();
            router.push(`/studio/${agent.id}/edit`);
          }}
          className="px-3 py-1 text-sm border border-neutral-300 dark:border-neutral-700 rounded-lg hover:bg-white/50 dark:hover:bg-neutral-800/50"
        >
          Edit
        </button>
        <button
          onClick={(e) => {
            e.stopPropagation();
            e.preventDefault();
            router.push(`/models/${agent.id}`);
          }}
          className="px-3 py-1 text-sm border border-neutral-300 dark:border-neutral-700 rounded-lg hover:bg-white/50 dark:hover:bg-neutral-800/50"
        >
          Chat
        </button>
        <button
          onClick={async (e) => {
            e.stopPropagation();
            e.preventDefault();
            if (!confirm('Delete this model and its corpus? This cannot be undone.')) return;
            try {
              await deleteAgent(agent.id);
              if (onDelete) onDelete(agent.id);
            } catch (err) {
              console.error(err);
              alert('Failed to delete model');
            }
          }}
          className="px-3 py-1 text-sm border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-950 text-red-600 dark:text-red-400 rounded-lg"
        >
          Delete
        </button>
      </div>
    </Link>
  );
}

export default function ModelsPage() {
  const [agents, setAgents] = useState<Agent[]>([]);
  const [statuses, setStatuses] = useState<Record<string, AgentStatus>>({});
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    async function load() {
      try {
        // Get all agents
        const list = await apiFetch("/agents");
        setAgents(list);

        // Get status for each
        const stats: Record<string, AgentStatus> = {};
        for (const a of list) {
          const s = await apiFetch(`/agents/${a.id}/status`);
          stats[a.id] = s;
        }
        setStatuses(stats);
      } catch (e) {
        console.error(e);
      } finally {
        setLoading(false);
      }
    }
    load();
  }, []);

  return (
    <div className="min-h-screen bg-gradient-to-b from-neutral-50 to-neutral-100 dark:from-neutral-950 dark:to-neutral-900 text-neutral-900 dark:text-neutral-100">
      <Nav />
      <main className="max-w-6xl mx-auto px-4 py-8">
        <div className="flex justify-between items-center mb-8">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">Models</h1>
            <p className="text-sm text-neutral-500">Select a model to chat or manage its corpus</p>
          </div>
          <Link
            href="/studio/new"
            className="inline-flex items-center justify-center gap-2 rounded-xl px-4 py-2 text-sm font-medium border border-neutral-300 dark:border-neutral-700 bg-neutral-900 text-white dark:bg-white dark:text-neutral-900 hover:opacity-90"
          >
            Create New
          </Link>
        </div>

        {loading ? (
          <div className="text-center py-12 text-neutral-500">Loading...</div>
        ) : agents.length === 0 ? (
          <div className="text-center py-12 text-neutral-500">
            <p>No models created yet.</p>
            <Link href="/studio/new" className="text-sm hover:underline">
              Create your first model
            </Link>
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {agents.map((agent) => (
              <AgentCard
                key={agent.id}
                agent={agent}
                status={statuses[agent.id]}
                onDelete={(id) => setAgents((prev) => prev.filter((a) => a.id !== id))}
              />
            ))}
          </div>
        )}
      </main>
    </div>
  );
}