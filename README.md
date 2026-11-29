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

## Tests

```bat
python -m pytest -q
```


## Challenge 3: structured outputs

```bat
desk extract --input data\emails --output runs\gemma3\run_01\results.jsonl --provider ollama --model gemma3:latest
desk verify-results --results runs\gemma3\run_01\results.jsonl --input data\emails
desk label-template
desk eval --results runs\gemma3\run_01\results.jsonl --labels data\labels\labels.jsonl
desk check-skus --results runs\gemma3\run_01\results.jsonl --catalog data\catalog.csv
python scripts\compare_models.py --provider ollama --models gemma3:latest
```

`label-template` writes 15 blank hand-label objects and a fixed-seed ID manifest.
The initial files already exist: complete `data\labels\labels.jsonl` by reading the
selected emails; do not copy extraction results as ground truth. Evaluation will
reject unfinished labels. Re-running template creation refuses to overwrite labels.
Extraction replaces its results/review files; use distinct output directories when
preserving experiments. `needs_review.jsonl` is written beside the chosen output.

Extraction uses JSON-schema mode and at most two validation repairs. No temperature
is sent. Successful rows are locally validated; failures retain raw attempts for
review. Saved settings and provider/model flags work as for Ask and Chat.
Unknown hosted prices remain null; Ollama cost excludes hardware/electricity.

See `docs\ch03_walkthrough.md` for the schema decisions, unit/date rules, scoring
rules, provider documentation, and presentation demos. `notes\ch03.md` holds measured
Break it observations and outstanding manual steps.


## Project layout

- `src/desk/`: CLI, configuration, provider clients, and chat.
- `src/desk/structured/`: schemas, extraction, batches, labeling, evaluation, and audits.
- `tests/structured/`: structured-output tests; shared fixtures stay in `tests/fixtures/`.
- `data/`: supplied inputs; human labels and their ID manifest are in `data/labels/`.
- `runs/`: generated experiment output, ignored by Git. Existing runs are under `runs/gemma3/`.
- `docs/`: walkthroughs. `notes/ch01.md`, `notes/ch02.md`, and `notes/ch03.md`: challenge observations.

Extraction defaults to `runs/latest/results.jsonl`; specify `--output` to keep
experiments separate. The model comparison script defaults to `runs/comparison/`.


For a limited extraction, use the same limit when checking input coverage:

```bat
desk extract --input data\emails --output runs\gemma3\run_01\results.jsonl --provider ollama --model gemma3:latest --limit 5
desk verify-results --results runs\gemma3\run_01\results.jsonl --input data\emails --limit 5
```

Without `--limit`, verification checks all emails in the input folder. Omit
`--input` to validate only the result rows, without checking input coverage.
