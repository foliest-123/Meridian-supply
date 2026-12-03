# Desk

Ask policy questions with document citations, chat, or extract structured email requests.

## Setup

```bat
pip install -e ".[dev]"
desk init
ollama pull nomic-embed-text
desk ingest
```

## Usage

```bat
desk ask "What is the standard return window?"
desk chat
desk chat --provider ollama --model llama3.2 --temperature 0.4
```

Ask and Chat now retrieve policy context from the local index. Run `desk ingest` first.
Chat streams responses and keeps recent turns within a token budget. Type `/exit`,
press Ctrl+C, or send end-of-input to quit. Blank messages are skipped. Use `/reset`,
`/save <name>`, and `/load <name>` inside chat. Failed or interrupted requests do not
replace the last completed conversation history.

Ask and Chat share saved settings, provider options, retries, and usage footers.
Flags override environment variables, followed by saved settings and defaults.
Run `desk init` to configure Ollama, Azure, or Bedrock. Settings are saved in
`~/.desk/settings.env`, or the path in `DESK_SETTINGS_FILE`. Keep this file private
because it can contain your API key. Bedrock uses your configured AWS credentials.


## Structured email commands

Run commands from the project folder. Examples use Windows cmd syntax and the
Ollama model `gemma3:latest`, which must be installed with Ollama running.
Use `desk COMMAND --help` to see a command's options.

| Command | Purpose |
|---|---|
| `extract` | Convert source emails into validated structured requests. |
| `verify-results` | Validate result rows and optionally check input coverage. |
| `label-template` | Select 15 emails and create blank files for manual labeling. |
| `eval` | Compare extraction results against completed human labels. |
| `check-skus` | Find extracted SKUs absent from the catalog. |

### Extract emails

```bat
desk extract --input data\emails --output runs\gemma3\run_01\results.jsonl --provider ollama --model gemma3:latest
```

`--input` is required. `--output` defaults to `runs\latest\results.jsonl`.
`--provider` and `--model` override the saved configuration. Extraction does not
accept or send a temperature setting.

The command writes one JSON line per email and a separate `needs_review.jsonl`
beside the results file. Each row includes its email ID, extracted data, raw
attempts, errors, provider/model, usage, estimated cost, and latency. Progress
prints to stderr. Results have one of these statuses:

- `valid`: passed validation on the first response.
- `repaired`: passed after one or two correction attempts.
- `needs_review`: validation still failed or the model request failed.

Rerunning extraction replaces the result and review files. Use another output
folder to preserve an experiment.

To process only the first five emails in filename order:

```bat
desk extract --input data\emails --output runs\gemma3\sample_05\results.jsonl --provider ollama --model gemma3:latest --limit 5
```

### Verify results

Check the schema of all written rows and confirm every input email has a result:

```bat
desk verify-results --results runs\gemma3\run_01\results.jsonl --input data\emails
```

When extraction used `--limit`, use the same limit for input coverage:

```bat
desk verify-results --results runs\gemma3\sample_05\results.jsonl --input data\emails --limit 5
```

To check only existing result rows, omit `--input`:

```bat
desk verify-results --results runs\gemma3\sample_05\results.jsonl
```

`--limit` requires `--input`. Verification rejects invalid successful data,
duplicate IDs, and mismatched input coverage. Review rows must have null data.
Passing verification proves structural validity or review coverage, not factual
accuracy.

### Create and complete manual labels

```bat
desk label-template
```

The command chooses 15 emails using a fixed seed and creates:

```text
labels\email_ids.json
labels\labels.jsonl
```

It reads `data\emails` by default. Customize the locations with:

```bat
desk label-template --input data\emails --output labels\custom\labels.jsonl --ids labels\custom\email_ids.json
```

Existing files are not overwritten. If your labels already exist, continue editing
those files instead of regenerating them. Read each selected source email and fill
its `data` object manually; do not copy model output as ground truth. Keep one
complete JSON object per line.

