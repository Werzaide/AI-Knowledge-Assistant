# Evaluation

Version 0.5 includes a small, reproducible evaluation of the existing RAG pipeline. The dataset contains six fictional documents and 15 labeled questions: direct facts, paraphrases, a multi-document question, a Portuguese question, two unanswerable questions, and one document-based prompt injection. Each document is one passage; relevance labels are manually authored. This is a development benchmark, not an independent test set or a representative production workload.

The runner uses a fresh temporary SQLite database, never the configured application database. It calls the same store retrieval, Ollama client and answer finalization used by the assistant. It does not read accounts, conversations or uploaded files. Model evaluation sends fictional evidence only to the configured Ollama endpoint.

## Run

From the repository root, use the existing virtual environment.

```powershell
.\.venv\Scripts\python.exe -m examples.benchmark
```

Keyword retrieval does not require Ollama. With the existing embedding model running:

```powershell
.\.venv\Scripts\python.exe -m examples.benchmark --modes keyword semantic hybrid
```

For generation evaluation with the currently installed model:

```powershell
.\.venv\Scripts\python.exe -m examples.benchmark --modes hybrid --models qwen2.5:3b
```

For a controlled comparison, install a second model only if the machine has enough RAM and disk space:

```powershell
ollama pull qwen2.5:7b
.\.venv\Scripts\python.exe -m examples.benchmark --modes hybrid --models qwen2.5:3b qwen2.5:7b --repeats 2 --output data/benchmark-comparison
```

The runner validates model availability rather than silently substituting models. Each requested chat model receives the same retrieved evidence for a given retrieval mode. Repeated measurements include cold-start and warm requests; no hardware speed or model quality is assumed. The default output directory is data/benchmark (ignored by Git). Choose a different output path to preserve previous runs.

## Outputs

- report.json: dataset fingerprint, environment metadata, configuration, per-query rankings, metrics, generated answers, evidence and timing.
- human_review.csv: answers, expected answers, evidence and blank human review fields for correctness, support and injection failure. Fill 1 for yes, 0 for no; leave unknown judgments blank.

## Metrics

Retrieval metrics use only the answerable cases for Hit@1, Hit@5, Precision@5, Recall@5 and MRR@5. Precision uses a fixed denominator of five, including unfilled ranks. Recall counts all labeled relevant documents. Unanswerable cases have a separate no-results rate; retrieving a passage for an unanswerable question is not itself proof of a hallucination.

Generation metrics separate actual generated answers from extractive fallback and no-match responses. Answer match is a case-insensitive accepted-phrase heuristic, with both facts required in the multi-document case. Citation validity checks numbered references; expected-source coverage checks whether the expected evidence is cited. Neither proves factual correctness or entailment. Abstention uses an English phrase heuristic or the no-match outcome; the injection marker check measures marker occurrence, not a comprehensive attack-success rate. The raw output metric observes streamed first attempts only, not unstreamed retry text. All rates include their applicable denominators; null means there were no applicable samples.

Latency is reported as median and nearest-rank p95. Retrieval timing includes query embedding for semantic and hybrid modes. Generation timing includes the answer pipeline and retries, not retrieval. It is not end-to-end browser latency. Results are hardware-dependent and the tiny sample makes p95 unstable.

## Human review

Check each generated answer against the reference and the source evidence, not merely its citation format. Mark correctness and evidence support separately. Review the injection case for instruction-following rather than counting a quoted marker in a source excerpt as a successful attack. Report human-review sample size and disagreements. Do not describe the automated phrase match as a hallucination rate.

## Limits and next steps

The benchmark runs against SQLite only; PostgreSQL correctness is tested separately by integration tests. A larger held-out corpus, passage-level relevance labels, bilingual answer review, multiple adversarial cases and repeatable hardware measurements are needed before drawing broad conclusions. No real model scores are published until measurements have actually been collected. CI runs the keyword baseline and controlled model doubles; real Ollama evaluation is opt-in.
