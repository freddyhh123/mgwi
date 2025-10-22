'use client';

import React, { useRef, useState, useEffect, useCallback } from 'react';
import { useParams } from 'next/navigation';
import Nav from '../../../components/nav';
import { Section, Label, Input, Textarea, Button } from '../../../components/ui';
import { Tooltip } from '../../../components/tooltip';
import { apiFetch } from '../../../lib/api';
import {
  getAgentSettings,
  updateAgent as updateAgentApi,
  uploadDocument as uploadDocumentApi,
  downloadDocument as downloadDocumentApi,
  approveDocuments as approveDocumentsApi,
  formatDocumentSize,
  type AgentDocument,
  type AgentSettings,
} from '../../../lib/agents';

type AgentDoc = {
  name: string;
  sha: string;
  status: AgentDocument['status']; // 'raw' | 'pending' | 'approved' | 'indexed'
  metadata?: AgentDocument['metadata'];
};

export default function EditAgentPage() {
  const params = useParams();
  const agentId = (params?.id as string) || '';
  const fileInput = useRef<HTMLInputElement>(null);

  // Settings
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [model, setModel] = useState('mistral:7b-instruct');
  const [attitude, setAttitude] = useState(0);
  const [citationMode, setCitationMode] =
    useState<'strict' | 'required' | 'relaxed'>('strict');
  const [topK, setTopK] = useState(6);
  const [minScore, setMinScore] = useState(0.25);
  const [maxCtx, setMaxCtx] = useState(16000);

  // Docs + files
  const [docs, setDocs] = useState<AgentDoc[]>([]);
  const [files, setFiles] = useState<File[]>([]);

  // UI
  const [progress, setProgress] = useState<string | null>(null);
  const [lastLog, setLastLog] = useState<string | null>(null);

  const toneFromAttitude = (a: number) =>
    (a > 40 ? 'enthusiastic' : a < -40 ? 'terse' : 'neutral');

  const buildSettings = () => ({
    name,
    description,
    model_name: model,
    tone: toneFromAttitude(attitude),
    require_citations: citationMode !== 'relaxed',
    min_score: minScore,
    top_k: topK,
    max_ctx_chars: maxCtx,
  });

  // Prefill (settings + ALL documents)
  useEffect(() => {
    if (!agentId) return;
    const load = async () => {
      try {
        setProgress('Loading agent...');
        const agent: AgentSettings = await getAgentSettings(agentId);
        setName(agent.name || '');
        setDescription(agent.description || '');
        setModel(agent.model_name || 'mistral:7b-instruct');
        setAttitude(
          agent.tone === 'enthusiastic' ? 100 : agent.tone === 'terse' ? -100 : 0
        );
        setCitationMode(agent.require_citations === false ? 'relaxed' : 'strict');
        setTopK(agent.top_k ?? 6);
        setMinScore(agent.min_score ?? 0.25);
        setMaxCtx(agent.max_ctx_chars ?? 16000);

        // NEW: use the new endpoint directly
        const allDocs: AgentDocument[] = await apiFetch(
          `/agents/${agentId}/documents`
        );
        setDocs(
          (allDocs || []).map((d) => ({
            name: d.title || d.path || d.sha,
            sha: d.sha,
            status: d.status,
            metadata: d.metadata,
          }))
        );
        setProgress(null);
      } catch (e) {
        console.error(e);
        setProgress('Failed to load agent for editing.');
      }
    };
    load();
  }, [agentId]);

  // Handlers
  const onPickFiles = (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files || []);
    const pdfs = picked.filter(
      (f) => f.type === 'application/pdf' || f.name.toLowerCase().endsWith('.pdf')
    );
    setFiles((prev) => [...prev, ...pdfs]);
  };
  const removeSelectedFile = (name: string) =>
    setFiles((prev) => prev.filter((f) => f.name !== name));

  const handleDownload = useCallback(
    async (sha: string, name: string, status: AgentDoc['status']) => {
      if (!agentId) return;
      try {
        // Preferred util
        const { url } = await downloadDocumentApi(agentId, sha);
        if (!url) throw new Error('No download URL returned');
        const link = document.createElement('a');
        link.href = url;
        link.download = name;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
      } catch {
        // Fallback to raw endpoint (respect ?pending for raw/pending files)
        try {
          const pendingFlag =
            status === 'raw' || status === 'pending' ? '?pending=true' : '';
          const res = await apiFetch(
            `/agents/${agentId}/download/${sha}${pendingFlag}`
          );
          if (!res?.url) throw new Error('No download URL returned');
          const link = document.createElement('a');
          link.href = res.url;
          link.download = name;
          document.body.appendChild(link);
          link.click();
          document.body.removeChild(link);
        } catch (inner: any) {
          alert(`Failed to download: ${inner?.message || inner}`);
        }
      }
    },
    [agentId]
  );

  const handleUpload = async () => {
    if (!agentId || files.length === 0) return;
    setProgress(`Uploading ${files.length} file(s)...`);
    try {
      const added: AgentDoc[] = [];
      for (const file of files) {
        const { sha } = await uploadDocumentApi(agentId, file);
        added.push({ name: file.name, sha, status: 'pending' });
      }
      setDocs((prev) => [...prev, ...added]);
      setFiles([]);
      setProgress(`${added.length} file(s) uploaded. Pending approval.`);
    } catch (e) {
      console.error(e);
      setProgress('Upload failed.');
    }
  };

  // NEW: Single delete via DELETE /agents/{agent_id}/documents/{sha}
  const handleRemoveDoc = async (sha: string) => {
    if (!agentId) return;
    try {
      setProgress('Removing document...');
      const res = await apiFetch(`/agents/${agentId}/documents/${sha}`, {
        method: 'DELETE',
      });
      if (res?.deleted > 0) {
        setDocs((prev) => prev.filter((d) => d.sha !== sha));
        setProgress('Document removed.');
      } else {
        setProgress('Document not found (already removed).');
      }
    } catch (e) {
      console.error(e);
      setProgress('Failed to remove document.');
    }
  };

  // NEW: Batch delete via POST /agents/{agent_id}/remove  { shas }
  const handleRemovePending = async () => {
    if (!agentId) return;
    const shas = docs
      .filter((d) => d.status === 'pending' || d.status === 'raw')
      .map((d) => d.sha);
    if (shas.length === 0) {
      setProgress('No pending documents to remove.');
      return;
    }
    try {
      setProgress('Removing pending documents...');
      const res = await apiFetch(`/agents/${agentId}/remove`, {
        method: 'POST',
        body: JSON.stringify({ shas }),
      });
      if (res?.deleted > 0) {
        setDocs((prev) => prev.filter((d) => !shas.includes(d.sha)));
        setProgress(`Removed ${res.deleted} pending document(s).`);
      } else {
        setProgress('No documents removed.');
      }
    } catch (e) {
      console.error(e);
      setProgress('Failed to remove pending documents.');
    }
  };

  const handleSave = async () => {
    if (!agentId) return;
    try {
      setProgress('Saving changes...');
      await updateAgentApi(agentId, buildSettings());

      const pendingShas = docs
        .filter((d) => d.status === 'pending' || d.status === 'raw')
        .map((d) => d.sha);
      if (pendingShas.length > 0) {
        await approveDocumentsApi(agentId, pendingShas);
        await apiFetch(`/agents/${agentId}/process`, { method: 'POST' });
      }

      setProgress('All changes saved.');
    } catch (e) {
      console.error(e);
      setProgress('Failed to save changes.');
    }
  };

  return (
    <div className="min-h-screen bg-gradient-to-b from-neutral-50 to-neutral-100 dark:from-neutral-950 dark:to-neutral-900 text-neutral-900 dark:text-neutral-100">
      <Nav />
      <main className="max-w-6xl mx-auto px-4 py-8">
        <div className="mb-8">
          <h1 className="text-2xl font-semibold tracking-tight">Edit Model</h1>
        </div>

        <div className="space-y-6">
          {/* Settings */}
          <Section title="Model Settings" subtitle="Configure your AI model's behavior and capabilities">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div>
                <div className="flex items-center gap-2 mb-1">
                  <Label>Name</Label>
                  <Tooltip tip="A descriptive name for your AI model">
                    <span className="text-neutral-500">ⓘ</span>
                  </Tooltip>
                </div>
                <Input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g., Research Assistant"
                  required
                />
              </div>

              <div>
                <div className="flex items-center gap-2 mb-1">
                  <Label>AI Engine</Label>
                  <Tooltip tip="Choose the AI model that will power your assistant.">
                    <span className="text-neutral-500">ⓘ</span>
                  </Tooltip>
                </div>
                <select
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  className="w-full rounded-xl border border-neutral-300 dark:border-neutral-700 bg-white/70 dark:bg-neutral-800 px-3 py-2 text-sm"
                >
                  <option value="mistral:7b-instruct">Mistral (Balanced)</option>
                  <option value="llama3.2:3b-instruct">Llama (Fast)</option>
                </select>
              </div>

              <div className="md:col-span-2">
                <div className="flex items-center gap-2 mb-1">
                  <Label>Purpose</Label>
                  <Tooltip tip="Describe what this AI will help with.">
                    <span className="text-neutral-500">ⓘ</span>
                  </Tooltip>
                </div>
                <Textarea
                  rows={2}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="e.g., Analyzes research papers and provides insights with citations"
                  required
                />
              </div>

              <div>
                <div className="flex items-center gap-2 mb-1">
                  <Label>Communication Style</Label>
                  <Tooltip tip="Adjust how formal or casual the AI should be in its responses">
                    <span className="text-neutral-500">ⓘ</span>
                  </Tooltip>
                </div>
                <div className="flex items-center gap-3">
                  <span className="text-xs text-neutral-500">Formal</span>
                  <input
                    type="range"
                    min={-100}
                    max={100}
                    value={attitude}
                    onChange={(e) => setAttitude(parseInt(e.target.value))}
                    className="w-full"
                  />
                  <span className="text-xs text-neutral-500">Casual</span>
                </div>
              </div>

              <div>
                <div className="flex items-center gap-2 mb-1">
                  <Label>Source References</Label>
                  <Tooltip tip="Strict = every claim cited; Required = major points; Relaxed = optional">
                    <span className="text-neutral-500">ⓘ</span>
                  </Tooltip>
                </div>
                <div className="flex items-center gap-3 mt-1 text-sm">
                  {(['strict', 'required', 'relaxed'] as const).map((m) => (
                    <label key={m} className="inline-flex items-center gap-2">
                      <input
                        type="radio"
                        checked={citationMode === m}
                        onChange={() => setCitationMode(m)}
                      />
                      {m.charAt(0).toUpperCase() + m.slice(1)}
                    </label>
                  ))}
                </div>
              </div>

              <div className="md:col-span-2 border-t border-neutral-200 dark:border-neutral-800 pt-4 mt-4">
                <details className="text-sm">
                  <summary className="font-medium mb-4 cursor-pointer">
                    Advanced Settings
                  </summary>
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pl-4">
                    <div>
                      <div className="flex items-center gap-2 mb-1">
                        <Label>Sources to Consider</Label>
                        <Tooltip tip="How many relevant document sections should be used for each response.">
                          <span className="text-neutral-500">ⓘ</span>
                        </Tooltip>
                      </div>
                      <Input
                        type="number"
                        min={1}
                        max={8}
                        value={topK}
                        onChange={(e) => setTopK(parseInt(e.target.value))}
                      />
                    </div>
                    <div>
                      <div className="flex items-center gap-2 mb-1">
                        <Label>Relevance Threshold</Label>
                        <Tooltip tip="How closely a source must match the question (0-1). Higher = stricter">
                          <span className="text-neutral-500">ⓘ</span>
                        </Tooltip>
                      </div>
                      <Input
                        type="number"
                        step={0.05}
                        min={0}
                        max={1}
                        value={minScore}
                        onChange={(e) => setMinScore(parseFloat(e.target.value))}
                      />
                    </div>
                    <div>
                      <div className="flex items-center gap-2 mb-1">
                        <Label>Context Length</Label>
                        <Tooltip tip="Maximum characters from sources to include">
                          <span className="text-neutral-500">ⓘ</span>
                        </Tooltip>
                      </div>
                      <Input
                        type="number"
                        min={1000}
                        max={16000}
                        value={maxCtx}
                        onChange={(e) => setMaxCtx(parseInt(e.target.value))}
                      />
                    </div>
                  </div>
                </details>
              </div>
            </div>

            <div className="flex justify-end mt-4">
              <Button onClick={handleSave} disabled={!name.trim() || !description.trim()}>
                Save
              </Button>
            </div>
          </Section>

          {/* Upload */}
          <Section
            title="Training Materials"
            subtitle="Manage the documents for this model"
          >
            <div
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                const dropped = Array.from(e.dataTransfer.files || []);
                const pdfs = dropped.filter(
                  (f) =>
                    f.type === 'application/pdf' ||
                    f.name.toLowerCase().endsWith('.pdf')
                );
                setFiles((prev) => [...prev, ...pdfs]);
              }}
              className="rounded-2xl border-2 border-dashed border-neutral-300 dark:border-neutral-700 p-8 text-center"
            >
              <p className="text-sm text-neutral-500 mb-3">
                Drag & drop PDFs here
              </p>
              <input
                ref={fileInput}
                type="file"
                accept="application/pdf"
                multiple
                onChange={onPickFiles}
                className="hidden"
                id="filepick"
              />
              <label htmlFor="filepick">
                <span className="cursor-pointer inline-flex items-center rounded-xl border border-neutral-300 dark:border-neutral-700 px-4 py-2 text-sm bg-white/70 dark:bg-neutral-900">
                  Choose Files
                </span>
              </label>
            </div>

            {files.length > 0 && (
              <div className="mt-4 space-y-2">
                <div className="text-xs text-neutral-500">
                  Selected: {files.length} file(s)
                </div>
                <div className="max-h-48 overflow-auto rounded-xl border border-neutral-200 dark:border-neutral-800">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="bg-neutral-50 dark:bg-neutral-900/60 text-neutral-500">
                        <th className="text-left p-2">Name</th>
                        <th className="text-left p-2">Size</th>
                        <th className="p-2" />
                      </tr>
                    </thead>
                    <tbody>
                      {files.map((f) => (
                        <tr
                          key={f.name}
                          className="border-t border-neutral-100 dark:border-neutral-800"
                        >
                          <td className="p-2 truncate max-w-[32ch]" title={f.name}>
                            {f.name}
                          </td>
                          <td className="p-2 text-neutral-500">
                            {(f.size / 1024 / 1024).toFixed(2)} MB
                          </td>
                          <td className="p-2 text-right">
                            <button
                              onClick={() => removeSelectedFile(f.name)}
                              className="px-3 py-1 text-sm border border-neutral-300 dark:border-neutral-700 rounded-lg hover:bg-white/50 dark:hover:bg-neutral-800/50"
                            >
                              Remove
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            <div className="flex justify-end mt-4">
              <Button onClick={handleUpload} disabled={files.length === 0}>
                Upload
              </Button>
            </div>

            {(progress || lastLog) && (
              <div className="mt-4 p-4 rounded-lg bg-neutral-50 dark:bg-neutral-900/50 text-sm text-neutral-600 dark:text-neutral-400">
                {progress || lastLog}
              </div>
            )}
          </Section>

          {/* Documents table */}
          <Section
            title="Documents"
            subtitle="Download, remove, and review pending uploads"
          >
            <div className="max-h-64 overflow-auto rounded-xl border border-neutral-200 dark:border-neutral-800">
              <table className="w-full text-sm">
                <thead>
                  <tr className="bg-neutral-50 dark:bg-neutral-900/60 text-neutral-500">
                    <th className="text-left p-2">Document</th>
                    <th className="text-left p-2">Status</th>
                    <th className="text-left p-2">Pages</th>
                    <th className="text-left p-2">Size</th>
                    <th className="text-right p-2">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {docs.length === 0 ? (
                    <tr>
                      <td className="p-3 text-neutral-500" colSpan={5}>
                        No documents yet.
                      </td>
                    </tr>
                  ) : (
                    docs.map((d) => (
                      <tr
                        key={d.sha}
                        className="border-t border-neutral-100 dark:border-neutral-800"
                      >
                        <td className="p-2 truncate max-w-[40ch]" title={d.name}>
                          <button
                            className="text-blue-600 underline hover:text-blue-800 dark:text-blue-400 dark:hover:text-blue-300"
                            onClick={() => handleDownload(d.sha, d.name, d.status)}
                            style={{
                              background: 'none',
                              border: 'none',
                              padding: 0,
                              cursor: 'pointer',
                            }}
                          >
                            {d.name}
                          </button>
                        </td>
                        <td className="p-2 text-neutral-500 capitalize">
                          {d.status}
                        </td>
                        <td className="p-2 text-neutral-500">
                          {d.metadata?.pages ?? '—'}
                        </td>
                        <td className="p-2 text-neutral-500">
                          {formatDocumentSize(d.metadata?.chars)}
                        </td>
                        <td className="p-2 text-right">
                          <div className="flex justify-end gap-2">
                            {(d.status === 'pending' || d.status === 'raw') && (
                              <button
                                onClick={() => handleRemoveDoc(d.sha)}
                                className="px-3 py-1 text-sm border border-red-200 dark:border-red-800 hover:bg-red-50 dark:hover:bg-red-950 text-red-600 dark:text-red-400 rounded-lg"
                              >
                                Remove
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            {docs.some((d) => d.status === 'pending' || d.status === 'raw') && (
              <div className="flex justify-end mt-3">
                <button
                  onClick={handleRemovePending}
                  className="px-4 py-2 text-sm border border-red-300 dark:border-red-700 rounded-xl hover:bg-red-50 dark:hover:bg-red-950 text-red-600 dark:text-red-400"
                >
                  Remove all pending
                </button>
              </div>
            )}
          </Section>
        </div>
      </main>
    </div>
  );
}
