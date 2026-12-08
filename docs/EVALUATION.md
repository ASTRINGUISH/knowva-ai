# KNOWVA AI — Evaluation

## Datasets

There are two datasets, and each one is always run and reported separately:

| Dataset | File | Questions | Used for tuning? |
| --- | --- | --- | --- |
| Development (`main`) | `evaluation/dataset.json` | 18 (15 answerable, 3 must refuse) | **Yes**: prompts v1–v4, relevance gate, re-ranking weight |
| Held-out (`heldout`) | `evaluation/heldout_dataset.json` | 21 (17 answerable, 4 must refuse) | **No**: written after v4 was fixed and never used to change anything that affects answers |

The held-out set adds new phrasings, numeric questions, every file format, two pandas aggregation questions,
two **follow-up** items (each item carries the previous turn as `history`), two confusable-fact items that
test retrieval accuracy, and four must-refuse questions. 

### Development dataset

`evaluation/dataset.json`: **18 questions** over the fictional sample documents.

* 15 answerable questions with an expected answer, the exact **key facts** a correct answer must contain, and
  the expected **source document**. They cover every format: PDF (4), DOCX (4), Markdown (3), TXT (1), CSV (1),
  XLSX (1), JSON (1).
* 3 unanswerable questions that must be refused: one off-domain (football), two in-domain-looking
  (share price, pets policy). The in-domain ones are harder because they retrieve chunks above the relevance gate.

## Why not Ragas

Ragas was considered. Its main metrics (faithfulness, answer relevancy, context precision) use an LLM judge. With
`qwen2.5:3b` on CPU as judge, each question would need several extra generations (minutes per run), and a 3B
judge gives noisy verdicts. A deterministic local harness was implemented instead (`app/evaluation.py`).
It is fast, reproducible and every score can be traced to a rule.

## Metrics (per answerable question, then averaged)

| Metric | Definition |
| --- | --- |
| Retrieval hit rate | 1 if any chunk kept after the relevance gate comes from an expected source document |
| MRR | 1 / rank of the first chunk from an expected source (0 if none) |
| Context relevance | Mean cosine similarity (bge-small) between the question and the kept chunks |
| Context recall | Share of key facts present in the concatenated kept chunks |
| Answer relevance | Cosine similarity between question and answer embeddings |
| Answer correctness | Share of key facts present in the answer (case- and comma-insensitive) |
| Citation coverage | Share of answer sentences carrying a valid `[n]` citation |
| Citation precision | Share of cited sources that are expected source documents |
| Citation support | Share of cited sentences whose **own** cited passage(s) contain all of the sentence's numbers and ≥ 50 % of its content words (the same rule the output guardrail applies) |
| Faithfulness | Share of answer sentences whose content tokens are ≥ 60 % present in the kept chunks |
| Refusal accuracy | Over **all** 18 questions: answerable → answered, unanswerable → refused |
| Latency | End-to-end time per question (mean and p95), plus mean retrieval and generation time |

### Metric families: what each metric can and cannot show

| Family | Metrics | Measures | Does **not** guarantee |
| --- | --- | --- | --- |
| Lexical (string or word overlap) | answer correctness, context recall (key-fact match), faithfulness, citation support | The expected fact, or the cited words, are literally present | Semantic correctness. A paraphrase can fail, and a wrong sentence that reuses the right words can pass. |
| Embedding (bge-small cosine) | context relevance, answer relevance | Topical similarity | That the answer is true or complete |
| Rank / label | retrieval hit rate, MRR, citation precision, citation coverage, refusal accuracy | Where the expected document ranked; whether the citation points to an expected file; answered vs refused | That the cited passage *states* the fact (citation support covers this lexically) |

None of the metrics is an LLM judge, so none of them proves semantic correctness. For answers computed with
pandas (`mode = structured`), a total such as 536 never appears word-for-word in the rows. Faithfulness and
citation support are therefore reported as **not applicable** for those answers and left out of the averages.
Correctness is still scored, and the computations are covered by deterministic tests.

### Percentile method

p95 latency uses the **nearest-rank** method: sort the n values and take the value at rank ⌈0.95·n⌉ (1-based).
The result is always a real observation. With 18 questions this is the 18th (largest) value. The earlier
formula `sorted(x)[int(0.95·n) − 1]` returned the 17th value and under-reported p95. The dashboard used yet
another formula. Both now call `app.evaluation.percentile`, which has unit tests.

A refused answerable question scores 0 on all answer metrics. Questions are run with `persist=False`, so
conversation history never leaks between questions.

## How to run

UI: **Evaluation**, pick the **Dataset** (development or held-out), then **Run evaluation** (one prompt) or
**Compare prompts** (several prompts, same dataset).
API: `POST /api/evaluation/run` with `{"dataset": "heldout"}`, `POST /api/evaluation/compare`, then
`GET /api/evaluation/runs/{id}`. `GET /api/evaluation/results?dataset=heldout` returns the latest completed
run for that dataset.

## Final results (QA pass, 2026-12-08). Real local model

qwen2.5:3b via Ollama, CPU, temperature 0.0, top-k 5, min relevance 0.50, keyword weight 0.15, prompt v4.
These runs include per-claim citation validation, hybrid re-ranking and pandas aggregation.

