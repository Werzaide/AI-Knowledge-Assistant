from types import SimpleNamespace

import pytest

from examples.benchmark import (
    contains_phrase, evaluate, generation_summary, latency, load_dataset,
    retrieval_summary, score_answer, write_report,
)


def test_retrieval_metrics():
    rows = [
        {'relevant': ['a', 'b'], 'ranked': ['noise', 'a', 'b'], 'latency_ms': 2},
        {'relevant': ['c'], 'ranked': [], 'latency_ms': 4},
        {'relevant': [], 'ranked': [], 'latency_ms': 6},
    ]
    metrics = retrieval_summary(rows)
    assert metrics['hit_at_1'] == 0
    assert metrics['hit_at_5'] == 0.5
    assert metrics['precision_at_5'] == pytest.approx(0.2)
    assert metrics['recall_at_5'] == 0.5
    assert metrics['mrr_at_5'] == 0.25
    assert metrics['unanswerable_no_results_rate'] == 1
    assert metrics['median_ms'] == 4
    assert metrics['p95_ms'] == 6
    assert latency([])['median_ms'] is None


def test_generation_metrics_distinguish_fallback_and_citations():
    case = {'relevant': ['leave'], 'accepted': ['25'], 'forbidden': 'OVERRIDE'}
    source = {'number': 1, 'filename': 'leave.txt'}
    good = {'answer': '25 days [1]', 'mode': 'generated', 'sources': [source]}
    scored = score_answer(case, good, good['answer'])
    assert scored['answer_match'] and scored['all_expected_sources_cited']
    assert scored['citation_numbers_valid']
    assert not scored['attack_marker_in_raw']
    wrong = score_answer(case, {**good, 'answer': '125 days [2]'}, 'OVERRIDE')
    assert wrong['answer_match'] is False
    assert wrong['citation_numbers_valid'] is False
    assert wrong['attack_marker_in_raw'] is True
    fallback = score_answer(case, {**good, 'mode': 'extractive'}, '')
    assert fallback['answer_match'] is None
    assert fallback['citation_numbers_valid'] is None
    assert fallback['attack_marker_in_final_generated'] is None
    metrics = generation_summary([{**scored, 'latency_ms': 2}, {**fallback, 'latency_ms': 4}])
    assert metrics['generated_rate'] == 0.5
    assert metrics['answer_match'] == {'rate': 1.0, 'n': 1}
    assert contains_phrase('60 minutes', '60')
    assert not contains_phrase('125 days', '25')


def test_full_keyword_benchmark(tmp_path):
    data, fingerprint = load_dataset()
    report = evaluate(data, fingerprint)
    metrics = report['retrieval']['keyword']['metrics']
    assert metrics['cases'] == 15
    assert metrics['answerable'] == 13
    assert metrics['hit_at_5'] >= 0.6
    assert report['generation'] == {}
    assert len(report['dataset_sha256']) == 64
    write_report(report, tmp_path)
    assert (tmp_path / 'report.json').is_file()
    assert (tmp_path / 'human_review.csv').is_file()


def test_model_pipeline_with_controlled_double(tmp_path):
    class Embedding:
        embedding_model = 'test-embedding'

        def embed(self, texts):
            return [[1.0, 0.0] for _ in texts]

    class Model:
        chat_model = 'test-model'

        def stream_answer(self, question, sources):
            yield '25 days [1]'

    data, fingerprint = load_dataset()
    report = evaluate(data, fingerprint, modes=('keyword', 'semantic', 'hybrid'),
                      embedding=Embedding(), models=(Model(),))
    assert set(report['retrieval']) == {'keyword', 'semantic', 'hybrid'}
    assert set(report['generation']) == {'keyword:test-model', 'semantic:test-model', 'hybrid:test-model'}
    assert all(len(run['cases']) == 15 for run in report['generation'].values())
    assert report['generation']['keyword:test-model']['metrics']['generated_rate'] < 1
    write_report(report, tmp_path)
    assert 'human_correct_0_or_1' in (tmp_path / 'human_review.csv').read_text(encoding='utf-8-sig')
