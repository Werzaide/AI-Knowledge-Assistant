"""Run a small, reproducible retrieval smoke test without an LLM."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from app.documents import chunk_pages, extract
from app.store import Store

CASES = [
    ('How many annual leave days?', 'leave-policy.txt', '25 working days'),
    ('When should annual leave requests be submitted?', 'leave-policy.txt', '14 calendar days'),
    ('How many unused days may be carried forward?', 'leave-policy.txt', 'five unused'),
    ('Do employee accounts need multi-factor authentication?', 'it-policy.txt', 'multi-factor authentication'),
    ('When should a security incident be reported?', 'it-policy.txt', 'within one hour'),
    ('What encryption is required on laptops?', 'it-policy.txt', 'full-disk encryption'),
    ('What is the quantum teleportation protocol?', None, None),
]


def main():
    directory = Path(__file__).parent / 'documents'
    with TemporaryDirectory() as temp:
        store = Store(Path(temp) / 'evaluation.db')
        workspace = store.identify(store.create_workspace())
        for path in sorted(directory.glob('*.txt')):
            data = path.read_bytes()
            store.add(workspace, path.name, data, chunk_pages(extract(path.name, data)))
        results = []
        for question, expected, phrase in CASES:
            sources = store.search(workspace, question)
            top = sources[0] if sources else None
            passed = (not sources) if expected is None else bool(top and top['filename'] == expected and phrase.lower() in top['text'].lower())
            results.append({'question': question, 'expected': expected, 'top_result': top['filename'] if top else None, 'passed': passed})
    print(json.dumps({'passed': sum(item['passed'] for item in results), 'total': len(results), 'cases': results}, indent=2))
    return 0 if all(item['passed'] for item in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
