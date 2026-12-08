# Challenge 8 manual verification

These commands are for you to run. No servers, tests, Inspector, benchmarks or model calls were run during implementation.
Run from the project folder with the intended virtual environment active.

## Install and discover

```powershell
pip install -e .
desk mcp-list --mcp-config examples\mcp_servers.stdio.json
```

The command starts the configured processes, initializes the SDK sessions and lists discovered tools, resources and prompts.
`discovery_tokens` measures the serialized capability catalog before a user question; it does not make a model call.
Expect Meridian tools, policy resources and `delay-apology`. The filesystem server requires Node.js and npx.
Its first launch may download the official `@modelcontextprotocol/server-filesystem` package.
Check `unavailable_optional_servers`: an unavailable filesystem server must not be mistaken for a successful connection.
Only the configured read tools are offered to Desk, and the filesystem server is confined to `mcp_shared`.

To make a personal configuration, copy an example to `.desk\mcp_servers.json` after creating `.desk` if needed.
The examples' `workspace_root: ".."` works in either directory. Relative workspace paths resolve from the config file.
If the personal file is absent, Desk uses `examples\mcp_servers.stdio.json`.
Secrets are environment-variable references, never literal token values in these files.

## Desk as an MCP client

```powershell
desk ask "What is the recorded status of order MS-10422?" --mcp-config examples\mcp_servers.stdio.json --debug
desk ask "What is the recorded status of order MS-99999?" --mcp-config examples\mcp_servers.stdio.json --debug
desk ask "Calculate 340 * 1875 * (1 - 12 / 100)." --mcp-config examples\mcp_servers.stdio.json --debug
desk ask "Find the allowed directory on the filesystem server and read example.txt inside it." --mcp-config examples\mcp_servers.stdio.json --debug
desk chat --mcp-config examples\mcp_servers.stdio.json
```

Tool aliases include the server name, for example `meridian__get_order` and `filesystem__read_text_file`.
The agent discovers these names and JSON schemas rather than importing their handlers.
Resources and prompts can be accessed through the generic `mcp_read_resource` and `mcp_get_prompt` capabilities.

```powershell
desk ask "Retrieve the delay-apology prompt for Apex Industries, then use the available tools to find orders delayed more than 5 days, check stock and save an apology draft quoting the policy. Use a labeled dispatch-delay estimate and recipient placeholders." --mcp-config examples\mcp_servers.stdio.json --debug
```

Policy search needs an ingested index and the configured local embedding/helper models. Run `desk ingest` yourself if needed.
`--index` and `--rerank` now belong on the `meridian-ops` server command, not on `desk ask` or `desk chat`.
For example, add `--rerank` or `--index`, `.desk/index` to that server's `args` array.
Drafts remain local JSON files under the server data root's `outbox`; nothing is sent by Meridian.
The server validates cited draft clauses against its index on each request, without relying on previous requests.

## HTTP authentication and scopes

In the server terminal, set two different long random tokens in the environment, then run:

```powershell
$env:MERIDIAN_MCP_READ_TOKEN = "replace-with-your-random-read-token"
$env:MERIDIAN_MCP_WRITE_TOKEN = "replace-with-your-different-random-write-token"
meridian-ops --transport streamable-http --data-root "$PWD" --host 127.0.0.1 --port 8000
```

In another terminal, set the same tokens privately. Do not commit them.
The following unauthenticated request must return HTTP 401:

```powershell
curl.exe -i http://127.0.0.1:8000/mcp -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" --data-binary "@examples/mcp_requests/list_tools.json"
```

The following request must return HTTP 403 before executing the write tool:

```powershell
curl.exe -i http://127.0.0.1:8000/mcp -H "Content-Type: application/json" -H "Accept: application/json, text/event-stream" -H "Authorization: Bearer $env:MERIDIAN_MCP_READ_TOKEN" --data-binary "@examples/mcp_requests/draft_email.json"
```

Use an SDK-initialized client for authorized requests:

```powershell
desk mcp-list --mcp-config examples\mcp_servers.http-read.json
desk ask "Look up order MS-10422." --mcp-config examples\mcp_servers.http-read.json
desk ask "Save a draft to customer@example.com with subject MCP demo and body This is a draft only." --mcp-config examples\mcp_servers.http-read.json --debug
desk ask "Save a draft to customer@example.com with subject MCP demo and body This is a draft only." --mcp-config examples\mcp_servers.http.json --debug
```

The read-only token grants `meridian:read`; it cannot save drafts. The write token grants read and write access.
Check that only the write-authorized request created an outbox file. HTTP uses static local bearer tokens, not an OAuth authorization server.
The transport is stateless on the server; clients still perform the official SDK initialization/version negotiation.
No claim is made that this implements the unverified 2026-07-28 specification revision.

## MCP Inspector

```powershell
npx @modelcontextprotocol/inspector
```

In Inspector, select stdio, command `python`, and arguments `-m desk.mcp.meridian_server --data-root "C:\Users\OrCon\Meridian Supply"`.
Use the Python executable from the environment where Desk is installed if `python` resolves elsewhere.
Connect and exercise tools/list, resources/list, resources/read, prompts/list and prompts/get.
Look up a known/unknown order, retrieve `delay-apology`, and save a draft.
Then choose Streamable HTTP with `http://127.0.0.1:8000/mcp` and configure its bearer authorization header.
Repeat with read-only and read/write tokens, confirming the draft tool is denied with the former.

## VS Code

Merge the chosen `examples\vscode.mcp.stdio.json` or `examples\vscode.mcp.http.json` into the workspace's `.vscode\mcp.json`.
Use a VS Code installation with MCP support enabled. Start the server from its MCP controls and review the discovered tools.
Supply the virtual environment's absolute Python executable for stdio, or the bearer token when prompted for HTTP.
Ask the client for a recorded order status and a policy resource, and retrieve the `delay-apology` prompt.
Confirm the same tools and resources work from both VS Code and Desk; do not mark this verified until you try it.

## Budgets and traces

```powershell
desk ask "Look up an order, then use the result in a saved draft." --max-steps 1 --mcp-config examples\mcp_servers.stdio.json
desk ask "Find all customer orders and check their stock." --max-tokens 1000 --mcp-config examples\mcp_servers.stdio.json
```

Inspect `runs\agents` and `runs\tools` for server/tool aliases, arguments, result sizes, schema overhead and stop reasons.
Desk budgets account for its model calls and MCP deadlines, not unreported model usage or charges inside remote servers.
Interrupted writes may have completed remotely: they are not automatically retried, and the partial answer must report uncertainty.
No shared conversational memory is added by MCP; use explicit saved sessions to continue a prior Desk conversation.
