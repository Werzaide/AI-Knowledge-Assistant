# AI evaluation

The benchmark uses six fictional single-passage documents and 15 labeled questions, including paraphrases, Portuguese, multi-document retrieval, unanswerable questions and document prompt injection. It runs in a temporary SQLite database, never on personal documents.

## Run

Activate the project virtual environment. For retrieval only:

```bash
python -m examples.benchmark
python -m examples.benchmark --modes keyword semantic hybrid
```

The first command needs no Ollama; the second requires the embedding model. Compare installed chat models with:

```bash
python -m examples.benchmark --modes hybrid --models qwen2.5:3b
python -m examples.benchmark --modes hybrid --models qwen2.5:3b qwen2.5:7b --repeats 2 --output data/benchmark-comparison
```

Install the second model only if hardware permits. Each model sees the same retrieved evidence. Reports are saved in `data/benchmark/` by default: `report.json` contains per-case outcomes, configuration and metrics; `human_review.csv` supports manual correctness, evidence and injection review.

## Metrics and limitations

- Hit@1/5, Precision@5 (fixed denominator of five), Recall@5 and MRR@5 use answerable cases. No-result rate is reported separately for unanswerable cases.
- Generated answers are evaluated separately from extractive fallbacks. Phrase matching, citation-number validity and expected-source coverage are proxies, not hallucination rates.
- Abstention and attack-marker checks are limited heuristics. The raw marker metric observes the first streamed attempt, not hidden retry output.
- Median and p95 latency include query embedding in semantic/hybrid retrieval; generation timing includes retries, not retrieval. Results depend on hardware.

Human review is needed to establish correctness and evidence support. This small authored corpus is not an independent production benchmark. CI tests the keyword baseline, mocked model behavior and PostgreSQL integration; actual Ollama measurements are opt-in.
