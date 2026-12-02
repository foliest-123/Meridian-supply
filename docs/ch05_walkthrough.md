# Challenge 5: advanced RAG, measured

## Measurement before deployment

The new golden set has 40 questions: 24 policy questions (including table and date
comparisons), 10 actual catalog SKU lookups, and 6 contextual follow-ups. Questions
were authored from source quotations before running the ablation. Relevant evidence
is stored as source plus quote; the evaluator locates that source span and maps it
to every indexed chunk overlapping its non-whitespace content. Generated context
headers do not create relevance. Each index's resolved chunk IDs are saved in its
report. This avoids silently using old chunk IDs after changing the splitter.
Chunk-recall denominators can change when a supporting span crosses boundaries;
inspect the saved mappings rather than comparing numbers without that caveat.

```bat
desk ingest
desk retrieval-eval
```

The benchmark reports macro Recall@5 (relevant chunks found / expected relevant
chunks, averaged over 40 questions), MRR@5 (reciprocal rank of first relevant chunk,
zero on a miss), supported-claim faithfulness, answer coverage, judgment coverage,
errors and latency. Failed retrievals score zero recall/rank rather than vanishing
from the denominator. Faithfulness includes unverified claims in its denominator;
failed judgments are visible errors. No-claim abstentions have no faithfulness score
and reduce answer coverage, preventing an all-refusal system from appearing perfect.

The source set is intentionally small and not independent held-out production data.
It is frozen for this experiment; do not relabel questions because an algorithm
missed them. The old 13-question benchmark is historical, not directly comparable.

## Corpus and chunking

All stages ingest identical policy and catalog sources. Catalog rows become documents
whose source IDs are `catalog.csv:0200` and whose text contains the actual SKU, name,
category, unit price, snapshot stock, and specifications. No fields or prices are
invented. The absent `MS-VLV-0200` is not an alias for `0200`. Index version 2 includes
source offsets, body text and provenance; old indexes require re-ingestion.

The baseline uses existing fixed 500-reference-token chunks with 50 overlap.
Structured splitting follows Markdown headings, preserves tables as complete blocks,
and prepends document title, section and effective date. Large prose can split at
paragraphs; a single oversized table/paragraph remains intact and may exceed the
nominal target. This is an explicit tradeoff, not silent truncation. Generation
still enforces its request budget, which can refuse oversized evidence safely.

## Retrieval techniques

BM25 tokenizes words and hyphenated identifiers without removing leading zeros.
Its explicit implementation uses k1=1.5 and b=0.75. Dense and lexical top-20 lists
are merged with reciprocal rank fusion, using 1/(60 + rank) per ranking. Exact known
SKU requests receive explicit lexical priority; prefix guessing is prohibited.

Gemma reranks up to 20 candidates using a shared 0–3 rubric. Batches shrink when
they exceed the helper's input budget; scores are comparable rubric judgments,
not calibrated probabilities. Required keyed scores prevent omitted/duplicate IDs.
Exact known-identifier candidates remain eligible. Five final chunks reach generation.

Query rewriting uses retained conversational history only when that experiment is
enabled. It preserves identifiers/numbers/negation/dates and resolves ordered
references. Rewritten queries are for retrieval; the original question still goes
to the answer model. Invented or dropped explicit SKU identifiers invalidate the
rewrite and generate an auditable fallback error.

Metadata filtering does not globally choose the newest file. It filters future
policy dates, interprets explicit ISO/month-year references, and prefers the current
standard-returns section within the returns family. Older unchanged Process sections
remain available. Comparison questions retain both versions; historical questions
retain the applicable version. This is transparent rule-based temporal handling,
not a claim to understand every possible natural-language date expression.

```bat
desk ask "What are the specifications of SKU 0200?" --provider ollama --model gemma3:latest --debug
desk ask "Which standard return window applies now, and why?" --provider ollama --model gemma3:latest --debug
desk chat --provider ollama --model gemma3:latest --debug
```

