/**
 * @license
 * SPDX-License-Identifier: Apache-2.0
 */

import { useMemo, useState } from 'react';
import { Check, Copy, Download, FileCode, FileText, Folder, ShieldCheck } from 'lucide-react';

import workflowRaw from '../.github/workflows/shorts-pipeline.yml?raw';
import setupEnginesRaw from '../scripts/setup_engines.sh?raw';
import pipelinePyRaw from '../scripts/pipeline.py?raw';
import requirementsRaw from '../requirements.txt?raw';
import gitignoreRaw from '../.gitignore?raw';
import readmeRaw from '../README.md?raw';

interface RepoFile {
  path: string;
  label: string;
  language: string;
  role: string;
  content: string;
}

type ViewTab = 'files' | 'metadata' | 'secrets' | 'engines';

const REPO_FILES: RepoFile[] = [
  {
    path: '.github/workflows/shorts-pipeline.yml',
    label: 'shorts-pipeline.yml',
    language: 'YAML',
    role: 'Scheduled 6h + manual workflow_dispatch runner with concurrency guard and cleanup.',
    content: workflowRaw,
  },
  {
    path: 'scripts/setup_engines.sh',
    label: 'setup_engines.sh',
    language: 'Bash',
    role: 'Shallow-clones 13 upstream engines into .engines/ and installs headless Chromium.',
    content: setupEnginesRaw,
  },
  {
    path: 'scripts/pipeline.py',
    label: 'pipeline.py',
    language: 'Python',
    role: 'Drive queue fetch, parallel Chromium render, -14 LUFS mux, QA gate, YouTube upload.',
    content: pipelinePyRaw,
  },
  {
    path: 'requirements.txt',
    label: 'requirements.txt',
    language: 'Text',
    role: 'Python packages for Drive v3, OAuth, Playwright, NumPy, and Pillow.',
    content: requirementsRaw,
  },
  {
    path: '.gitignore',
    label: '.gitignore',
    language: 'Text',
    role: 'Blocks temporary work/, .engines/, rendered media, and credential files.',
    content: gitignoreRaw,
  },
  {
    path: 'README.md',
    label: 'README.md',
    language: 'Markdown',
    role: 'Generic setup reference for secrets, metadata schema, and manual test runs.',
    content: readmeRaw,
  },
];

const REQUIRED_SECRETS = [
  { name: 'YT_CLIENT_ID', scope: 'YouTube & Drive OAuth', note: 'Google Cloud OAuth 2.0 client identifier (required).' },
  { name: 'YT_CLIENT_SECRET', scope: 'YouTube & Drive OAuth', note: 'Google Cloud OAuth 2.0 client secret (required).' },
  { name: 'YT_REFRESH_TOKEN', scope: 'YouTube & Drive OAuth', note: 'Refresh token with YouTube upload and Drive scope (required).' },
  { name: 'GDRIVE_QUEUE_FOLDER_ID', scope: 'Google Drive', note: 'Folder polled for oldest pending job subfolder (required).' },
  { name: 'GDRIVE_DONE_FOLDER_ID', scope: 'Google Drive', note: 'Destination after upload with receipt.json (required).' },
  { name: 'GDRIVE_FAILED_FOLDER_ID', scope: 'Google Drive', note: 'Destination on error with sanitized error.txt (required).' },
  { name: 'GDRIVE_SERVICE_ACCOUNT_JSON', scope: 'Google Drive (Optional)', note: 'Fallback service account JSON key kept in memory only.' },
];

const UPSTREAM_ENGINES = [
  { name: 'anidoodle', url: 'https://github.com/alexgreensh/anidoodle' },
  { name: 'pixelfx', url: 'https://github.com/patch-gg/pixelfx' },
  { name: 'lemo-opuscar', url: 'https://github.com/lemomo-ai/lemo-opuscar' },
  { name: 'shader-skills', url: 'https://github.com/gokayfem/shader-skills' },
  { name: 'huashu-art-motion', url: 'https://github.com/alchaincyf/huashu-art-motion' },
  { name: 'video-shotcraft', url: 'https://github.com/Vincentwei1021/video-shotcraft' },
  { name: 'hyperframes', url: 'https://github.com/heygen-com/hyperframes' },
  { name: 'hyperframes-community-skills', url: 'https://github.com/heygen-com/hyperframes-community-skills' },
  { name: 'Motion-graphics-skill', url: 'https://github.com/mattypark/Motion-graphics-skill' },
  { name: 'motion-video-skill', url: 'https://github.com/bestagentkits/motion-video-skill' },
  { name: 'bang-motion', url: 'https://github.com/bangtutorial/bang-motion' },
  { name: 'claude-animation-skills', url: 'https://github.com/artemnovitckii/claude-animation-skills' },
  { name: 'code-animation-skill', url: 'https://github.com/krisuuu2/code-animation-skill' },
];

