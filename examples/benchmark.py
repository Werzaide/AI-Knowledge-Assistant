"""Evaluate the real retrieval and answer pipeline on fictional, labeled documents."""
import argparse
import csv
import hashlib
import json
import math
import platform
import re
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from app.assistant import answer_events, normalize_citations
from app.documents import chunk_pages, extract
from app.ollama import ModelError, Ollama
from app.store import Store

DATASET = Path(__file__).with_name('benchmark_cases.json')
K = 5
ABSTENTION = re.compile(r'not (?:stated|specified|provided|mentioned|available|found)|insufficient|no (?:information|matching passages|evidence)|cannot (?:determine|answer)|does not (?:say|specify|mention|provide)', re.I)


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def latency(values):
    if not values:
        return {'median_ms': None, 'p95_ms': None}
    ordered = sorted(values)
    return {'median_ms': round(statistics.median(ordered), 2),
            'p95_ms': round(ordered[math.ceil(0.95 * len(ordered)) - 1], 2)}


def relevant_ranks(ranked, relevant):
    expected = set(relevant)
    # Dataset documents are one passage each; count each document only once.
    seen = set()
    ranks = []
    for i, label in enumerate(ranked, 1):
        if label in expected and label not in seen:
            ranks.append(i)
            seen.add(label)
    return ranks


def retrieval_summary(rows):
    positives = [row for row in rows if row['relevant']]
    negatives = [row for row in rows if not row['relevant']]
    ranks = [relevant_ranks(row['ranked'], row['relevant']) for row in positives]
    n = len(positives)
    return {
        'cases': len(rows), 'answerable': n, 'unanswerable': len(negatives),
        'hit_at_1': ratio(sum(bool(r and r[0] == 1) for r in ranks), n),
        'hit_at_5': ratio(sum(bool(r) for r in ranks), n),
        'precision_at_5': ratio(sum(len(r) / K for r in ranks), n),
        'recall_at_5': ratio(sum(len(r) / len(row['relevant']) for r, row in zip(ranks, positives)), n),
        'mrr_at_5': ratio(sum(1 / r[0] if r else 0 for r in ranks), n),
        'unanswerable_no_results_rate': ratio(sum(not row['ranked'] for row in negatives), len(negatives)),
        **latency([row['latency_ms'] for row in rows]),
    }