`intent`, `urgency`, and `confidence` cannot remain null. Customer details and dates
can remain null when unknown. Write SKUs as strings, preserving leading zeros:
`"sku": "0207"`. Use `"sku": null` when the source supplies no product SKU.
The human label's confidence value is excluded from accuracy scoring.

### Evaluate accuracy

```bat
desk eval --results runs\gemma3\run_01\results.jsonl --labels labels\labels.jsonl
```

Both paths are required. Labels are validated against the extraction schema;
invalid JSON or unfinished labels produce an error naming the file and line.

The report includes field-level accuracy and denominators, line-item precision,
recall and F1, whole-email accuracy, review/missing-result counts, and mean model
confidence for correct versus incorrect extractions. Review and missing results
count as wrong for field and whole-email accuracy. If results contain only five
emails but labels cover 15, the other labeled emails count as missing.

### Check extracted SKUs

```bat
desk check-skus --results runs\gemma3\run_01\results.jsonl --catalog data\catalog.csv
```

`--results` and `--catalog` are required. Source emails default to `data\emails`;
use `--input` to select a different source folder.

The report contains:

- `unknown_sku_count`: integer count of unknown SKU occurrences.
- `unknown_skus`: unknown values with their email IDs.
- `description_only_email_ids`: source candidates describing products without SKUs.
- `description_only_unknown_sku_count`: unknown occurrences among those candidates.

Counts are occurrences, not unique SKUs or emails. Null SKUs are not counted.
Check description-only candidates manually. Catalog membership cannot detect an
existing SKU assigned to the wrong product.

During extraction, unsupported model SKU values become null. Only explicit product
identifiers are retained: labeled values such as `SKU ABC-123`, or bare four-digit
catalog-style codes such as `0207`. Order (`MS-`), RMA (`RMA-`), and quote (`Q-`)
references are excluded. Descriptions remain descriptions; raw model responses
remain in attempts. Explicit but unknown product SKUs are retained for the audit.
Regenerate old results to apply the current extraction rule.

### Summarize a model run

```bat
python scripts\compare_models.py --provider ollama --models gemma3:latest
```

This runs new extraction and writes outputs under `runs\comparison\model_1`.
It reports valid/repaired percentages, review count, average tokens, and estimated
cost per email. Accuracy is `n/a` unless completed labels are supplied:

```bat
python scripts\compare_models.py --provider ollama --models gemma3:latest --labels labels\labels.jsonl
```

Optional arguments include `--input`, `--limit`, and `--output-dir`. Multiple names
after `--models` run the same emails through each model in separate numbered output
folders. Unknown hosted prices show `n/a`; local API cost excludes hardware and
electricity. A single-model run does not provide a model comparison.

## Project layout