const INITIAL_METADATA_DRAFT = {
  title: 'Sample short title',
  description: 'Short description text.',
  tags: 'animation, motion, shorts',
  privacyStatus: 'private',
  engine: 'hyperframes',
  fps: '30',
  duration: '30',
  width: '1080',
  height: '1920',
  motionBlur: false,
  shutterAngle: '180',
  subframes: '4',
};

function triggerDownload(filename: string, content: string, mime = 'text/plain;charset=utf-8') {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

export default function App() {
  const [activeTab, setActiveTab] = useState<ViewTab>('files');
  const [selectedPath, setSelectedPath] = useState<string>(REPO_FILES[0].path);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [draft, setDraft] = useState(INITIAL_METADATA_DRAFT);

  const selectedFile = useMemo(
    () => REPO_FILES.find((f) => f.path === selectedPath) ?? REPO_FILES[0],
    [selectedPath]
  );

  const lineCount = useMemo(() => selectedFile.content.split('\n').length, [selectedFile]);
  const byteSize = useMemo(() => new Blob([selectedFile.content]).size, [selectedFile]);

  const metadataEval = useMemo(() => {
    const errors: string[] = [];
    const title = draft.title.trim();
    const width = Number(draft.width);
    const height = Number(draft.height);
    const fps = Number(draft.fps);
    const durationRaw = draft.duration.trim();
    const duration = durationRaw === '' ? null : Number(durationRaw);
    const subframes = draft.motionBlur ? Math.max(1, Math.min(8, Number(draft.subframes) || 4)) : 1;
    const shutterAngle = draft.motionBlur ? Math.max(0, Math.min(360, Number(draft.shutterAngle) || 180)) : 0;

    if (!title) errors.push('title is required.');
    if (title.length > 100) errors.push('title exceeds 100 characters.');
    if (draft.description.length > 5000) errors.push('description exceeds 5000 characters.');
    if (width !== 1080 || height !== 1920) errors.push('width and height must be exactly 1080 x 1920.');
    if (!Number.isFinite(fps) || fps < 1 || fps > 60) errors.push('fps must be between 1 and 60.');
    if (duration !== null && (!Number.isFinite(duration) || duration < 0.5 || duration > 180)) {
      errors.push('duration must be between 0.5 and 180 seconds, or empty to match master audio.');
    }

    const parsedTags = draft.tags
      .split(',')
      .map((t) => t.trim())
      .filter(Boolean);

    const payload: Record<string, unknown> = {
      title: title.slice(0, 100),
      description: draft.description.trim().slice(0, 5000),
      tags: parsedTags,
      privacyStatus: draft.privacyStatus,
      engine: draft.engine.trim() || 'playwright',
      fps: Number.isFinite(fps) ? fps : 30,
      ...(duration !== null && Number.isFinite(duration) ? { duration } : {}),
      width: Number.isFinite(width) ? width : 1080,
      height: Number.isFinite(height) ? height : 1920,
      motionBlur: draft.motionBlur,
      shutterAngle,
      subframes,
    };

    return {
      valid: errors.length === 0,
      errors,
      json: JSON.stringify(payload, null, 2),
    };
  }, [draft]);

  const handleCopy = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => {
        setCopiedKey((current) => (current === key ? null : current));
      }, 1600);
    } catch {
      // Clipboard API may be blocked in restricted contexts
    }
  };

  const handlePrimaryAction = () => {
    if (activeTab === 'metadata') {
      triggerDownload('metadata.json', metadataEval.json, 'application/json;charset=utf-8');
      return;
    }
    triggerDownload(selectedFile.label, selectedFile.content);
  };

  return (
    <div className="min-h-screen bg-white text-slate-900 flex flex-col">
      {/* Three-zone Top Bar */}
      <header className="border-b border-slate-200 bg-white sticky top-0 z-20">
        <div className="max-w-[1280px] mx-auto px-6 h-16 flex items-center justify-between gap-8">
          <a
            href="#top"
            onClick={(e) => {
              e.preventDefault();
              setActiveTab('files');
            }}
            className="text-base font-semibold tracking-tight text-slate-900 whitespace-nowrap shrink-0"
          >
            Shorts Pipeline
          </a>

          <nav className="flex items-center gap-6 overflow-x-auto" aria-label="Workspace views">
            {(
              [
                ['files', 'Files'],
                ['metadata', 'Metadata'],
                ['secrets', 'Secrets'],
                ['engines', 'Engines'],
              ] as const
            ).map(([id, label]) => {
              const active = activeTab === id;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => setActiveTab(id)}
                  className={`py-5 text-sm font-medium border-b-2 transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
                    active
                      ? 'border-blue-700 text-slate-900'
                      : 'border-transparent text-slate-500 hover:text-slate-900'
                  }`}
                >
                  {label}
                </button>
              );
            })}
          </nav>

          <button
            type="button"
            onClick={handlePrimaryAction}
            className="inline-flex items-center gap-2 px-4 py-2 text-xs font-medium text-white bg-blue-700 hover:bg-blue-800 rounded-md transition-colors whitespace-nowrap shrink-0 cursor-pointer"
          >
            <Download className="w-3.5 h-3.5" aria-hidden="true" />
            {activeTab === 'metadata' ? 'Download JSON' : 'Download File'}
          </button>
        </div>
      </header>

      <main id="top" className="flex-1 max-w-[1280px] w-full mx-auto px-6 py-8">
        {/* Compact Specification Strip */}
        <section className="pb-6 mb-8 border-b border-slate-200 flex flex-col gap-3 md:flex-row md:items-end md:justify-between">
          <div className="space-y-1.5">
            <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
              Google Drive to YouTube Shorts Automation
            </h1>
            <p className="text-sm text-slate-600 max-w-2xl">
              Public-repository GitHub Actions pipeline with strict secret isolation, parallel Chromium frame rendering, loudness normalization, and pre-upload QA checks.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs font-mono text-slate-600">
            <span>1080x1920</span>
            <span aria-hidden="true" className="text-slate-300">·</span>
            <span>30fps H.264</span>
            <span aria-hidden="true" className="text-slate-300">·</span>
            <span>AAC 48kHz -14 LUFS</span>
            <span aria-hidden="true" className="text-slate-300">·</span>
            <span>0 */6 * * *</span>
          </div>
        </section>

        {activeTab === 'files' && (
          <div className="grid grid-cols-1 lg:grid-cols-[280px_minmax(0,1fr)] gap-8 items-start">
            <aside className="border border-slate-200 rounded-md overflow-hidden bg-slate-50/60">
              <div className="px-4 py-3 border-b border-slate-200 flex items-center gap-2 text-xs font-medium text-slate-700">
                <Folder className="w-3.5 h-3.5 text-slate-500" aria-hidden="true" />
                <span>Repository Files</span>
              </div>
              <div className="divide-y divide-slate-200">
                {REPO_FILES.map((file) => {
                  const isActive = file.path === selectedFile.path;
                  return (
                    <button
                      key={file.path}
                      type="button"
                      onClick={() => setSelectedPath(file.path)}
                      className={`w-full text-left px-4 py-3 transition-colors cursor-pointer flex items-start gap-2.5 ${
                        isActive ? 'bg-white text-blue-700' : 'text-slate-700 hover:bg-white/70'
                      }`}
                    >
                      <FileCode className="w-4 h-4 mt-0.5 shrink-0 opacity-75" aria-hidden="true" />
                      <div className="min-w-0">
                        <div className="text-xs font-mono font-medium truncate">{file.path}</div>
                        <div className="text-xs text-slate-500 mt-0.5 line-clamp-1">{file.language}</div>
                      </div>
                    </button>
                  );
                })}
              </div>
            </aside>

            <section className="min-w-0 border border-slate-200 rounded-md overflow-hidden">
              <div className="px-5 py-3.5 border-b border-slate-200 bg-slate-50 flex flex-wrap items-center justify-between gap-4">
                <div className="min-w-0">
                  <h2 className="text-sm font-mono font-medium text-slate-900 truncate">{selectedFile.path}</h2>
                  <p className="text-xs text-slate-500 mt-0.5">
                    {selectedFile.role} · {lineCount.toLocaleString()} lines · {(byteSize / 1024).toFixed(1)} KB
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => handleCopy(selectedFile.path, selectedFile.content)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-300 rounded-md hover:bg-slate-50 transition-colors whitespace-nowrap shrink-0 cursor-pointer"
                >
                  {copiedKey === selectedFile.path ? (
                    <>
                      <Check className="w-3.5 h-3.5 text-emerald-700" aria-hidden="true" />
                      Copied
                    </>
                  ) : (
                    <>
                      <Copy className="w-3.5 h-3.5" aria-hidden="true" />
                      Copy
                    </>
                  )}
                </button>
              </div>
              <pre className="p-5 text-xs leading-relaxed font-mono text-slate-800 bg-white overflow-x-auto max-h-[640px] overflow-y-auto">
                <code>{selectedFile.content}</code>
              </pre>
            </section>
          </div>
        )}

        {activeTab === 'metadata' && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-8 items-start">
            <section className="space-y-5">
              <div>
                <h2 className="text-base font-semibold text-slate-900">Job metadata.json Builder</h2>
                <p className="text-sm text-slate-500 mt-1">
                  Validate fields against the exact checks enforced by <span className="font-mono text-slate-700">scripts/pipeline.py</span> before uploading a job folder.
                </p>
              </div>

              <div className="space-y-4">
                <label className="block space-y-1.5">
                  <span className="text-xs font-medium text-slate-700">Title (max 100 chars)</span>
                  <input
                    type="text"
                    value={draft.title}
                    onChange={(e) => setDraft({ ...draft, title: e.target.value })}
                    className="w-full px-3 py-2 text-sm border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-700/20 focus:border-blue-700"
                  />
                </label>

                <label className="block space-y-1.5">
                  <span className="text-xs font-medium text-slate-700">Description</span>
                  <textarea
                    rows={3}
                    value={draft.description}
                    onChange={(e) => setDraft({ ...draft, description: e.target.value })}
                    className="w-full px-3 py-2 text-sm border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-700/20 focus:border-blue-700"
                  />
                </label>

                <label className="block space-y-1.5">
                  <span className="text-xs font-medium text-slate-700">Tags (comma-separated)</span>
                  <input
                    type="text"
                    value={draft.tags}
                    onChange={(e) => setDraft({ ...draft, tags: e.target.value })}
                    className="w-full px-3 py-2 text-sm border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-700/20 focus:border-blue-700"
                  />
                </label>

                <div className="grid grid-cols-2 gap-4">
                  <label className="block space-y-1.5">
                    <span className="text-xs font-medium text-slate-700">Privacy status</span>
                    <select
                      value={draft.privacyStatus}
                      onChange={(e) => setDraft({ ...draft, privacyStatus: e.target.value })}
                      className="w-full px-3 py-2 text-sm border border-slate-300 rounded-md bg-white focus:outline-none focus:ring-2 focus:ring-blue-700/20 focus:border-blue-700"
                    >
                      <option value="private">private</option>
                      <option value="unlisted">unlisted</option>
                      <option value="public">public</option>
                    </select>
                  </label>

                  <label className="block space-y-1.5">
                    <span className="text-xs font-medium text-slate-700">Engine</span>
                    <select
                      value={draft.engine}
                      onChange={(e) => setDraft({ ...draft, engine: e.target.value })}
                      className="w-full px-3 py-2 text-sm border border-slate-300 rounded-md bg-white focus:outline-none focus:ring-2 focus:ring-blue-700/20 focus:border-blue-700"
                    >
                      <option value="playwright">playwright</option>
                      {UPSTREAM_ENGINES.map((eng) => (
                        <option key={eng.name} value={eng.name}>
                          {eng.name}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
                  <label className="block space-y-1.5">
                    <span className="text-xs font-medium text-slate-700">Width</span>
                    <input
                      type="number"
                      value={draft.width}
                      onChange={(e) => setDraft({ ...draft, width: e.target.value })}
                      className="w-full px-3 py-2 text-sm font-mono border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-700/20 focus:border-blue-700"
                    />
                  </label>
                  <label className="block space-y-1.5">
                    <span className="text-xs font-medium text-slate-700">Height</span>
                    <input
                      type="number"
                      value={draft.height}
                      onChange={(e) => setDraft({ ...draft, height: e.target.value })}
                      className="w-full px-3 py-2 text-sm font-mono border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-700/20 focus:border-blue-700"
                    />
                  </label>
                  <label className="block space-y-1.5">
                    <span className="text-xs font-medium text-slate-700">FPS</span>
                    <input
                      type="number"
                      value={draft.fps}
                      onChange={(e) => setDraft({ ...draft, fps: e.target.value })}
                      className="w-full px-3 py-2 text-sm font-mono border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-700/20 focus:border-blue-700"
                    />
                  </label>
                  <label className="block space-y-1.5">
                    <span className="text-xs font-medium text-slate-700">Duration (s)</span>
                    <input
                      type="text"
                      placeholder="auto"
                      value={draft.duration}
                      onChange={(e) => setDraft({ ...draft, duration: e.target.value })}
                      className="w-full px-3 py-2 text-sm font-mono border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-700/20 focus:border-blue-700"
                    />
                  </label>
                </div>

                <div className="pt-2 border-t border-slate-200 flex flex-wrap items-center gap-6">
                  <label className="inline-flex items-center gap-2 text-sm text-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={draft.motionBlur}
                      onChange={(e) => setDraft({ ...draft, motionBlur: e.target.checked })}
                      className="w-4 h-4 accent-blue-700"
                    />
                    <span>180-degree shutter motion blur</span>
                  </label>
                  {draft.motionBlur && (
                    <div className="flex items-center gap-4">
                      <label className="inline-flex items-center gap-2 text-xs text-slate-600">
                        <span>Shutter</span>
                        <input
                          type="number"
                          min={0}
                          max={360}
                          value={draft.shutterAngle}
                          onChange={(e) => setDraft({ ...draft, shutterAngle: e.target.value })}
                          className="w-16 px-2 py-1 text-xs font-mono border border-slate-300 rounded-md"
                        />
                      </label>
                      <label className="inline-flex items-center gap-2 text-xs text-slate-600">
                        <span>Subframes</span>
                        <input
                          type="number"
                          min={2}
                          max={8}
                          value={draft.subframes}
                          onChange={(e) => setDraft({ ...draft, subframes: e.target.value })}
                          className="w-14 px-2 py-1 text-xs font-mono border border-slate-300 rounded-md"
                        />
                      </label>
                    </div>
                  )}
                </div>
              </div>
            </section>

            <section className="border border-slate-200 rounded-md overflow-hidden">
              <div className="px-5 py-3.5 border-b border-slate-200 bg-slate-50 flex items-center justify-between gap-4">
                <div className="flex items-center gap-2 text-sm font-medium text-slate-900">
                  <FileText className="w-4 h-4 text-slate-500" aria-hidden="true" />
                  <span className="font-mono">metadata.json</span>
                  <span className="text-slate-300" aria-hidden="true">·</span>
                  <span className={metadataEval.valid ? 'text-xs text-emerald-700' : 'text-xs text-red-700'}>
                    {metadataEval.valid ? 'Valid schema' : `${metadataEval.errors.length} issue(s)`}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => handleCopy('metadata', metadataEval.json)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-300 rounded-md hover:bg-slate-50 transition-colors whitespace-nowrap shrink-0 cursor-pointer"
                >
                  {copiedKey === 'metadata' ? (
                    <>
                      <Check className="w-3.5 h-3.5 text-emerald-700" aria-hidden="true" />
                      Copied
                    </>
                  ) : (
                    <>
                      <Copy className="w-3.5 h-3.5" aria-hidden="true" />
                      Copy JSON
                    </>
                  )}
                </button>
              </div>
              {!metadataEval.valid && (
                <div className="px-5 py-3 bg-red-50 border-b border-red-200 text-xs text-red-800 space-y-1">
                  {metadataEval.errors.map((err) => (
                    <div key={err}>{err}</div>
                  ))}
                </div>
              )}
              <pre className="p-5 text-xs leading-relaxed font-mono text-slate-800 bg-white overflow-x-auto">
                <code>{metadataEval.json}</code>
              </pre>
            </section>
          </div>
        )}

        {activeTab === 'secrets' && (
          <section className="space-y-6">
            <div>
              <h2 className="text-base font-semibold text-slate-900">GitHub Actions Secrets</h2>
              <p className="text-sm text-slate-500 mt-1">
                Configure 6 required encrypted secrets under Settings, Secrets and variables, Actions. Google Drive uses the same OAuth credentials by default; <span className="font-mono text-slate-700">GDRIVE_SERVICE_ACCOUNT_JSON</span> is optional.
              </p>
            </div>

            <div className="border border-slate-200 rounded-md overflow-hidden overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="bg-slate-50 border-b border-slate-200 text-xs font-medium text-slate-600">
                    <th className="py-3 px-4">Secret name</th>
                    <th className="py-3 px-4">Service</th>
                    <th className="py-3 px-4">Purpose</th>
                    <th className="py-3 px-4 text-right">Copy</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 text-sm">
                  {REQUIRED_SECRETS.map((item) => (
                    <tr key={item.name} className="hover:bg-slate-50/70">
                      <td className="py-3 px-4 font-mono text-xs font-medium text-slate-900 whitespace-nowrap">
                        {item.name}
                      </td>
                      <td className="py-3 px-4 text-xs text-slate-600 whitespace-nowrap">{item.scope}</td>
                      <td className="py-3 px-4 text-xs text-slate-600">{item.note}</td>
                      <td className="py-3 px-4 text-right">
                        <button
                          type="button"
                          onClick={() => handleCopy(item.name, item.name)}
                          className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-medium text-slate-700 border border-slate-300 rounded-md hover:bg-white transition-colors whitespace-nowrap shrink-0 cursor-pointer"
                        >
                          {copiedKey === item.name ? (
                            <>
                              <Check className="w-3 h-3 text-emerald-700" aria-hidden="true" />
                              Copied
                            </>
                          ) : (
                            <>
                              <Copy className="w-3 h-3" aria-hidden="true" />
                              Name
                            </>
                          )}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="pt-2 flex items-start gap-2.5 text-xs text-slate-600">
              <ShieldCheck className="w-4 h-4 text-slate-500 shrink-0 mt-0.5" aria-hidden="true" />
              <p>
                Rendered MP4s and source assets are never uploaded as workflow artifacts. Temporary files under <span className="font-mono text-slate-800">work/</span> are deleted in an <span className="font-mono text-slate-800">if: always()</span> cleanup step.
              </p>
            </div>
          </section>
        )}

        {activeTab === 'engines' && (
          <section className="space-y-6">
            <div>
              <h2 className="text-base font-semibold text-slate-900">Upstream Rendering Engines</h2>
              <p className="text-sm text-slate-500 mt-1">
                Shallow-cloned into <span className="font-mono text-slate-700">.engines/</span> by <span className="font-mono text-slate-700">scripts/setup_engines.sh</span> and cached between workflow runs. Not committed to the repository.
              </p>
            </div>

            <div className="border border-slate-200 rounded-md overflow-hidden overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="bg-slate-50 border-b border-slate-200 text-xs font-medium text-slate-600">
                    <th className="py-3 px-4">#</th>
                    <th className="py-3 px-4">Directory</th>
                    <th className="py-3 px-4">Upstream URL</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 text-sm">
                  {UPSTREAM_ENGINES.map((engine, index) => (
                    <tr key={engine.url} className="hover:bg-slate-50/70">
                      <td className="py-2.5 px-4 font-mono text-xs text-slate-500">{index + 1}</td>
                      <td className="py-2.5 px-4 font-mono text-xs font-medium text-slate-900 whitespace-nowrap">
                        .engines/{engine.name}
                      </td>
                      <td className="py-2.5 px-4 font-mono text-xs text-slate-600">{engine.url}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
