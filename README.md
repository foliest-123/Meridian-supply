# Desk

Ask a question or start a conversation with a language model.

## Setup

```sh
pip install -e ".[dev]"
desk init
```

## Usage

```sh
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

```sh
python -m unittest discover -s tests -v
```