| Metric | Development `7ee137df6c3d` | **Held-out** `ea00dd1b203e` |
| --- | --- | --- |
| Retrieval hit rate | 100 % | 100 % |
| MRR | **1.000** (was 0.856) | 0.971 |
| Context recall | 100 % | 94.1 % |
| Answer correctness | 100 % (15/15) | **94.1 %** (16/17) |
| Citation coverage | 100 % | 94.1 % |
| Citation precision | **100 %** (was 93.3 %) | 94.1 % |
| Citation support | 100 % | 93.3 % |
| Faithfulness | 100 % | 93.3 % |
| Refusal accuracy | 100 % (18/18) | 95.2 % (20/21) |
| Unanswerable refused | 3/3 | 4/4 |
| Mean / p95 latency | 4.3 s / 11.0 s | 3.8 s / 10.2 s |

**q04** (notice period) is now ranked first and cited correctly. The real model still wrote `[4]`, copying the
clause number "4.4", and the validator corrected the citation to `[1]`. The only held-out failure is **h06**:
the model refused although the BitLocker passage ranked first. It was not tuned away, to keep the set held-out.

A live prompt comparison, v2 against v4 on the first 6
development questions also completed: both scored 100 % on quality, with v4
faster (9.1 s against 11.4 s).

## Earlier results (before the QA pass). Kept for history

Settings: qwen2.5:3b via Ollama, CPU, temperature 0.0, top-k 5, min relevance 0.50.

All numbers below are copied from actual runs.

| Metric | v1 baseline | v2 strict citations | v3 concise | **v4 complete sentences (default)** |
| --- | --- | --- | --- | --- |
| Retrieval hit rate | 100.0 % | 100.0 % | 100.0 % | **100.0 %** |
| MRR | 0.856 | 0.856 | 0.856 | **0.856** |
| Context relevance | 0.620 | 0.620 | 0.620 | **0.620** |
| Context recall | 100.0 % | 100.0 % | 100.0 % | **100.0 %** |
| Answer relevance | 0.863 | 0.812 | 0.554 | **0.842** |
| Answer correctness | 100.0 % | 93.3 % | 93.3 % | **100.0 %** |
| Citation coverage | 86.7 % | 100.0 % | 93.3 % | **96.7 %** |
| Citation precision | 93.3 % | 93.3 % | 86.7 % | **93.3 %** |
| Faithfulness | 93.3 % | 100.0 % | 93.3 % | **100.0 %** |
| Refusal accuracy (18 q) | 100.0 % | 100.0 % | 94.4 % | **100.0 %** |
| Unanswerable refused | 3 / 3 | 3 / 3 | 3 / 3 | **3 / 3** |
| Mean latency | 9.6 s | 6.6 s | 12.7 s | **5.5 s** |
| p95 latency | 29.0 s | 12.8 s | 20.3 s | **14.1 s** |
| Mean retrieval time | 59 ms | 1 473 ms* | 64 ms | **73 ms** |

Runs: v2 `620c05892321`, v1 `623fd1577302`, v3 `dc49cc28151b` (one comparison, same server session);
v4 `7d225b47dc75` (warm re-run). *v2 ran first after a server restart, so its first question includes the
embedding-model and LLM cold start. A later warm v2 re-run (`8c8b44a936fe`) measured mean latency 4.1 s, mean
retrieval 59 ms, with identical quality scores (answer relevance 0.808). The v4 run made directly after a restart
(`30875720e906`) measured 15.8 s mean latency because of the cold start; its quality scores were essentially the same
(answer relevance 0.840 vs 0.842; citation coverage 100 % vs 96.7 %).

Latency is dominated by CPU generation. Retrieval (embedding + Qdrant search) is ~60–75 ms when warm.

### What the comparison showed

* **v1** (baseline prompt) is correct, but adds sentences like "This information is found in [1],
  section …". These sentences lower citation coverage and faithfulness.
* **v2** has perfect faithfulness and citation coverage. Once it answered q06 tersely as "2 [2]": correct, but the
  unit "hours" is missing, so the key fact does not match.
* **v3** (shortest prompt) refused one answerable question (q12) and had the lowest answer relevance. It was also
  *slower* on average than v2, so short prompts are not automatically faster.
* **v4** was written after this analysis: v2 plus "answer in complete sentences, keep units, do not describe where
  the information was found". It scored best or tied-best on every quality metric and became the default.
  Remaining flaw: in one answer (q02) the model repeated the passage label ("[3] Employee_Handbook.pdf, page 3")
  as a prefix, so citation coverage is 96.7 %.

### Earlier run that exposed two bugs (kept for transparency)

`run0_v2_before_numeric_fix.json` (v2, temperature 0.1) reported answer correctness 93.3 %, **citation coverage
3.3 %** and refusal accuracy 94.4 %. Investigation found:

1. A **metric bug**: the model writes "fact. [1]", and the sentence splitter separated "[1]" from its sentence.
   After the fix, the same style of answers scores 100 %.
2. A **grounding bug**: a terse answer "2 [2]" was refused because single-character tokens were ignored, giving
   0 % support. Digits are now counted.

Both fixes have regression tests. The run is not used in the results table.

## Mocked evaluation (pipeline test only)

`tests/test_integration_api.py::test_evaluation_run_and_results` runs the full harness with the deterministic
**mock** LLM, to check the evaluation plumbing. It asserts only that metrics are computed and retrieval hit rate
is ≥ 0.8. Mock results are labelled `llm_provider=mock` and are **not** quality results.

## Limitations

* Key-fact matching is strict and lexical: "two hours" would not match "2 hours".
* Faithfulness is measured by lexical overlap, which favours extractive answers. It is a proxy, not semantic
  entailment.
* 18 questions on a small, clean corpus. Real enterprise documents will score lower. The dataset was written by the
  same author as the documents.
* Latency is specific to this laptop (CPU-only inference).
