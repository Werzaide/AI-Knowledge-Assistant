import re

from .ollama import ModelError

BROAD = re.compile(
    r'\b(summary|summari[sz]e|overview|analyse|analyze|review|recommend|suggest|'
    r'curriculum|resume|cv|jobs?|career|skills|strengths|weaknesses|'
    r'resume|resumo|resumir|analisa|analisar|recomenda|recomendar|'
    r'currículo|empregos?|carreira|competências|melhorar)\b|'
    r'what (?:do you )?think|o que achas|o que pensas|que vagas|'
    r'\b(?:key points|main points|pontos principais|pontos-chave)\b', re.I)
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



# Accept common citation notation without inventing evidence references.
CITATION = re.compile(
    r'\[(?:sources?\s*:?\s*)?(\d+(?:\s*(?:[,;]|\band\b|[-–—])\s*\d+)*)\]',
    re.I,
)


def normalize_citations(answer, source_count):
    numbers = []
    invalid = False

    def replace(match):
        nonlocal invalid
        groups = re.split(r'\s*(?:[,;]|\band\b)\s*', match.group(1), flags=re.I)
        refs = []
        for group in groups:
            endpoints = re.split(r'\s*[-–—]\s*', group)
            if any(len(part) > 5 for part in endpoints):
                invalid = True
                return match.group(0)
            first, last = int(endpoints[0]), int(endpoints[-1])
            if not 1 <= first <= last <= source_count:
                invalid = True
                return match.group(0)
            refs.extend(range(first, last + 1))
        numbers.extend(refs)
        return ''.join(f'[{number}]' for number in dict.fromkeys(refs))

    normalized = CITATION.sub(replace, answer)
    return normalized, bool(numbers), invalid


def collect_answer(model, prompt, sources):
    parts = []
    length = 0
    tokens = model.stream_answer(prompt, sources) if hasattr(model, 'stream_answer') else [model.answer(prompt, sources)]
    for token in tokens:
        length += len(token)
        if length > 24000:
            raise ModelError('Response exceeded the size limit.')
        parts.append(token)
        yield token
    if not ''.join(parts).strip():
        raise ModelError('Empty model response.')


def answer_events(model, body, prepared):
    status, sources, retrieval, truncated, prompt = prepared
    yield {'type': 'sources', 'sources': sources, 'retrieval': retrieval, 'context_truncated': truncated}
    mode = 'extractive'
    warning = None
    if not sources:
        answer = 'No matching passages were found. Select a specific document or try a broader question, such as asking for a summary.'
        mode = 'no_match'
    else:
        answer = '\n\n'.join(f'[{source["number"]}] {source["text"]}' for source in sources)
        if body.generate and status['chat_ready']:
            try:
                parts = []
                for token in collect_answer(model, prompt, sources):
                    parts.append(token)
                    yield {'type': 'delta', 'text': token}
                candidate, cited, invalid = normalize_citations(''.join(parts).strip(), len(sources))
                if invalid:
                    # Give small models one chance to correct an out-of-range reference.
                    retry = prompt + f'\nUse only source numbers 1 through {len(sources)}. Never invent a citation.'
                    candidate, cited, invalid = normalize_citations(
                        ''.join(collect_answer(model, retry, sources)).strip(), len(sources))
                if invalid:
                    warning = 'The model cited an unavailable source. Showing source excerpts instead.'
                elif cited:
                    answer, mode = candidate, 'generated'
                else:
                    answer, mode = candidate, 'unverified'
                    warning = 'The model did not include numbered citations. This answer is unverified; compare it with the retrieved sources.'
            except ModelError:
                warning = 'The model is unavailable or the response was incomplete. Showing source excerpts instead.'
        elif body.generate:
            warning = status['message'] or 'Local AI is unavailable. Showing source excerpts instead.'
    yield {'type': 'done', 'answer': answer, 'sources': sources, 'mode': mode,
           'retrieval': retrieval, 'context_truncated': truncated, 'warning': warning}
