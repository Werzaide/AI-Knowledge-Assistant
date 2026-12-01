"use strict";
const byId = (id) => document.getElementById(id);
let token = localStorage.getItem('knowledge-workspace') || '';
let busy = false;
const show = (id, message) => { byId(id).textContent = message; };
const message = (error) => error instanceof Error ? error.message : 'Request failed.';
async function request(path, options = {}) {
    const headers = new Headers(options.headers);
    if (token)
        headers.set('Authorization', `Bearer ${token}`);
    const response = await fetch('/api' + path, { ...options, headers });
    if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(typeof body.detail === 'string' ? body.detail : `Request failed (${response.status}).`);
    }
    return response.status === 204 ? undefined : await response.json();
}
function saveToken(value) { token = value; localStorage.setItem('knowledge-workspace', token); }
function lock(value) {
    busy = value;
    document.querySelectorAll('main button').forEach(button => button.disabled = value);
}
async function refresh() {
    const docs = await request('/documents');
    const list = byId('documents');
    list.replaceChildren();
    if (!docs.length) {
        const item = document.createElement('li');
        item.textContent = 'No documents yet.';
        list.append(item);
    }
    for (const doc of docs) {
        const item = document.createElement('li');
        const name = document.createElement('span');
        name.textContent = `${doc.filename} · ${doc.chunks} passages`;
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.textContent = 'Remove';
        remove.disabled = busy;
        remove.addEventListener('click', async () => {
            if (busy || !confirm(`Remove ${doc.filename} from this workspace?`))
                return;
            lock(true);
            try {
                await request(`/documents/${encodeURIComponent(doc.id)}`, { method: 'DELETE' });
                byId('result').hidden = true;
                await refresh();
            }
            catch (error) {
                show('upload-status', message(error));
            }
            finally {
                lock(false);
            }
        });
        item.append(name, remove);
        list.append(item);
    }
}
async function newWorkspace() {
    const result = await request('/workspaces', { method: 'POST' });
    saveToken(result.token);
    byId('result').hidden = true;
    await refresh();
}
byId('upload-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    if (busy)
        return;
    const input = byId('file');
    const file = input.files?.[0];
    if (!file)
        return;
    if (file.size > 10 * 1024 * 1024) {
        show('upload-status', 'File exceeds 10 MiB.');
        return;
    }
    const form = new FormData();
    form.append('file', file);
    lock(true);
    show('upload-status', 'Indexing document…');
    try {
        const result = await request('/documents', { method: 'POST', body: form });
        show('upload-status', `${result.chunks} passages indexed (${result.semantic ? 'keyword + semantic' : 'keyword'}).`);
        input.value = '';
        await refresh();
    }
    catch (error) {
        show('upload-status', message(error));
    }
    finally {
        lock(false);
    }
});
byId('ask-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    if (busy)
        return;
    lock(true);
    byId('result').hidden = true;
    show('ask-status', 'Searching documents…');
    try {
        const answer = await request('/ask', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ question: byId('question').value, generate: byId('generate').checked }) });
        show('answer', answer.answer);
        show('mode', answer.mode === 'generated' ? 'AI generated' : answer.mode === 'unverified' ? 'Unverified AI answer' : answer.mode === 'no_match' ? 'No match' : 'Retrieved excerpts');
        const sources = byId('sources');
        sources.replaceChildren();
        for (const source of answer.sources) {
            const details = document.createElement('details');
            details.className = 'source';
            const summary = document.createElement('summary');
            summary.textContent = `[${source.number}] ${source.filename}${source.page ? ` · page ${source.page}` : ''}`;
            const text = document.createElement('p');
            text.textContent = source.text;
            details.append(summary, text);
            sources.append(details);
        }
        show('metrics', `${answer.retrieval} retrieval · ${answer.latency_ms} ms · ${answer.sources.length} passages`);
        byId('result').hidden = false;
        show('ask-status', '');
    }
    catch (error) {
        show('ask-status', message(error));
    }
    finally {
        lock(false);
    }
});
byId('copy-token').addEventListener('click', async () => { try {
    await navigator.clipboard.writeText(token);
    show('workspace-status', 'Token copied. Keep it private.');
}
catch {
    show('workspace-status', 'Clipboard unavailable.');
} });
byId('connect-form').addEventListener('submit', async (event) => { event.preventDefault(); if (busy)
    return; const input = byId('token'); const old = token; lock(true); try {
    token = input.value.trim();
    await refresh();
    saveToken(token);
    input.value = '';
    byId('result').hidden = true;
    show('workspace-status', 'Connected.');
}
catch (error) {
    token = old;
    show('workspace-status', message(error));
}
finally {
    lock(false);
} });
byId('new-workspace').addEventListener('click', async () => { if (busy || !confirm('Save your current token before switching workspaces. Create a new one?'))
    return; lock(true); try {
    await newWorkspace();
    show('workspace-status', 'New workspace created.');
}
catch (error) {
    show('workspace-status', message(error));
}
finally {
    lock(false);
} });
async function start() { lock(true); try {
    const health = await request('/health');
    show('connection', health.ollama_enabled ? 'Local AI enabled' : 'Keyword mode');
    const checkbox = byId('generate');
    checkbox.checked = health.ollama_enabled;
    checkbox.disabled = !health.ollama_enabled;
    if (token) {
        try {
            await refresh();
        }
        catch {
            await newWorkspace();
        }
    }
    else
        await newWorkspace();
}
catch (error) {
    show('connection', 'Offline');
    show('upload-status', message(error));
}
finally {
    lock(false);
} }
void start();
