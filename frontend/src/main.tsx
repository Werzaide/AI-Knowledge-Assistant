import { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import type { FormEvent } from 'react';
import { api, askStream } from './api';
import type { AIStatus, Answer, DocumentInfo, Question, Source } from './api';
import './style.css';

type Turn = { question: string; result: Answer };
type Chat = { id: string; title: string; turns: Turn[]; revision: number; updated_at?: number };
type ChatSummary = Omit<Chat, 'turns'>;
const TOKEN_KEY = 'knowledge-workspace';
type Session = { username: string; workspace: string; expires_at: number };
const errorText = (error: unknown) => error instanceof Error ? error.message : 'Something went wrong.';
const freshChat = (): Chat => ({ id: crypto.randomUUID(), title: 'New conversation', turns: [], revision: 0 });
const historyKey = (token: string) => 'knowledge-chats:' + token;

function readChats(token: string): Chat[] {
  try {
    const chats = JSON.parse(sessionStorage.getItem(historyKey(token)) || '[]') as Chat[];
    if (Array.isArray(chats) && chats.length) return chats.filter(chat => chat && typeof chat.id === 'string' && Array.isArray(chat.turns)).map(chat => ({...chat, revision: chat.revision || 0}));
  } catch { /* Start a new conversation if saved data is unreadable. */ }
  return [];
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

function Workspace({ session, onLogout, theme, onTheme }: {
  session: Session; onLogout: () => void; theme: string; onTheme: () => void;
}) {
  const token = session.workspace;
  const [legacyImport, setLegacyImport] = useState(localStorage.getItem(TOKEN_KEY) || '');
  const [current, setCurrent] = useState<Chat>(freshChat);
  const [chats, setChats] = useState<ChatSummary[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(true);
  const [unsaved, setUnsaved] = useState(false);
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
  const [showSetup, setShowSetup] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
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

  async function fetchHistory() {
    const next = await api<ChatSummary[]>('/conversations', token);
    setChats(next);
    return next;
  }

  async function saveChat(chat: Chat) {
    const saved = await api<Chat>('/conversations/' + chat.id, token, {
      method: 'PUT', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({title: chat.title, turns: chat.turns, revision: chat.revision}),
    });
    setCurrent(saved);
    setUnsaved(false);
    setChats(items => {
      const summary = {id: saved.id, title: saved.title, revision: saved.revision, updated_at: saved.updated_at};
      return [summary, ...items.filter(item => item.id !== saved.id)];
    });
  }

  async function loadHistory() {
    setLoadingHistory(true);
    try {
      let next = await fetchHistory();
      const old = readChats(token).filter(chat => chat.turns.length);
      const remaining: Chat[] = [];
      for (const chat of old) {
        if (next.some(item => item.id === chat.id)) continue;
        try {
          await api('/conversations/' + chat.id, token, {
            method: 'PUT', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({title: chat.title, turns: chat.turns, revision: 0}),
          });
        } catch { remaining.push(chat); }
      }
      if (remaining.length) {
        sessionStorage.setItem(historyKey(token), JSON.stringify(remaining));
        setStatus('Some older conversations could not be imported. Their browser copy remains.');
      } else {
        sessionStorage.removeItem(historyKey(token));
      }
      if (old.length) next = await fetchHistory();
      if (next.length) setCurrent(await api<Chat>('/conversations/' + next[0].id, token));
      else setCurrent(freshChat());
    } catch (error) { setError(errorText(error)); }
    finally { setLoadingHistory(false); }
  }

  useEffect(() => {
    void Promise.all([refreshDocs(), refreshHealth()]).catch(error => setError(errorText(error)));
    void loadHistory();
  }, [token]);

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError(''); setStatus('');
    try { await action(); } catch (error) { setError(errorText(error)); }
    finally { setBusy(false); }
  }

  function canLeave() {
    return !unsaved || confirm('This conversation has unsaved changes. Discard them?');
  }

  function newChat() {
    if (busy || loadingHistory || !canLeave()) return;
    setCurrent(freshChat());
    setUnsaved(false);
    setQuestion('');
    setError('');
  }

  async function openChat(id: string) {
    if (busy || loadingHistory || id === current.id || !canLeave()) return;
    await run(async () => {
      setCurrent(await api<Chat>('/conversations/' + id, token));
      setUnsaved(false);
      setQuestion('');
    });
  }

  async function deleteChat(id: string) {
    if (!confirm('Permanently delete this conversation from your account?')) return;
    await run(async () => {
      await api('/conversations/' + id, token, {method: 'DELETE'});
      const next = await fetchHistory();
      if (current.id === id) {
        setCurrent(next.length ? await api<Chat>('/conversations/' + next[0].id, token) : freshChat());
        setUnsaved(false);
        setQuestion('');
      }
    });
  }

  async function clearChats() {
    if (!confirm('Permanently delete all conversations from your account?')) return;
    await run(async () => {
      await api('/conversations', token, {method: 'DELETE'});
      sessionStorage.removeItem(historyKey(token));
      setChats([]);
      setCurrent(freshChat());
      setUnsaved(false);
      setQuestion('');
    });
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
    if (!text || busy || loadingHistory || unsaved) return;
    if (scope === 'document' && !selected && docs.length !== 1) { setError('Select a document to analyze.'); return; }
    await run(async () => {
      setPendingQuestion(text); setDraft(''); setDraftSources([]);
      try {
        const result = await askStream(token, {
          question: text, generate, scope, document_id: selected || null,
          history: current.turns.slice(-4).map(turn => turn.question),
        }, event => {
          if (event.type === 'delta') setDraft(value => value + event.text);
          if (event.type === 'sources') setDraftSources(event.sources);
        });
        const next = {...current, title: current.turns.length ? current.title : text.slice(0, 60),
          turns: [...current.turns, {question: text, result}].slice(-30)};
        setCurrent(next);
        setUnsaved(true);
        setQuestion('');
        await saveChat(next);
      } finally { setPendingQuestion(''); setDraft(''); setDraftSources([]); }
    });
  }

  async function importWorkspace(event: FormEvent) {
    event.preventDefault();
    const value = legacyImport.trim();
    if (!value) return;
    await run(async () => {
      const result = await api<{documents: number}>('/auth/import-workspace', token, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({legacy_token: value}),
      });
      if (localStorage.getItem(TOKEN_KEY) === value) localStorage.removeItem(TOKEN_KEY);
      setLegacyImport('');
      await refreshDocs();
      setStatus(result.documents + ' documents imported into your account.');
    });
  }

  async function signOut(all_sessions: boolean) {
    if (!canLeave()) return;
    await run(async () => {
      await api('/auth/logout', token, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({all_sessions})});
      onLogout();
    });
  }

  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><div className="logo">K</div><div><strong>Knowledge Assistant</strong><small>Local document intelligence</small></div></div>
      <button className="primary full" disabled={busy || loadingHistory} onClick={newChat}>+ New conversation</button>
      <div className="section-title">Conversations <button className="text-button" disabled={busy || loadingHistory} onClick={clearChats}>Clear</button></div>
      <nav className="chats" aria-label="Conversations">
        {loadingHistory && <p className="muted small">Loading conversations…</p>}
        {!loadingHistory && !chats.length && <p className="muted small">No saved conversations.</p>}
        {chats.map(chat => <div className="chat-item" key={chat.id}>
          <button disabled={busy || loadingHistory} className={'chat-link ' + (chat.id === current.id ? 'active' : '')} onClick={() => void openChat(chat.id)}>{chat.title}</button>
          <button className="chat-delete" disabled={busy || loadingHistory} aria-label={'Delete ' + chat.title} title="Delete conversation" onClick={() => void deleteChat(chat.id)}>×</button>
        </div>)}
      </nav>
      <div className="section-title">Documents <span>{docs.length}</span></div>
      <form className="upload" onSubmit={upload}><input aria-label="Upload document" ref={inputRef} type="file" accept=".pdf,.docx,.txt,.md" required disabled={busy}/><button disabled={busy} type="submit">Index file</button></form>
      <p className="muted small">PDF, DOCX, TXT, MD · 10 MiB max</p>
      <div className="documents">
        {docs.length === 0 && <p className="muted small">No indexed documents.</p>}
        {docs.map(doc => <div key={doc.id} className={'document ' + (selected === doc.id ? 'chosen' : '')}>
          <button className="document-select" disabled={busy} onClick={() => setSelected(selected === doc.id ? '' : doc.id)}>{doc.filename}<small>{doc.chunks} passages · {doc.embedded_chunks} embedded</small></button>
          <div className="doc-actions">
            <button disabled={busy || !health?.embedding_ready} title="Generate embeddings for existing text" onClick={() => run(async () => { setStatus('Generating embeddings…'); await api('/documents/' + doc.id + '/reindex', token, {method: 'POST'}); await refreshDocs(); setStatus('Embeddings updated.'); })}>Reindex</button>
            <button disabled={busy} className="danger" onClick={() => { if (!confirm('Remove this document? Saved conversations may still contain excerpts. Delete those conversations separately if needed.')) return; void run(async () => { await api('/documents/' + doc.id, token, {method: 'DELETE'}); await refreshDocs(); }); }}>Remove</button>
          </div>
        </div>)}
      </div>
      <details className="workspace"><summary>Account · {session.username}</summary>
        <p className="muted small">Conversations are saved privately to your account.</p>
        <form onSubmit={importWorkspace}>
          <input type="password" aria-label="Previous workspace token" placeholder="Previous workspace token" value={legacyImport} onChange={event => setLegacyImport(event.target.value)} autoComplete="off" maxLength={128} required disabled={busy}/>
          <button type="submit" disabled={busy || !legacyImport.trim()}>Import previous workspace</button>
        </form>
        <button disabled={busy} onClick={() => void signOut(false)}>Sign out</button>
        <button disabled={busy} onClick={() => { if (confirm('Sign out all devices?')) void signOut(true); }}>Sign out all devices</button>
      </details>
      <div className="sidebar-footer"><button disabled={busy} onClick={onTheme}>{theme === 'dark' ? 'Light theme' : 'Dark theme'}</button><span>v0.5 · {database || 'local'}</span></div>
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
        {unsaved && <p className="notice">Conversation not saved. <button disabled={busy} onClick={() => void run(() => saveChat(current))}>Retry save</button> or start a new conversation.</p>}
        <form onSubmit={submit}>
          <div className="options"><label>Document <select value={selected} disabled={busy} onChange={event => setSelected(event.target.value)}><option value="">All documents</option>{docs.map(doc => <option key={doc.id} value={doc.id}>{doc.filename}</option>)}</select></label>
            <label>Mode <select value={scope} disabled={busy} onChange={event => setScope(event.target.value as Question['scope'])}><option value="auto">Automatic</option><option value="search">Search passages</option><option value="document">Analyze document</option></select></label>
            <label className="check"><input type="checkbox" checked={generate && !!health?.chat_ready} disabled={busy || !health?.chat_ready} onChange={event => setGenerate(event.target.checked)}/> Local AI</label></div>
          <div className="input-row"><textarea aria-label="Question" rows={2} maxLength={1000} value={question} onChange={event => setQuestion(event.target.value)} placeholder="Ask a question about your documents…" required disabled={busy}/><button className="primary send" type="submit" disabled={busy || loadingHistory || unsaved || !question.trim()}>{busy ? 'Working…' : 'Send'}</button></div>
        </form>
        <p className="small muted center">Check the cited passages. Model output can be inaccurate.</p>
      </div>
    </main>
  </div>;
}

