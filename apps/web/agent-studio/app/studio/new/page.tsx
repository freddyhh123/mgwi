'use client';

import React, { useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../components/nav';
import { Section, Label, Input, Textarea, Button } from '../../components/ui';
import { Tooltip } from '../../components/tooltip';
import { apiFetch } from '../../lib/api';
import { uploadDocument as uploadDocumentApi, approveDocuments as approveDocumentsApi } from '../../lib/agents';

// Types

type Uploaded = { name: string; sha: string };
type Step = 'configure' | 'upload' | 'approve';

export default function CreateAgentPage() {
  const router = useRouter();
  const fileInput = useRef<HTMLInputElement>(null);

  // Form state
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [model, setModel] = useState('mistral:7b-instruct');
  const [attitude, setAttitude] = useState(0);
  const [citationMode, setCitationMode] = useState<'strict' | 'required' | 'relaxed'>('strict');
  const [formErrors, setFormErrors] = useState<Record<string, string>>({});
  const hasFormErrors = Object.values(formErrors).some(Boolean);

  // Advanced settings
  const [topK, setTopK] = useState(6);
  const [minScore, setMinScore] = useState(0.25);
  const [maxCtx, setMaxCtx] = useState(16000);

  // Wizard
  const [step, setStep] = useState<Step>('configure');

  // Agent + files
  const [agentId, setAgentId] = useState<string | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [uploaded, setUploaded] = useState<Uploaded[]>([]);

  // UI feedback
  const [progress, setProgress] = useState<string | null>(null);
  const [lastLog, setLastLog] = useState<string | null>(null);

  const toneFromAttitude = (a: number) => (a > 40 ? 'enthusiastic' : a < -40 ? 'terse' : 'neutral');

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

  // Handlers
  const onPickFiles = (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files || []);
    const pdfs = picked.filter((f) => f.type === 'application/pdf' || f.name.toLowerCase().endsWith('.pdf'));
    setFiles((prev) => [...prev, ...pdfs]);
  };
  const removeFile = (name: string) => setFiles((prev) => prev.filter((f) => f.name !== name));

  const nextFromConfigure = async () => {
    // validate
    const errors: Record<string, string> = {};
    if (!name.trim()) errors.name = 'Name is required';
    if (!description.trim()) errors.description = 'Description is required';
    setFormErrors(errors);
    if (Object.values(errors).some(Boolean)) return;

    // create agent with provided settings
    setProgress('Creating agent...');
    const res = await apiFetch('/agents/', { method: 'POST', body: JSON.stringify(buildSettings()) });
    const id = (res as any)?.id as string | undefined;
    if (!id) {
      setProgress('Failed to create agent.');
      return;
    }
    setAgentId(id);
    setProgress(null);
    setStep('upload');
  };

  const doUpload = async () => {
    if (!agentId) return;
    if (files.length === 0) return;
    setProgress(`Uploading ${files.length} file(s)...`);
    const ups: Uploaded[] = [];
    for (const file of files) {
      try {
        const { sha } = await uploadDocumentApi(agentId, file);
        ups.push({ name: file.name, sha });
      } catch (e: any) {
        lastLog !== file.name && setLastLog(`Error uploading ${file.name}`);
      }
    }
    setUploaded((prev) => [...prev, ...ups]);
    setFiles([]);
    setProgress(ups.length > 0 ? 'Upload complete.' : 'No files were uploaded.');
    setStep('approve');
  };

  const approveAndFinish = async () => {
    if (!agentId) return;
    if (uploaded.length === 0) {
      // still persist settings just in case
      router.push(`/models/${agentId}`);
      return;
    }
    setProgress('Approving files...');
    await approveDocumentsApi(agentId, uploaded.map((u) => u.sha));
    setProgress('Starting indexing...');
    await apiFetch(`/agents/${agentId}/process`, { method: 'POST' });
    router.push(`/models/${agentId}`);
  };

  return (
    <div className="min-h-screen bg-gradient-to-b from-neutral-50 to-neutral-100 dark:from-neutral-950 dark:to-neutral-900 text-neutral-900 dark:text-neutral-100">
      <Nav />
      <main className="max-w-6xl mx-auto px-4 py-8">
        <div className="mb-8">
          <h1 className="text-2xl font-semibold tracking-tight">Create Model</h1>
          <ol className="flex gap-4 text-sm text-neutral-500 mb-2">
            <li className={step === 'configure' ? 'font-bold text-blue-600' : ''}>1. Configure</li>
            <li className={step === 'upload' ? 'font-bold text-blue-600' : 'text-neutral-300'}>2. Upload</li>
            <li className={step === 'approve' ? 'font-bold text-blue-600' : 'text-neutral-300'}>3. Approve</li>
          </ol>
        </div>

        {/* Step: Configure */}
        {step === 'configure' && (
          <Section title="1) Model Settings" subtitle="Configure your AI model's behavior and capabilities">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div>
                <div className="flex items-center gap-2 mb-1">
                  <Label>Name</Label>
                  <Tooltip tip="A descriptive name for your AI model">
                    <span className="text-neutral-500">ⓘ</span>
                  </Tooltip>
                </div>
                <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g., Research Assistant" required />
                {formErrors.name && <p className="text-red-500 text-xs mt-1">{formErrors.name}</p>}
              </div>

              <div>
                <div className="flex items-center gap-2 mb-1">
                  <Label>AI Engine</Label>
                  <Tooltip tip="Choose the AI model that will power your assistant.">
                    <span className="text-neutral-500">ⓘ</span>
                  </Tooltip>
                </div>
                <select value={model} onChange={(e) => setModel(e.target.value)} className="w-full rounded-xl border border-neutral-300 dark:border-neutral-700 bg-white/70 dark:bg-neutral-800 px-3 py-2 text-sm">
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
                <Textarea rows={2} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="e.g., Analyzes research papers and provides insights with citations" required />
                {formErrors.description && <p className="text-red-500 text-xs mt-1">{formErrors.description}</p>}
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
                  <input type="range" min={-100} max={100} value={attitude} onChange={(e) => setAttitude(parseInt(e.target.value))} className="w-full" />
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
                      <input type="radio" checked={citationMode === m} onChange={() => setCitationMode(m)} />
                      {m.charAt(0).toUpperCase() + m.slice(1)}
                    </label>
                  ))}
                </div>
              </div>

              <div className="md:col-span-2 border-t border-neutral-200 dark:border-neutral-800 pt-4 mt-4">
                <details className="text-sm">
                  <summary className="font-medium mb-4 cursor-pointer">Advanced Settings</summary>
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pl-4">
                    <div>
                      <div className="flex items-center gap-2 mb-1">
                        <Label>Sources to Consider</Label>
                        <Tooltip tip="How many relevant document sections should be used for each response.">
                          <span className="text-neutral-500">ⓘ</span>
                        </Tooltip>
                      </div>
                      <Input type="number" min={1} max={8} value={topK} onChange={(e) => setTopK(parseInt(e.target.value))} />
                    </div>
                    <div>
                      <div className="flex items-center gap-2 mb-1">
                        <Label>Relevance Threshold</Label>
                        <Tooltip tip="How closely a source must match the question (0-1). Higher = stricter">
                          <span className="text-neutral-500">ⓘ</span>
                        </Tooltip>
                      </div>
                      <Input type="number" step={0.05} min={0} max={1} value={minScore} onChange={(e) => setMinScore(parseFloat(e.target.value))} />
                    </div>
                    <div>
                      <div className="flex items-center gap-2 mb-1">
                        <Label>Context Length</Label>
                        <Tooltip tip="Maximum characters from sources to include">
                          <span className="text-neutral-500">ⓘ</span>
                        </Tooltip>
                      </div>
                      <Input type="number" min={1000} max={16000} value={maxCtx} onChange={(e) => setMaxCtx(parseInt(e.target.value))} />
                    </div>
                  </div>
                </details>
              </div>
            </div>

            <div className="flex justify-end mt-4">
              <Button onClick={nextFromConfigure} disabled={hasFormErrors || !name.trim() || !description.trim()}>
                Next: Upload Files
              </Button>
            </div>
          </Section>
        )}

        {/* Step: Upload */}
        {step === 'upload' && (
          <Section title="2) Add Training Materials" subtitle="Upload PDF documents that your AI will learn from">
            <div
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                const dropped = Array.from(e.dataTransfer.files || []);
                const pdfs = dropped.filter((f) => f.type === 'application/pdf' || f.name.toLowerCase().endsWith('.pdf'));
                setFiles((prev) => [...prev, ...pdfs]);
              }}
              className="rounded-2xl border-2 border-dashed border-neutral-300 dark:border-neutral-700 p-8 text-center"
            >
              <p className="text-sm text-neutral-500 mb-3">Drag & drop PDFs here</p>
              <input ref={fileInput} type="file" accept="application/pdf" multiple onChange={onPickFiles} className="hidden" id="filepick" />
              <label htmlFor="filepick">
                <span className="cursor-pointer inline-flex items-center rounded-xl border border-neutral-300 dark:border-neutral-700 px-4 py-2 text-sm bg-white/70 dark:bg-neutral-900">
                  Choose Files
                </span>
              </label>
            </div>

            {files.length > 0 && (
              <div className="mt-4 space-y-2">
                <div className="text-xs text-neutral-500">Selected: {files.length} file(s)</div>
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
                        <tr key={f.name} className="border-t border-neutral-100 dark:border-neutral-800">
                          <td className="p-2 truncate max-w-[32ch]" title={f.name}>{f.name}</td>
                          <td className="p-2 text-neutral-500">{(f.size / 1024 / 1024).toFixed(2)} MB</td>
                          <td className="p-2 text-right">
                            <button onClick={() => removeFile(f.name)} className="px-3 py-1 text-sm border border-neutral-300 dark:border-neutral-700 rounded-lg hover:bg-white/50 dark:hover:bg-neutral-800/50">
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
              <Button onClick={doUpload} disabled={files.length === 0}>Upload & Normalize</Button>
            </div>
            {(progress || lastLog) && (
              <div className="mt-4 p-4 rounded-lg bg-neutral-50 dark:bg-neutral-900/50 text-sm text-neutral-600 dark:text-neutral-400">{progress || lastLog}</div>
            )}
          </Section>
        )}

        {/* Step: Approve */}
        {step === 'approve' && (
          <Section title="3) Review Materials" subtitle="Approve and start indexing">
            {uploaded.length === 0 ? (
              <p className="text-sm text-neutral-500">No uploaded files. You can go back and add some.</p>
            ) : (
              <div className="max-h-48 overflow-auto rounded-xl border border-neutral-200 dark:border-neutral-800">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="bg-neutral-50 dark:bg-neutral-900/60 text-neutral-500">
                      <th className="text-left p-2">Document Name</th>
                    </tr>
                  </thead>
                  <tbody>
                    {uploaded.map((f) => (
                      <tr key={f.sha} className="border-t border-neutral-100 dark:border-neutral-800">
                        <td className="p-2 truncate max-w-[40ch]" title={f.name}>{f.name}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            <div className="flex justify-end mt-4">
              <Button onClick={approveAndFinish} disabled={uploaded.length === 0}>Approve & Create</Button>
            </div>
          </Section>
        )}
      </main>
    </div>
  );
}