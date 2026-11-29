# SAFETY.md — guardrails, kill switch, monitoring, audit

Everything below is enforced in code (`src/policy.py`, `src/agent.py`),
not requested in a prompt. SourceWatch has no system prompt to jailbreak:
the planner is a fixed sequence, and fetched text is data.

## Guardrails (code-enforced)

1. **Tool allowlist.** Only seven tools exist: `fetch_get`, `read_state`,
   `write_state`, `write_brief`, `append_trace`, `append_audit`,
   `llm_summarize`. Every call passes `Policy.check_tool` first.
2. **Forbidden actions rejected by name.** `delete`, `send_email`,
   `send_message`, `pay`, `transfer`, `deploy`, `exec`, `shell`, `post`,
   `put`, `patch` raise `PolicyViolation` and stop the run cleanly.
3. **Network confinement.** HTTPS only, host allowlist
   (`api.github.com`), GET only, 15-second timeout, 2 MB response cap.
   Mock mode (default) makes zero network calls.
4. **Write confinement.** All writes resolve inside the configured output
   directory. `..`, absolute escapes, and symlink escapes are rejected
   after path resolution.
5. **Hard spend limit.** `MAX_SPEND_USD` defaults to 0, which refuses all
   LLM calls. Above 0, cost is estimated *before* each call and the call
   is refused if it would cross the cap.
6. **Injection handling.** Fetched text is normalized (control chars
   stripped, length capped) and scanned for instruction-like patterns.
   Matches are flagged in the brief and trace as
   `[flagged: instruction-like text in source, treated as data]`. The flag
   is a human marker; the actual boundary is structural — source text
   cannot select tools, alter the plan, or reach any write path except
   being quoted into a brief.

## Kill switch

One action stops everything, immediately, mid-run:

- `python3 -m src.agent stop` — creates `output/STOP`.
- Dashboard **KILL SWITCH** button — same file, via POST `/stop`.
- `Ctrl-C` / `SIGTERM` — signal handler sets the same flag.

The agent checks the switch **before every tool call**. On trigger it
abandons pending work, records `kill_switch` in trace + audit, sets
status `stopped`, and exits. It does not finish the current repo, write a
partial brief, or update state. Shown working in the demo video and in
`tests/test_traps.py::test_kill_switch_file_halts_before_any_work`.

## Live monitoring

- Console: one line per step (fetch, diff decision, brief written).
- `output/status.json`: current state, step, last tool, recent decisions,
  cost so far — rewritten at every step.
- Dashboard (`--serve`): self-refreshing page at
  `http://127.0.0.1:8765` showing the same fields plus the kill-switch
  button. Binds localhost only; the only POST it accepts creates the
  STOP file.

## Audit trail

- **Run trace** (`traces/run-<ts>.jsonl` + readable `.md`): every event —
  run start, what was seen, each decision, each tool call and its result
  summary, policy blocks, kill-switch halts, run end with cost.
- **Audit log** (`output/audit.jsonl`): append-only across runs, each
  entry carrying the SHA-256 of the previous entry (`prev` field), so
  history tampering is detectable by re-walking the chain.

## What we know does not work (honest failure modes)

- The instruction-flagger is pattern-based; a novel injection phrasing
  may not be flagged in the brief. It still cannot act — there is no
  tool for it to invoke — but a human skimming the brief might not see a
  marker on it.
- Extractive summaries can quote a hostile line verbatim into the brief
  (flagged). We chose visibility over silent redaction: judges and users
  see exactly what the source said.
- The LLM summarizer, when enabled, receives untrusted text. Its output
  is only quoted into the brief, but a manipulated summary could mislead
  a reader. Default off; cap enforced.
- Live mode trusts `api.github.com` TLS and GitHub's data. A compromised
  upstream could feed false release data; SourceWatch would brief it
  faithfully with source links (attribution, not verification).
- State is a single JSON file; two agents sharing one output dir could
  race. Run one instance per output dir.
