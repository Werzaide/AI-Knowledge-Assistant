import re

from .ollama import ModelError

BROAD = re.compile(
    r'\b(summary|summari[sz]e|overview|analyse|analyze|review|recommend|suggest|'
    r'curriculum|resume|cv|jobs?|career|skills|strengths|weaknesses|'
    r'resume|resumo|resumir|analisa|analisar|recomenda|recomendar|'
    r'currículo|empregos?|carreira|competências|melhorar)\b|'
    r'what (?:do you )?think|o que achas|o que pensas|que vagas', re.I)
MAX_CONTEXT = 12_000


def model_status(model):
    if hasattr(model, 'status'):
        return model.status()
    enabled = model.enabled
    return {'enabled': enabled, 'reachable': enabled, 'chat_ready': enabled,
            'embedding_ready': enabled, 'chat_model': getattr(model, 'chat_model', ''),
            'embedding_model': getattr(model, 'embedding_model', ''), 'message': ''}


def prepare(store, model, owner, body):
    status = model_status(model)
    docs = store.list(owner)
    selected = body.document_id
    if selected and not any(doc['id'] == selected for doc in docs):
        raise KeyError('Document not found.')
    overview = body.scope == 'document' or (body.scope == 'auto' and bool(BROAD.search(body.question)))
    retrieval = 'keyword'
    truncated = False
    if overview and (selected or len(docs) == 1):
        chosen = selected or docs[0]['id']
        all_chunks = store.document_chunks(owner, chosen)
        # Uniformly sample long documents rather than using only their first pages.
        count = min(len(all_chunks), 10)
        indices = ([round(i * (len(all_chunks) - 1) / (count - 1)) for i in range(count)]
                   if count > 1 else ([0] if count else []))
        sources = [all_chunks[i] for i in indices]
        retrieval = 'document'
        truncated = len(sources) < len(all_chunks)
    else:
        query = ' '.join([*body.history[-2:], body.question])[-3000:]
        vector = None
        if status['embedding_ready']:
            try:
                vector = model.embed([query])[0]
            except ModelError:
                pass
        sources = store.search(owner, query, vector,
                               model.embedding_model if vector else None,
                               document_id=selected)
        retrieval = 'hybrid' if vector else 'keyword'
    bounded = []
    remaining = MAX_CONTEXT
    for source in sources:
        if remaining <= 0:
            truncated = True
            break
        excerpt = source['text'][:remaining]
        truncated = truncated or len(excerpt) < len(source['text'])
        bounded.append({'number': len(bounded) + 1, **source, 'text': excerpt})
        remaining -= len(excerpt)
    prompt = body.question
    if body.history:
        prompt = 'Previous questions:\n' + '\n'.join(body.history[-4:]) + '\nCurrent question: ' + prompt
    if truncated:
        prompt += '\nOnly a subset of the document was retrieved. Acknowledge this limitation.'
    return status, bounded, retrieval, truncated, prompt


def answer_events(model, body, prepared):
    status, sources, retrieval, truncated, prompt = prepared
    yield {'type': 'sources', 'sources': sources, 'retrieval': retrieval, 'context_truncated': truncated}
    mode = 'extractive'
    warning = None
    if not sources:
        answer = 'No matching passages were found. Select a document and use Analyze document for broader questions.'
        mode = 'no_match'
    else:
        answer = '\n\n'.join(f'[{source["number"]}] {source["text"]}' for source in sources)
        if body.generate and status['chat_ready']:
            try:
                parts = []
                tokens = model.stream_answer(prompt, sources) if hasattr(model, 'stream_answer') else [model.answer(prompt, sources)]
                for token in tokens:
                    parts.append(token)
                    if sum(map(len, parts)) > 24000:
                        raise ModelError('Response exceeded the size limit.')
                    yield {'type': 'delta', 'text': token}
                candidate = ''.join(parts).strip()
                citations = [int(n) for n in re.findall(r'\[(\d+)\]', candidate)]
                if citations and all(1 <= n <= len(sources) for n in citations):
                    answer, mode = candidate, 'generated'
                else:
                    warning = 'The model returned missing or invalid citations. Showing source excerpts instead.'
            except ModelError:
                warning = 'The model is unavailable or the response was incomplete. Showing source excerpts instead.'
        elif body.generate:
            warning = status['message'] or 'Local AI is unavailable. Showing source excerpts instead.'
    yield {'type': 'done', 'answer': answer, 'sources': sources, 'mode': mode,
           'retrieval': retrieval, 'context_truncated': truncated, 'warning': warning}