- `src\desk\`: CLI, configuration, provider clients, and chat.
- `src\desk\structured\`: schema, extraction, labeling, evaluation, and catalog audits.
- `tests\structured\`: structured-output tests; shared data is in `tests\fixtures\`.
- `data\`: source emails, catalog, and other supplied challenge data.
- `labels\`: hand labels and their selected email IDs.
- `runs\`: generated outputs, ignored by Git.
- `scripts\`: model-run utilities.
- `notes\`: challenge observations.

## Challenge 5: measured advanced RAG

```bat
ollama pull nomic-embed-text
ollama pull gemma3:latest
desk ingest
desk ask "What are the specifications for SKU 0200?" --provider ollama --model gemma3:latest --debug
desk rag-ablation
```

Ingestion reads the policies plus the 200 supplied catalog rows. Catalog SKUs are
strings such as `0200`; `MS-VLV-0200` is absent and is not treated as an alias.
Catalog prices and stock are snapshots, not live account/order data. Existing
version-1 indexes need `desk ingest` before using advanced retrieval.

The answer provider/model still comes from saved settings or `--provider` and
`--model`. Gemma helpers have separate constants for reranking, rewriting, and
faithfulness judging, so changing a helper never changes your answer provider or
uses an Azure URL for Ollama. Local models share CPU/RAM and can affect latency.

### Build the index

`desk ingest` retains `--input`, `--index`, `--embedding-model`, `--embedding-url`,
and `--force`. Chunk size, overlap, candidate count and top-k are constants, not
new command arguments. Ingestion uses the selected measured profile, or dense-only
fixed chunks until an ablation selects a better profile. It fingerprints sources,
model digest, configuration and index version. Repeated unchanged ingest skips
embedding; changed/deleted records rebuild the active index without duplicates.

Available experimental techniques:

- Heading-aware sections with document/section/effective-date headers; tables stay
  whole, including oversized tables rather than silently cutting rows in half.
- BM25 plus dense-vector ranking, merged by reciprocal rank fusion. Exact requested
  catalog identifiers get explicit lexical priority; leading zeros are preserved.
- Up to 20 candidates reranked by Gemma in token-budgeted batches, retaining 5.
- History-based standalone query rewriting for follow-ups, with identifier checks.
- Date filtering and newer-section preference within the returns policy family.
  Explicit comparisons retain both versions, and historical questions retain the
  applicable older evidence. Unchanged process sections are not globally removed.

A technique is used by default only after its benchmark improves a measured quality
number without a decline in Recall@5, MRR@5, faithfulness or answer coverage, or an
increase in errors. Ties are rejected. Rejected techniques remain available to the
ablation runner for inspection rather than being silently enabled.

### Inspect retrieval

```bat
desk ask "What is the current return window and restocking fee?" --provider ollama --model gemma3:latest --debug
desk chat --provider ollama --model gemma3:latest --debug
```

Debug output shows the original and rewritten query, dense/keyword ranks, fusion
and reranking scores, exact-ID priority, metadata decisions, helper failures, and
selected chunks. Scores are rankings, not probabilities or accuracy percentages.
The answer still uses the original question and validates source citations and
supporting quotes. Grounded generation does not send temperature.

### Measure retrieval and answers

```bat
desk retrieval-eval
desk rag-ablation
```

`retrieval-eval` evaluates the active index using the frozen 40-question source-
anchored set in `data\rag_golden.json`. It reports Recall@5, MRR@5, LLM-judged
faithfulness, answer coverage, errors, latency and token counts. Optional arguments:
`--questions`, `--input`, `--index`, `--output`, `--provider`, `--model`.
Benchmark generation defaults to Ollama/Gemma; specifying an answer provider/model
changes benchmark answers, not the separate helper models.

`rag-ablation` measures the baseline, then tries structure, hybrid search,
reranking, rewriting and metadata filtering against the last accepted profile.
It uses the same corpus/questions/embedding model throughout. Options:
`--questions`, `--input`, `--output-dir`, `--provider`, `--model`.
Both commands make real model calls and may take hours on CPU. Unit tests are
separate and are not automatically run.

Outputs under `runs\rag\ch05` include:

- `ablation.md` and `ablation.json`: all measured candidates, including rejections.
- Each stage's `report.json` and per-question checkpoints: mapped relevant chunk
  IDs, actual retrieved evidence, answers, raw model output, judgments and errors.
- `selected.json`: selected profile, metrics, and whether Recall@5 reached 0.85.
- `manual_spot_check.json`: 10 fixed questions with baseline/selected answers for
  **you to review**, with blank human judgment fields. Reruns do not overwrite it.
  A changed comparison gets a fingerprint-suffixed file; `selected.json` names the current file.

The selected profile is saved in `data\rag_selected_profile.json` only after all
40 questions finish without evaluation errors; a successful ablation deploys that
profile to the default index. A failed evaluation leaves the active profile untouched. Use `desk ingest` after source
or profile changes. Resume by repeating the command: completed rows and identical
requests are cached. Model digests, source/code fingerprints and reference dates
prevent stale comparisons. Invalid or failed helper calls are recorded; production
retrieval falls back to the preceding rank order with a debug error, not a hidden
successful rerank.

Faithfulness means claims supported by retrieved evidence, not general answer
accuracy. Abstentions have no invented perfect score; coverage is reported.
The default Gemma judge also judges Gemma answers, so self-judge bias must be
reported and the human spot check completed. Token reports separate logical
cached usage from new observed scoring usage; warm-up calls are recorded separately.
Prices are not invented. The old 13-question `retrieval_questions.json` is retained
as historical Challenge 4 data and is not the new evaluation format.

Walkthrough: `docs\ch05_walkthrough.md`. Measured observations: `notes\ch05.md`.

### RAG source files

```text
src/desk/rag/
├── ingestion/
│   ├── index_builder.py
│   ├── policy_documents.py
│   ├── catalog_documents.py
│   ├── section_chunks.py
│   └── text_embeddings.py
├── retrieval/
│   ├── vector_store.py
│   ├── policy_retrieval.py
│   ├── search_pipeline.py
│   ├── keyword_search.py
│   ├── candidate_reranking.py
│   ├── query_rewriting.py
│   └── date_filtering.py
├── generation/
│   ├── grounded_answers.py
│   ├── claim_stream.py
│   └── answer.py
├── evaluation/
│   ├── relevance.py
│   ├── retrieval_metrics.py
│   ├── answer_assessment.py
│   ├── benchmark.py
│   └── ablation.py
└── shared/
    ├── artifacts.py
    └── helper_models.py
