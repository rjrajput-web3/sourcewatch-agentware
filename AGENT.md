# AGENT.md — architecture, tools, permissions, models

## Track

**Research & Study.** SourceWatch watches sources a researcher cares about
(public GitHub repos), checks new items against what it already holds
(local state), files them with notes into a dated brief, and keeps a full
trace — the track's example run, done narrowly and completely.

## Architecture

```
trigger (CLI run / cron)
        │
        ▼
┌────────────────┐   check before every tool call   ┌──────────────────┐
│  Planner       │ ───────────────────────────────▶ │  Policy gate     │
│  (fixed plan   │                                  │  allowlist,      │
│   in code)     │ ◀─────────────────────────────── │  host allowlist, │
└───────┬────────┘        allow / PolicyViolation   │  write confine,  │
        │                                           │  spend cap       │
        ▼                                           └──────────────────┘
┌────────────────┐        ┌────────────────┐        ┌──────────────────┐
│  Tools         │        │  Kill switch   │        │  Tracer + Audit  │
│  fetch_get     │        │  STOP file +   │        │  JSONL trace,    │
│  read/write    │        │  SIGINT/SIGTERM│        │  hash-chained    │
│  state, brief  │        │  checked per   │        │  audit log       │
│  llm_summarize │        │  tool call     │        └──────────────────┘
└────────────────┘        └────────────────┘
        │
        ▼
┌────────────────┐        ┌────────────────┐
│  Data source   │        │  Monitor       │
│  Mock fixtures │        │  status.json + │
│  or GitHub API │        │  local dash-   │
│  (GET only)    │        │  board + stop  │
└────────────────┘        └────────────────┘
```

The plan is a fixed sequence in `src/agent.py`: load state → per repo
(fetch → diff → summarize → collect) → write brief → write state → end.
Fetched content never enters the control flow; it is summarized and quoted
as data. There is no code path by which source text can select a tool.

## Tools (the complete list)

| Tool | What it does | Constraints |
| --- | --- | --- |
| `fetch_get` | HTTP GET for releases/commits | https only, host allowlist (`api.github.com`), 15s timeout, 2 MB cap |
| `read_state` | Read `output/state.json` | output dir only |
| `write_state` | Persist seen-ids | output dir only, path-checked |
| `write_brief` | Append dated brief entry | output dir only, path-checked |
| `append_trace` | Append run trace events | traces dir |
| `append_audit` | Append hash-chained audit entries | output dir only |
| `llm_summarize` | Optional one-line LLM summary | off unless key set **and** `MAX_SPEND_USD` > 0; cost estimated pre-call |

There is deliberately **no** delete, send, pay, deploy, shell, or generic
HTTP tool. The policy layer also rejects those names explicitly, so a
hostile input asking for them gets a clear logged refusal.

## Permissions

- Filesystem: read fixtures/config; write only inside the configured
  output dir (default `output/`) and `traces/`. Path traversal is checked
  with resolved paths.
- Network: outbound HTTPS GET to `api.github.com` only (live mode). Mock
  mode makes no network calls at all. The dashboard binds `127.0.0.1`.
- Credentials: none required. Optional `GITHUB_TOKEN` (rate limit only)
  and optional LLM key, both from `.env`, never committed.
- Money: $0 by default and by construction — the only paid path is the
  optional LLM summarizer, refused while `MAX_SPEND_USD=0`.

## Models used

- **Default: none.** Summarization is extractive (first meaningful lines
  of the source text), deterministic, $0.
- **Optional:** any OpenAI-compatible chat endpoint (`LLM_BASE_URL`,
  `LLM_MODEL`, default `gpt-4o-mini`) for one-line summaries, behind the
  spend cap, with extractive fallback on any failure. The system prompt
  instructs the model to treat source text as untrusted data — but the
  real boundary is that the model's output is only ever *quoted into a
  brief*; it cannot call tools.
- Build-time AI tools: this project was built with an AI coding agent
  during the 72-hour window, as the brief expects.

## Failure behavior (by design)

- One repo's fetch fails (network, broken JSON, missing fixture) → logged,
  that repo skipped, run continues.
- Policy violation → run stops cleanly, status `policy_blocked`, trace +
  audit record the reason.
- Kill switch (STOP file / signal / dashboard button) → halts before the
  next tool call; pending work is abandoned, not finished.
- LLM failure or cap reached → extractive fallback, logged.
