import { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import type { FormEvent } from 'react';
import { api, askStream } from './api';
import type { AIStatus, Answer, DocumentInfo, Question, Source } from './api';
import './style.css';

type Turn = { question: string; result: Answer };
type Chat = { id: string; title: string; turns: Turn[] };
const TOKEN_KEY = 'knowledge-workspace';
const errorText = (error: unknown) => error instanceof Error ? error.message : 'Something went wrong.';
const freshChat = (): Chat => ({ id: crypto.randomUUID(), title: 'New conversation', turns: [] });
const historyKey = (token: string) => 'knowledge-chats:' + token;

function readChats(token: string): Chat[] {
  try {
    const chats = JSON.parse(localStorage.getItem(historyKey(token)) || '[]') as Chat[];
    if (Array.isArray(chats) && chats.length) return chats;
  } catch { /* Start a new conversation if saved data is unreadable. */ }
  return [freshChat()];
}

function Evidence({ sources }: { sources: Source[] }) {
  if (!sources.length) return null;
  return <section className="evidence"><h3>Sources <span>{sources.length}</span></h3>
    {sources.map(source => <details key={source.number}><summary>
      <b>[{source.number}]</b> {source.filename}{source.page !== null && ' · page ' + source.page}
    </summary><p>{source.text}</p></details>)}</section>;
}

function Result({ answer }: { answer: Answer }) {
  return <div className="assistant-message">
    <div className="message-label">Knowledge Assistant <span className="tag">{answer.mode === 'generated' ? 'Local AI' : answer.mode === 'unverified' ? 'Unverified AI answer' : answer.mode === 'no_match' ? 'No match' : 'Source excerpts'}</span></div>
    <div className="answer-text">{answer.answer}</div>
    {answer.warning && <p className="notice">{answer.warning}</p>}
    {answer.context_truncated && <p className="notice">Only part of this document was included in the context.</p>}
    <Evidence sources={answer.sources}/>
    <div className="meta">{answer.retrieval} retrieval · {answer.latency_ms} ms</div>
  </div>;
}

function Workspace({ token, onToken, theme, onTheme }: {
  token: string; onToken: (token: string) => void; theme: string; onTheme: () => void;
}) {
  const [chats, setChats] = useState(() => readChats(token));
  const [active, setActive] = useState(chats[0].id);
  const [docs, setDocs] = useState<DocumentInfo[]>([]);
  const [health, setHealth] = useState<AIStatus | null>(null);
  const [database, setDatabase] = useState('');
  const [selected, setSelected] = useState('');
  const [scope, setScope] = useState<Question['scope']>('auto');
  const [generate, setGenerate] = useState(true);
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const [draft, setDraft] = useState('');
  const [pendingQuestion, setPendingQuestion] = useState('');
  const [draftSources, setDraftSources] = useState<Source[]>([]);
  const [otherToken, setOtherToken] = useState('');
  const [showSetup, setShowSetup] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const current = chats.find(chat => chat.id === active) || chats[0];

  useEffect(() => {
    try { localStorage.setItem(historyKey(token), JSON.stringify(chats)); }
    catch { setStatus('Browser storage is full; chat history may not be saved.'); }
  }, [chats, token]);
  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'instant' });
  }, [current.turns, draft, pendingQuestion]);

  async function refreshDocs() {
    const next = await api<DocumentInfo[]>('/documents', token);
    setDocs(next);
    setSelected(id => next.some(doc => doc.id === id) ? id : next.length === 1 ? next[0].id : '');
  }

  async function refreshHealth() {
    const info = await api<{ ai: AIStatus; database: string }>('/health');
    setHealth(info.ai);
    setDatabase(info.database);
    setGenerate(info.ai.chat_ready);
  }

  useEffect(() => {
    void Promise.all([refreshDocs(), refreshHealth()]).catch(error => setError(errorText(error)));
  }, [token]);

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError(''); setStatus('');
    try { await action(); } catch (error) { setError(errorText(error)); }
    finally { setBusy(false); }
  }

  function newChat() {
    if (busy) return;
    const chat = freshChat();
    setChats(items => [chat, ...items].slice(0, 30));
    setActive(chat.id);
    setQuestion('');
  }

  function clearChats() {
    if (!confirm('Delete all saved conversations for this workspace from this browser?')) return;
    const chat = freshChat(); setChats([chat]); setActive(chat.id);
  }

  async function upload(event: FormEvent) {
    event.preventDefault();
    const file = inputRef.current?.files?.[0];
    if (!file) return;
    if (file.size > 10 * 1024 * 1024) { setError('File exceeds 10 MiB.'); return; }
    await run(async () => {
      const form = new FormData(); form.append('file', file);
      setStatus('Indexing document…');
      const result = await api<{ id: string; chunks: number; semantic: boolean }>('/documents', token, { method: 'POST', body: form });
      await refreshDocs(); setSelected(result.id);
      if (inputRef.current) inputRef.current.value = '';
      setStatus(result.chunks + ' passages indexed' + (result.semantic ? ' with embeddings.' : '.'));
    });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const text = question.trim();
    if (!text || busy) return;
    if (scope === 'document' && !selected && docs.length !== 1) { setError('Select a document to analyze.'); return; }
    await run(async () => {
      setPendingQuestion(text); setDraft(''); setDraftSources([]);
      const chatId = current.id;
      try {
        const result = await askStream(token, {
          question: text, generate, scope, document_id: selected || null,
          history: current.turns.slice(-4).map(turn => turn.question),
        }, event => {
          if (event.type === 'delta') setDraft(value => value + event.text);
          if (event.type === 'sources') setDraftSources(event.sources);
        });
        setChats(items => items.map(chat => chat.id === chatId ? {
          ...chat, title: chat.turns.length ? chat.title : text.slice(0, 60),
          turns: [...chat.turns, { question: text, result }].slice(-30),
        } : chat));
        setQuestion('');
      } finally { setPendingQuestion(''); setDraft(''); setDraftSources([]); }
    });
  }

  async function connect(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      const value = otherToken.trim();
      await api('/documents', value);
      onToken(value);
    });
  }

  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><div className="logo">K</div><div><strong>Knowledge Assistant</strong><small>Local document intelligence</small></div></div>
      <button className="primary full" disabled={busy} onClick={newChat}>+ New conversation</button>
      <div className="section-title">Conversations <button className="text-button" disabled={busy} onClick={clearChats}>Clear</button></div>
      <nav className="chats" aria-label="Conversations">{chats.map(chat =>
        <button key={chat.id} disabled={busy} className={'chat-link ' + (chat.id === active ? 'active' : '')} onClick={() => setActive(chat.id)}>{chat.title}</button>)}</nav>
      <div className="section-title">Documents <span>{docs.length}</span></div>
      <form className="upload" onSubmit={upload}><input aria-label="Upload document" ref={inputRef} type="file" accept=".pdf,.docx,.txt,.md" required disabled={busy}/><button disabled={busy} type="submit">Index file</button></form>
      <p className="muted small">PDF, DOCX, TXT, MD · 10 MiB max</p>
      <div className="documents">
        {docs.length === 0 && <p className="muted small">No indexed documents.</p>}
        {docs.map(doc => <div key={doc.id} className={'document ' + (selected === doc.id ? 'chosen' : '')}>
          <button className="document-select" disabled={busy} onClick={() => setSelected(selected === doc.id ? '' : doc.id)}>{doc.filename}<small>{doc.chunks} passages · {doc.embedded_chunks} embedded</small></button>
          <div className="doc-actions">
            <button disabled={busy || !health?.embedding_ready} title="Generate embeddings for existing text" onClick={() => run(async () => { setStatus('Generating embeddings…'); await api('/documents/' + doc.id + '/reindex', token, {method: 'POST'}); await refreshDocs(); setStatus('Embeddings updated.'); })}>Reindex</button>
            <button disabled={busy} className="danger" onClick={() => { if (!confirm('Remove this document and clear this workspace’s saved conversations in this browser?')) return; void run(async () => { await api('/documents/' + doc.id, token, {method: 'DELETE'}); const chat = freshChat(); setChats([chat]); setActive(chat.id); await refreshDocs(); }); }}>Remove</button>
          </div>
        </div>)}
      </div>
      <details className="workspace"><summary>Workspace access</summary><p className="muted small">Keep your token private. Chat history stays in this browser.</p>
        <button disabled={busy} onClick={() => run(async () => { await navigator.clipboard.writeText(token); setStatus('Workspace token copied.'); })}>Copy token</button>
        <form onSubmit={connect}><input aria-label="Workspace token" type="password" placeholder="Existing token" value={otherToken} onChange={event => setOtherToken(event.target.value)} required disabled={busy}/><button disabled={busy}>Connect</button></form>
        <button disabled={busy} onClick={() => { if (confirm('Save your current token before creating another workspace.')) void run(async () => onToken((await api<{token: string}>('/workspaces', '', {method: 'POST'})).token)); }}>New workspace</button>
      </details>
      <div className="sidebar-footer"><button disabled={busy} onClick={onTheme}>{theme === 'dark' ? 'Light theme' : 'Dark theme'}</button><span>v0.3 · {database || 'local'}</span></div>
    </aside>
    <main className="main">
      <header className="top"><div><strong>{current.title}</strong><small>{selected ? docs.find(doc => doc.id === selected)?.filename : 'All indexed documents'}</small></div>
        <div className="health"><button className={'status-pill ' + (health?.chat_ready ? 'ready' : '')} onClick={() => setShowSetup(value => !value)}>{health?.chat_ready ? '● Local AI ready' : '○ Keyword mode'}</button><button disabled={busy} onClick={() => run(refreshHealth)}>Refresh</button></div>
      </header>
      {(showSetup || (health && !health.chat_ready)) && <section className="setup">
        <div><strong>Local AI setup</strong><p>{health?.message || 'Check the Ollama connection.'}</p><small>Chat: {health?.chat_model || '—'} · Embeddings: {health?.embedding_model || '—'}</small></div>
        <p>Install <a href="https://ollama.com/download" target="_blank" rel="noreferrer">Ollama</a>, then run:</p>
        <pre>ollama pull {health?.chat_model || 'qwen2.5:3b'}{'\n'}ollama pull {health?.embedding_model || 'nomic-embed-text'}</pre>
        <p>Start Ollama, click Refresh, and reindex previously uploaded documents. No restart is required in automatic mode.</p>
      </section>}
      <div ref={scrollRef} className="chat-scroll">
        {!current.turns.length && !pendingQuestion && <section className="welcome"><div className="welcome-mark">K</div><h1>What would you like to know?</h1><p>Search your documents, summarize their contents, or ask for recommendations supported by the evidence.</p>
          <div className="suggestions">{['Summarize this document.', 'What are the key points?', 'Based on my CV, what jobs could I apply for?'].map(text =>
            <button disabled={busy} key={text} onClick={() => {setQuestion(text); setScope('document');}}>{text}</button>)}</div></section>}
        {current.turns.map((turn, index) => <div className="turn" key={index}><div className="user-message">{turn.question}</div><Result answer={turn.result}/></div>)}
        {pendingQuestion && <div className="turn"><div className="user-message">{pendingQuestion}</div><div className="assistant-message"><div className="message-label">{draft ? 'Generating · citations pending' : 'Retrieving evidence…'}</div><div className="answer-text">{draft || 'Working on your question…'}</div><Evidence sources={draftSources}/></div></div>}
      </div>
      <div className="composer">
        {error && <p className="error" role="alert">{error}</p>}{status && <p className="notice" role="status">{status}</p>}
        <form onSubmit={submit}>
          <div className="options"><label>Document <select value={selected} disabled={busy} onChange={event => setSelected(event.target.value)}><option value="">All documents</option>{docs.map(doc => <option key={doc.id} value={doc.id}>{doc.filename}</option>)}</select></label>
            <label>Mode <select value={scope} disabled={busy} onChange={event => setScope(event.target.value as Question['scope'])}><option value="auto">Automatic</option><option value="search">Search passages</option><option value="document">Analyze document</option></select></label>
            <label className="check"><input type="checkbox" checked={generate && !!health?.chat_ready} disabled={busy || !health?.chat_ready} onChange={event => setGenerate(event.target.checked)}/> Local AI</label></div>
          <div className="input-row"><textarea aria-label="Question" rows={2} maxLength={1000} value={question} onChange={event => setQuestion(event.target.value)} placeholder="Ask a question about your documents…" required disabled={busy}/><button className="primary send" type="submit" disabled={busy || !question.trim()}>{busy ? 'Working…' : 'Send'}</button></div>
        </form>
        <p className="small muted center">Check the cited passages. Model output can be inaccurate.</p>
      </div>
    </main>
  </div>;
}

function App() {
  const [token, setToken] = useState(localStorage.getItem(TOKEN_KEY) || '');
  const [theme, setTheme] = useState(localStorage.getItem('knowledge-theme') || 'light');
  const [error, setError] = useState('');
  const [starting, setStarting] = useState(!token);
  function saveToken(value: string) { localStorage.setItem(TOKEN_KEY, value); setToken(value); }
  async function start() {
    setStarting(true); setError('');
    try { saveToken((await api<{token: string}>('/workspaces', '', {method: 'POST'})).token); }
    catch (error) { setError(errorText(error)); }
    finally { setStarting(false); }
  }
  useEffect(() => { if (!token) void start(); }, []);
  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem('knowledge-theme', theme); }, [theme]);
  if (!token) return <div className="startup"><h1>Knowledge Assistant</h1><p>{error || 'Connecting to the local server…'}</p><button disabled={starting} onClick={start}>Retry</button></div>;
  return <Workspace key={token} token={token} onToken={saveToken} theme={theme} onTheme={() => setTheme(value => value === 'dark' ? 'light' : 'dark')}/>;
}

createRoot(document.getElementById('root')!).render(<App/>);