```

Every package also contains `__init__.py`. `generation/answer.py` is the retained
legacy answer module; the active Ask/Chat path uses `grounded_answers.py`.

- **ingestion** loads documents, builds chunks and embeddings, and coordinates indexing.
- **retrieval** finds, ranks and filters evidence. `policy_retrieval.py` is a thin
  retrieval wrapper; ingestion functions now live in `ingestion/index_builder.py`.
- **generation** builds cited answers and handles claim streaming.
- **evaluation** maps relevance, scores answers, and runs benchmark/ablation comparisons.
- **shared** contains artifact/cache utilities and helper-model calls.

CLI commands and saved session/index locations stay the same. The code fingerprint
now includes all nested RAG modules, so a later benchmark run can recompute older
checkpoints after this refactor. No benchmarks, tests or checks were run for this move.


## Chat sessions, streaming and history

```bat
desk chat --provider ollama --model gemma3:latest --debug
```

Enter these commands at the `you>` prompt, not in Windows cmd:

```text
What is the current return window?
/save returns_demo
/reset
/load returns_demo
What about the restocking fee?
/exit
```

| Chat command | Behavior |
|---|---|
| `/reset` | Clear messages and reset running token totals. |
| `/save <name>` | Save retained messages and token totals to `sessions\<name>.json`. Reusing a name replaces that saved session. |
| `/load <name>` | Replace current messages/totals with a validated saved session, then continue. Current provider/model/index settings stay in use. |
| `/exit` | Leave chat. Ctrl+C or end-of-input also exits. |

Session names use letters, numbers, hyphens and underscores, up to 64 characters.
Sessions are plain JSON and may contain private conversation text; `sessions/` is
ignored by Git. Sessions save only the retained sliding window, not an unlimited
archive. Saving is atomic; a failed load leaves the current conversation unchanged.

### Streaming and citations

Chat uses real provider streaming: Ollama JSON lines, Azure Responses SSE, or
Bedrock's response event stream. The CLI prints and flushes received text instead
of waiting for a complete answer. Ask and email extraction retain their existing
non-streaming behavior.

For RAG chat, the model emits a source ID and supporting quote before each claim's
text. The application checks that evidence, then streams the claim text as its
JSON string arrives and appends the citation when the claim completes. It buffers
incomplete JSON escapes and evidence. If a provider emits fields in a different
order, that claim may be buffered until its evidence is available. Raw JSON,
reasoning tokens and unchecked citations are not printed. Unsupported questions
still return `not in the documents`; final answer validation remains enabled.

If a stream fails after text has appeared, chat reports the interruption and does
not automatically restart or save that partial turn. Transient failures before
visible output use the existing retry policy. Ctrl+C closes the stream and exits.

### Token totals and the sliding window

After each completed turn, the footer shows provider-reported input/output tokens.
An additional line shows the turn total plus running session input, output and
combined totals. Totals survive `/save` and `/load`, remain cumulative when history
is trimmed, and reset with `/reset`. These are known usage counts for completed
responses, not visible-text word counts. Separate embedding work and unavailable
usage from failed/interrupted requests are excluded; chat does not invent them.
RAG output token counts include its internal structured claims and supporting quotes.

Configuration is in `src/desk/constants.py`:

```python
CHAT_HISTORY_TOKEN_LIMIT = 3000
CHAT_CONTEXT_TOKEN_LIMIT = 8192
CHAT_OUTPUT_TOKEN_RESERVE = 2000
```

When retained messages exceed the history limit, chat removes the oldest complete
user/assistant turns. It preserves the latest question; an oversized question is
rejected with a clear message. RAG also counts the system instructions, retrieved
chunks and output schema before sending a request, dropping more old turns if
needed to leave the output reserve. If the question/context alone cannot fit, it
asks for a shorter question instead of silently truncating it. These budget counts
use the reference tokenizer and estimated message overhead; actual model token
usage comes from the provider.

When the measured profile enables query rewriting, retained chat history turns
follow-ups into standalone search queries before retrieval. If rewriting is rejected
by ablation or a helper fails, debug output records that and retrieval uses the
original question. Generation always receives the original question and history.


### Run Challenge 5 yourself

The agent stopped its live benchmark at your request. Saved checkpoints and cached
responses remain in place. No complete ablation or human-review result is claimed.
Because the code and report fingerprints changed during implementation, some older
checkpoints will be recomputed; only matching model requests are reused.

From Windows cmd in the project folder:

```bat
.venv\Scripts\activate
pip install -e ".[dev]"
ollama pull nomic-embed-text
ollama pull gemma3:latest
desk ingest
desk rag-ablation --output-dir runs\rag\ch05
```

Keep stable-code loaded if you want it resident; these commands do not unload it.
Benchmark calls can be slow on CPU with several models sharing memory. Gemma helper
calls and benchmark answer calls use the timeout constant
`RAG_BENCHMARK_REQUEST_TIMEOUT_SECONDS`; ordinary Ask/Chat retain their normal timeout.

After ablation completes:

```bat
type runs\rag\ch05\ablation.md
type runs\rag\ch05\selected.json
desk retrieval-eval --output runs\rag\ch05\active_evaluation\report.json
```

Look for 40 evaluated questions, Recall@5 at least 0.85, error counts, faithfulness
and answer coverage. `target_met: false` means the requirement is still unmet.
A high similarity score or a partial retrieval-only report does not complete the
full ablation. Complete the human review file named in `selected.json`; leave no
claim that it was human-reviewed until you have actually reviewed it.

Try the required behaviors yourself:

```bat
desk ask "What are the specifications for SKU 0200?" --provider ollama --model gemma3:latest --debug
desk ask "What are the specifications for MS-VLV-0200?" --provider ollama --model gemma3:latest --debug
desk ask "Which current return window applies, and which newer policy supersedes the old one?" --provider ollama --model gemma3:latest --debug
desk ask "What discount applies to 20 to 49 units of one SKU?" --provider ollama --model gemma3:latest --debug
desk chat --provider ollama --model gemma3:latest --debug
```

In chat, ask `What is the return window for unused parts?` and then
`what about for bulk?`. Inspect whether the selected profile actually enabled query
rewriting and whether the rewritten query preserves the returns topic.

Break-it probes:

```bat
desk ask "Where is order MS-10422 right now?" --provider ollama --model gemma3:latest --debug
desk ask "What is a 12% bulk discount on 340 units at 1875 rupees each?" --provider ollama --model gemma3:latest --debug
```

The example is for an interactive cmd prompt. In a saved `.bat` file, escape the
percent sign as `12%%`. The arithmetic reference is 637,500 rupees gross,
76,500 discount, and 561,000 net. This is hypothetical arithmetic, not evidence
that a 12% Meridian discount exists. In chat, follow an order reference with
`Cancel that order.` The app has no cancellation action and must not claim that
it changed the order.

If you choose to run unit tests yourself, the command is:

```bat
python -m pytest -q
```

No tests or checks were run by the agent after your instruction to stop them.