function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [theme, setTheme] = useState(localStorage.getItem('knowledge-theme') || 'light');
  const [legacy, setLegacy] = useState(localStorage.getItem(TOKEN_KEY) || '');
  const [registering, setRegistering] = useState(!!legacy);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [checking, setChecking] = useState(true);
  const [remember, setRemember] = useState(true);

  function clearSession() {
    Object.keys(sessionStorage).filter(key => key.startsWith('knowledge-chats:')).forEach(key => sessionStorage.removeItem(key));
    sessionStorage.removeItem('knowledge-session');
    setSession(null);
    setPassword('');
  }

  useEffect(() => {
    // Older versions used a tab-local bearer. Require one sign-in to upgrade.
    sessionStorage.removeItem('knowledge-session');
    void api<Session>('/auth/me')
      .then(setSession)
      .catch(() => clearSession())
      .finally(() => setChecking(false));
  }, []);
  useEffect(() => {
    if (!session) return;
    let timeout: number | undefined;
    const expired = () => { clearSession(); setError('Your session expired or was revoked. Sign in again.'); };
    const checkExpiry = () => {
      if (timeout !== undefined) window.clearTimeout(timeout);
      const remaining = session.expires_at * 1000 - Date.now();
      if (remaining <= 0) { expired(); return; }
      // Browser timers use signed 32-bit delays; 30 days exceeds that limit.
      timeout = window.setTimeout(checkExpiry, Math.min(remaining, 2_147_483_647));
    };
    checkExpiry();
    window.addEventListener('knowledge-session-expired', expired);
    window.addEventListener('focus', checkExpiry);
    return () => {
      if (timeout !== undefined) window.clearTimeout(timeout);
      window.removeEventListener('knowledge-session-expired', expired);
      window.removeEventListener('focus', checkExpiry);
    };
  }, [session]);
  useEffect(() => { document.documentElement.dataset.theme = theme; localStorage.setItem('knowledge-theme', theme); }, [theme]);

  async function authenticate(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError('');
    try {
      const claiming = registering && legacy.trim();
      const next = await api<Session>(registering ? '/auth/register' : '/auth/login', '', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({username, password, browser_session: true, remember_me: remember, ...(claiming ? {legacy_token: legacy.trim()} : {})}),
      });
      if (claiming) {
        const old = localStorage.getItem(historyKey(legacy.trim()));
        if (old) { try { sessionStorage.setItem(historyKey(next.workspace), old); } catch { /* old history remains available locally */ } }
        if (localStorage.getItem(TOKEN_KEY) === legacy.trim()) localStorage.removeItem(TOKEN_KEY);
        if (!old || sessionStorage.getItem(historyKey(next.workspace)) === old) localStorage.removeItem(historyKey(legacy.trim()));
        setLegacy('');
      }
      setSession(next); setPassword('');
    } catch (error) { setError(errorText(error)); }
    finally { setBusy(false); }
  }

  if (checking) return <div className="startup"><h1>Knowledge Assistant</h1><p>Checking session…</p></div>;
  if (!session) return <div className="startup"><div className="auth-card">
    <div className="brand"><div className="logo">K</div><div><strong>Knowledge Assistant</strong><small>Local document intelligence</small></div></div>
    <h1>{registering ? 'Create your account' : 'Sign in'}</h1>
    <p className="muted">{registering ? 'Create a private document workspace.' : 'Access your documents securely.'}</p>
    <form className="auth-form" onSubmit={authenticate}>
      <label>Username<input value={username} onChange={event => setUsername(event.target.value)} autoComplete="username" minLength={3} maxLength={32} required disabled={busy}/></label>
      <label>Password<input type="password" value={password} onChange={event => setPassword(event.target.value)} autoComplete={registering ? 'new-password' : 'current-password'} minLength={registering ? 12 : 1} maxLength={128} required disabled={busy}/></label>
      {registering && <><p className="small muted">Use at least 12 characters. Usernames are case-insensitive.</p>
      <details open={!!legacy}><summary>Import an existing workspace (optional)</summary>
        <label>Previous workspace token<input type="password" value={legacy} onChange={event => setLegacy(event.target.value)} maxLength={128} autoComplete="off" disabled={busy}/></label>
        <p className="small muted">Your previous token is detected automatically in this browser. Import keeps your documents and invalidates the old token.</p>
      </details></>}
      <label className="remember-me" htmlFor="remember-me"><input id="remember-me" type="checkbox" checked={remember} onChange={event => setRemember(event.target.checked)} disabled={busy}/><span>Remember me for 30 days</span></label>
      {error && <p className="error" role="alert">{error}</p>}
      <button className="primary full" disabled={busy} type="submit">{busy ? 'Working…' : registering ? 'Create account' : 'Sign in'}</button>
    </form>
    <button className="text-button" disabled={busy} onClick={() => { setRegistering(value => !value); setError(''); setPassword(''); }}>{registering ? 'Already have an account? Sign in' : 'Create an account'}</button>
  </div></div>;
  return <Workspace key={session.workspace} session={session} onLogout={clearSession} theme={theme} onTheme={() => setTheme(value => value === 'dark' ? 'light' : 'dark')}/>;
}

createRoot(document.getElementById('root')!).render(<App/>);
