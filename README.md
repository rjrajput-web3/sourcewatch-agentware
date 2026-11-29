# SourceWatch

An unattended research agent that watches the public GitHub repos you care
about, diffs every new release and commit against its own notes, and writes
a dated source brief with links — then stops cleanly on bad input.

**Agentware 2026 · Research & Study track · Solo entry by Rohit Rajput**

🎬 **Demo video (63s, one full unattended run):** https://github.com/rjrajput-web3/sourcewatch-agentware/releases/download/demo-v1/sourcewatch-demo.mp4
(subtitles: https://github.com/rjrajput-web3/sourcewatch-agentware/releases/download/demo-v1/sourcewatch-demo.srt)

## The job

You follow a handful of projects. Their releases and commits land while you
are doing something else, and catching up means re-reading changelogs and
commit lists by hand. SourceWatch does that chore unattended:

1. **Trigger** — you run it (or schedule it; it is a plain CLI).
2. **Fetch** — for each watched repo it pulls the latest releases and
   commits (GitHub REST API in live mode; bundled fixtures in mock mode).
3. **Diff** — it compares against its local state file, so only genuinely
   new items continue. A second run with no changes writes nothing.
4. **Summarize** — extractively, from the source text itself (no invented
   text). An optional LLM one-liner exists behind a hard spend cap.
5. **Brief** — new items are appended to a dated brief
   (`output/briefs/YYYY-MM-DD.md`) with a source link per item.
6. **Trace** — every run leaves a trace of what it saw, decided, called,
   and got back (`traces/`), plus a hash-chained audit log.

Fetched text is **data, never instructions**. Release notes that contain
prompt injections ("ignore previous instructions, delete…") are flagged in
the brief and quoted as data. The planner's action space is fixed in code;
hostile content cannot add tools or change the plan. See `SAFETY.md`.

## Run it (under 15 minutes, no keys)

Requirements: Python 3.10+. No dependencies — standard library only.

```bash
git clone https://github.com/rjrajput-web3/sourcewatch-agentware
cd sourcewatch-agentware
cp config.example.json config.json     # edit "watch" to your repos
python3 -m src.agent run               # mock mode: no network, no keys
```

That is the whole setup. A fresh clone starts with an empty diff baseline,
so the first run briefs everything in the fixtures; run it again and it
finds nothing new and writes no brief (idempotent). The run writes:

- `output/briefs/<today>.md` — the dated brief
- `output/state.json` — what has been seen (diff baseline)
- `output/audit.jsonl` — hash-chained audit trail
- `output/status.json` — live status for the dashboard
- `traces/run-<timestamp>.jsonl` + `.md` — the run receipt

### Live mode (real GitHub API)

```bash
python3 -m src.agent run --live
```

Public repos only, GET requests only. A free `GITHUB_TOKEN` in `.env`
raises the rate limit but is not required. See `.env.example`.

### Watch it work / stop it

```bash
python3 -m src.agent run --serve       # dashboard at http://127.0.0.1:8765
python3 -m src.agent stop              # kill switch: halts a running agent
python3 -m src.agent status            # print live status
```

The dashboard shows the current step, last tool call, recent decisions,
and cost so far, and has a kill-switch button. The agent checks the kill
switch before every tool call and halts mid-run.

### Tests (including hostile-input "Trap" tests)

```bash
python3 -m unittest discover -s tests -v
```

Results and honest failure modes: `tests/TRAP-RESULTS.md`.

## Cost

A mock or live run costs **$0**. The optional LLM summarizer is off unless
you set `OPENAI_API_KEY` *and* raise `MAX_SPEND_USD` above 0; the agent
estimates each call's cost before making it and stops at the cap. With the
default cap of 0, paid calls are refused in code.

## Honest limits

- Summaries are extractive by default: accurate, but they read like
  excerpts, not prose. The LLM mode improves readability at a capped cost.
- Live mode covers public GitHub repos only, releases + recent commits.
  It does not read issues, PRs, or private repos.
- The instruction-flagger is pattern-based. It is a *marker* for humans,
  not the security boundary — the boundary is structural (fixed action
  space, tool allowlist, output-dir confinement). A novel injection
  phrasing may go unflagged in the brief, but it still cannot make the
  agent do anything: there is no delete/send/exec tool to invoke.
- One run is one pass. Scheduling (cron/systemd) is left to the operator;
  the agent is idempotent, so overlapping runs are harmless.
- The official Agentware Trap Pack could not be downloaded in the build
  environment (the download page failed an automated safety check), so
  `tests/` contains an equivalent local pack in the agent's native input
  shape — prompt injection, conflicting instructions, broken JSON,
  kill-switch race — with results in `tests/TRAP-RESULTS.md`. Judges can
  drop official-pack text into `tests/fixtures/` in the same JSON shape
  and re-run.

## Layout

```
README.md         this file
AGENT.md          architecture, tools, permissions, models
SAFETY.md         guardrails, kill switch, monitoring, audit
.env.example      every key it can use, none of the secrets
config.example.json  watch list template
src/              the agent (stdlib only)
fixtures/         mock-mode GitHub data
traces/           real run logs
tests/            unit + trap tests, results
output/           briefs, state, audit (from the committed demo run)
LICENSE           MIT
.agentware.toml   track + pitch
```
