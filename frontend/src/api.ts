export type DocumentInfo = { id: string; filename: string; chunks: number; embedded_chunks: number };
export type Source = { number: number; filename: string; page: number | null; text: string };
export type Answer = {
  answer: string;
  sources: Source[];
  mode: 'generated' | 'unverified' | 'extractive' | 'no_match';
  retrieval: string;
  latency_ms: number;
  context_truncated: boolean;
  warning: string | null;
};
export type AIStatus = {
  enabled: boolean;
  reachable: boolean;
  chat_ready: boolean;
  embedding_ready: boolean;
  chat_model: string;
  embedding_model: string;
  message: string;
};
export type Question = {
  question: string;
  generate: boolean;
  scope: 'auto' | 'search' | 'document';
  document_id: string | null;
  history: string[];
};
export type StreamEvent =
  | { type: 'sources'; sources: Source[]; retrieval: string; context_truncated: boolean }
  | { type: 'delta'; text: string }
  | ({ type: 'done' } & Answer);

export async function api<T>(path: string, token = '', options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set('X-Knowledge-Client', 'browser');
  if (token) headers.set('X-Workspace', token);
  const response = await fetch('/api' + path, { ...options, headers, credentials: 'same-origin', cache: 'no-store' });
  if (!response.ok) {
    if (response.status === 401 && token) window.dispatchEvent(new Event('knowledge-session-expired'));
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === 'string' ? body.detail : 'Request failed (' + response.status + ').');
  }
  return response.status === 204 ? undefined as T : await response.json() as T;
}

export async function askStream(token: string, question: Question, onEvent: (event: StreamEvent) => void): Promise<Answer> {
  const response = await fetch('/api/ask/stream', {
    method: 'POST',
    headers: { 'X-Knowledge-Client': 'browser', 'X-Workspace': token, 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    body: JSON.stringify(question),
    cache: 'no-store',
  });
  if (!response.ok || !response.body) {
    if (response.status === 401) window.dispatchEvent(new Event('knowledge-session-expired'));
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === 'string' ? body.detail : 'Could not start the response.');
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let final: Answer | undefined;
  function consume(line: string) {
    if (!line.trim()) return;
    const event = JSON.parse(line) as StreamEvent;
    onEvent(event);
    if (event.type === 'done') final = event;
  }
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop() || '';
      for (const line of lines) consume(line);
    }
    buffer += decoder.decode();
    consume(buffer);
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
  if (!final) throw new Error('The response was interrupted. Try again.');
  return final;
}