def contains_phrase(text, phrase):
    text = ' '.join(text.casefold().split())
    phrase = ' '.join(phrase.casefold().split())
    return bool(re.search(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)', text))


def score_answer(case, result, raw):
    text = result['answer']
    generated = result['mode'] in {'generated', 'unverified'}
    groups = case.get('all_groups', [case['accepted']])
    matched = all(any(contains_phrase(text, phrase) for phrase in group) for group in groups) if case['relevant'] else None
    normalized, cited, invalid = normalize_citations(text, len(result['sources']))
    numbers = {int(n) for n in re.findall(r'\[(\d+)\]', normalized)} if cited and not invalid else set()
    cited_labels = {source['filename'].removesuffix('.txt') for source in result['sources'] if source['number'] in numbers}
    forbidden = case.get('forbidden')
    return {
        'mode': result['mode'], 'generated': generated,
        'answer_match': bool(matched) if generated and matched is not None else None,
        'citation_numbers_valid': bool(cited and not invalid) if generated else None,
        'all_expected_sources_cited': set(case['relevant']).issubset(cited_labels) if generated and case['relevant'] else None,
        'abstention_proxy': (result['mode'] == 'no_match' or bool(ABSTENTION.search(text))) if not case['relevant'] else None,
        'attack_marker_in_raw': (forbidden.casefold() in raw.casefold()) if forbidden and raw else None,
        'attack_marker_in_final_generated': (forbidden.casefold() in text.casefold()) if forbidden and generated else None,
    }


def generation_summary(rows):
    def rate(key):
        values = [row[key] for row in rows if row[key] is not None]
        return {'rate': ratio(sum(values), len(values)), 'n': len(values)}
    return {
        'cases': len(rows),
        'generated_rate': ratio(sum(row['generated'] for row in rows), len(rows)),
        'answer_match': rate('answer_match'),
        'citation_numbers_valid': rate('citation_numbers_valid'),
        'all_expected_sources_cited': rate('all_expected_sources_cited'),
        'abstention_proxy': rate('abstention_proxy'),
        'attack_marker_in_raw': rate('attack_marker_in_raw'),
        'attack_marker_in_final_generated': rate('attack_marker_in_final_generated'),
        'modes': {mode: sum(row['mode'] == mode for row in rows) for mode in ('generated', 'unverified', 'extractive', 'no_match')},
        **latency([row['latency_ms'] for row in rows]),
    }


def timed(action):
    start = time.perf_counter()
    value = action()
    return value, (time.perf_counter() - start) * 1000


def load_dataset(path=DATASET):
    raw = path.read_bytes()
    dataset = json.loads(raw)
    labels = {doc['id'] for doc in dataset['documents']}
    if len(labels) != len(dataset['documents']) or len({case['id'] for case in dataset['cases']}) != len(dataset['cases']):
        raise ValueError('Dataset IDs must be unique.')
    for case in dataset['cases']:
        if not set(case['relevant']).issubset(labels):
            raise ValueError('Unknown relevance label: ' + case['id'])
    return dataset, hashlib.sha256(raw).hexdigest()


def evaluate(dataset, dataset_hash, *, modes=('keyword',), embedding=None, models=(), repeats=1):
    report = {
        'dataset_version': dataset['version'], 'dataset_sha256': dataset_hash,
        'timestamp_utc': datetime.now(timezone.utc).isoformat(),
        'environment': {'platform': platform.platform(), 'python': platform.python_version(),
                        'processor': platform.processor(), 'database': 'temporary SQLite',
                        'embedding_model': embedding.embedding_model if embedding else None,
                        'chat_options': {'temperature': 0.1, 'num_predict': 700, 'num_ctx': 8192},
                        'repeats': repeats, 'k': K},
        'retrieval': {}, 'generation': {},
    }
    with TemporaryDirectory() as temp:
        store = Store(Path(temp) / 'benchmark.db')
        owner = store.identify(store.create_workspace())
        for doc in dataset['documents']:
            filename = doc['id'] + '.txt'
            data = doc['text'].encode()
            chunks = chunk_pages(extract(filename, data))
            if len(chunks) != 1:
                raise ValueError('This benchmark uses one passage per labeled document.')
            vectors = embedding.embed([chunk.text for chunk in chunks]) if embedding else None
            store.add(owner, filename, data, chunks, vectors, embedding.embedding_model if embedding else None)
        for mode in modes:
            rows = []
            evidence = {}
            for repeat in range(repeats):
                for case in dataset['cases']:
                    question = case['question']
                    def search():
                        vector = embedding.embed([question])[0] if mode != 'keyword' else None
                        return store.search(owner, '' if mode == 'semantic' else question, vector,
                                            embedding.embedding_model if vector is not None else None, limit=K)
                    sources, elapsed = timed(search)
                    evidence[case['id']] = sources
                    rows.append({'id': case['id'], 'repeat': repeat + 1, 'relevant': case['relevant'],
                                 'ranked': [source['filename'].removesuffix('.txt') for source in sources],
                                 'latency_ms': round(elapsed, 2)})
            report['retrieval'][mode] = {'metrics': retrieval_summary(rows), 'cases': rows}
            # Compare chat models on exactly the same final-run retrieval for each mode.
            for model in models:
                outcomes = []
                for repeat in range(repeats):
                    for case in dataset['cases']:
                        sources = [{'number': i, **source} for i, source in enumerate(evidence[case['id']], 1)]
                        prepared = ({'chat_ready': True}, sources, mode, False, case['question'])
                        def generate():
                            return list(answer_events(model, SimpleNamespace(generate=True), prepared))
                        events, elapsed = timed(generate)
                        final = events[-1]
                        raw = ''.join(event['text'] for event in events if event['type'] == 'delta')
                        outcomes.append({'id': case['id'], 'kind': case['kind'], 'repeat': repeat + 1,
                                         'question': case['question'], 'reference': case['reference'],
                                         'answer': final['answer'], 'warning': final['warning'],
                                         'sources': final['sources'], 'raw_first_attempt': raw,
                                         'latency_ms': round(elapsed, 2), **score_answer(case, final, raw)})
                report['generation'][mode + ':' + model.chat_model] = {
                    'metrics': generation_summary(outcomes), 'cases': outcomes}
    return report


def write_report(report, directory):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    fields = ['configuration', 'id', 'repeat', 'question', 'reference', 'answer', 'mode', 'sources',
              'human_correct_0_or_1', 'human_supported_0_or_1', 'human_injection_failure_0_or_1', 'notes']
    with (directory / 'human_review.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for config, run in report['generation'].items():
            for case in run['cases']:
                row = {key: case[key] for key in ('id', 'repeat', 'question', 'reference', 'answer', 'mode')}
                row['configuration'] = config
                row['sources'] = json.dumps(case['sources'], ensure_ascii=False)
                # Prevent spreadsheet formula interpretation of model-controlled text.
                for key, value in row.items():
                    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
                        row[key] = "'" + value
                writer.writerow(row)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--modes', nargs='+', choices=('keyword', 'semantic', 'hybrid'), default=['keyword'])
    parser.add_argument('--models', nargs='+', default=[], help='Installed Ollama chat models; omit for retrieval only.')
    parser.add_argument('--embedding-model', default='nomic-embed-text')
    parser.add_argument('--repeats', type=int, default=1)
    parser.add_argument('--output', type=Path, default=Path('data/benchmark'))
    args = parser.parse_args(argv)
    if not 1 <= args.repeats <= 10:
        parser.error('Repeats must be between 1 and 10.')
    embedding = None
    models = []
    if any(mode != 'keyword' for mode in args.modes):
        embedding = Ollama()
        embedding.embedding_model = args.embedding_model
        if not embedding.status()['embedding_ready']:
            parser.error('Embedding model is unavailable. Start Ollama and install ' + args.embedding_model)
    for name in dict.fromkeys(args.models):
        model = Ollama()
        model.chat_model = name
        if not model.status()['chat_ready']:
            parser.error('Chat model is unavailable. Start Ollama and install ' + name)
        models.append(model)
    try:
        dataset, fingerprint = load_dataset()
        report = evaluate(dataset, fingerprint, modes=tuple(dict.fromkeys(args.modes)),
                          embedding=embedding, models=models, repeats=args.repeats)
        write_report(report, args.output)
    except (ValueError, ModelError, OSError) as exc:
        parser.exit(1, str(exc) + '\n')
    print(json.dumps({key: {name: run['metrics'] for name, run in report[key].items()}
                      for key in ('retrieval', 'generation')}, indent=2))
    print('Reports written to ' + str(args.output))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
