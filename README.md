# Desk

Ask a question or start a conversation with a language model.

## Setup

```bat
pip install -e ".[dev]"
desk init
```

## Usage

```bat
desk ask "your question"
desk chat
desk chat --provider ollama --model llama3.2 --temperature 0.4
```

Chat remembers previous turns in memory until you exit. Type `/exit`, press
Ctrl+C, or send end-of-input to quit. Blank messages are skipped. If a request
fails, its question is removed from history so you can try again.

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