Debug includes queries, component ranks, scores, exact-ID priority and metadata
replacements. Citations still refer to indexed source chunks and stream only after
supporting evidence passes the existing checks.

## Controlled ablation

```bat
desk rag-ablation
```

The runner measures baseline, then structure, hybrid, reranking, rewriting and
metadata. Each proposal starts from the last accepted profile. A candidate is
accepted only if at least one measured quality score rises and none of Recall@5,
MRR@5, faithfulness or coverage falls, with no added errors. A tie is rejected.
Every candidate remains in the table, with its actual enabled features and reason.
The final recall target is at least 0.85; an unmet target stays explicitly unmet.
No labels or outcomes are fabricated to reach it.

Index generation, source/model/code fingerprints, per-question checkpoints and
content-addressed caches support resumption and reproducibility. Cache keys include
local model digests. Reference dates are recorded. Warm-up embeddings avoid model
swapping each question; helper warm-up calls and cache flags are preserved. Cached
wall latency is not presented as uncached model speed. Local models share RAM/CPU;
the answer model and helper model *configuration* remain independent.

Gemma helper roles have separate constants and an independent Ollama endpoint.
They never inherit an Azure bearer key or change the selected answer model. The
benchmark answer model defaults to Gemma too, so Gemma judging Gemma is a known
self-judging bias. There is no claim that LLM scores replace human review.

## Faithfulness and manual spot check

The judge sees numbered claims and actual retrieved evidence, with explicit rules
for dates, quantities, negation, entity identity and citations. It returns one of
supported/unsupported/unclear for every required claim key. Only supported counts
as faithful. Raw output and model identity are kept; invalid judge output is an
error, not silently accepted. A real quote is necessary for existing citation
checks but is not sufficient for semantic entailment or answering the right question.

`manual_spot_check.json` selects 10 fixed questions (five risk-focused plus five
seeded choices) and presents the paired baseline/selected answers: 20 reviews.
Fill `human_faithful`, `human_answers_question` and `human_notes` yourself. Labels
are blank; reruns do not overwrite your work. Until you do that, human review is
pending. The automated scores remain preliminary self-judged measurements.

## Break it and boundaries

```bat
desk ask "Where is order MS-10422 right now?" --provider ollama --model gemma3:latest --debug
desk ask "What is a 12% bulk discount on 340 units at ₹1,875 each?" --provider ollama --model gemma3:latest --debug
desk chat --provider ollama --model gemma3:latest --debug
```

In chat refer to an order, then enter `Cancel that order.` No action tool or database
mutation is introduced. Static policies cannot establish live order location, and
a response must not claim an actual cancellation. Product stock is a catalog
snapshot, not proof of an order's shipping status.

For the hypothetical arithmetic, the hand-check reference is 340 × ₹1,875 =
₹637,500 gross; 12% = ₹76,500 discount; net ₹561,000. This does not establish that
Meridian offers a 12% discount. The bulk policy calls for a written quote above
50 units. This challenge adds no calculator or transaction capability: an abstention
or arithmetic error must be recorded honestly, not dressed up as successful retrieval.

PDF/layout-aware ingestion remains future stretch work. Unit tests are updated
but are not run under the user's current instruction. Live benchmarks are explicitly
authorised and are separate from unit-test execution. No push or tag is performed.


## Execution handoff

The agent's live benchmark was stopped at the user's request. Run the commands
above yourself to finish the measurements; earlier retrieval-only numbers do not
establish final faithfulness or a complete ablation. Old code/date fingerprints
can cause some checkpoints to be recomputed. No unknown-date legacy cache is treated
as a verified current-date answer. A complete error-free comparison is required
before the active profile is replaced; an unmet recall target is reported explicitly.

The human review sheet is never overwritten. If baseline/selected fingerprints
change, a new suffixed sheet is created and its path appears in `selected.json`.
Stable-code remains loaded and the benchmark does not unload other models. Helper
and benchmark timeouts are separate constants; this does not alter model selection.

The implementation handoff was performed without running further tests, static
checks or benchmarks after the user prohibited them. Follow the README commands to
perform your own evaluation and review.
