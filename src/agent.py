"""SourceWatch agent — planner + CLI.

One unattended run:

1. Load the watch list and local state (what was seen last run).
2. For each watched repo: fetch releases + commits (mock fixtures by
   default; live GitHub API with ``--live``).
3. Diff against state → only genuinely new items continue.
4. Summarize each new item (extractive; optional spend-capped LLM).
5. Append a dated entry to today's brief, save state, write the trace.

The plan is fixed in code. Fetched content is data: it can be quoted into
a brief, never obeyed. Every tool call passes the policy gate and the
kill-switch check first. Bad input stops that repo cleanly; a policy
violation stops the whole run cleanly. Nothing is ever deleted, sent, or
paid — those tools do not exist here.

Usage:
    python3 -m src.agent run [--live] [--serve] [--delay SECONDS]
    python3 -m src.agent stop      # kill switch: halt the running agent
    python3 -m src.agent status    # print live status.json
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .github_client import FetchError, LiveGitHub, MockGitHub
from .monitor import Monitor, serve_dashboard
from .policy import PolicyViolation, load_policy
from .sanitize import flag_instruction_like
from .summarize import extractive_summary, llm_summary
from .trace import AuditLog, Tracer, utcnow

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT / "config.json"
EXAMPLE_CONFIG = ROOT / "config.example.json"
DEFAULT_FIXTURES = ROOT / "fixtures"
DEFAULT_TRACES = ROOT / "traces"

_stop_requested = False


def _signal_handler(signum, frame):  # noqa: ARG001
    global _stop_requested
    _stop_requested = True


class KillSwitch(Exception):
    pass


def load_config(path: Path | None) -> dict:
    chosen = path or (DEFAULT_CONFIG if DEFAULT_CONFIG.exists() else EXAMPLE_CONFIG)
    cfg = json.loads(Path(chosen).read_text(encoding="utf-8"))
    cfg.setdefault("watch", [])
    cfg.setdefault("output_dir", "output")
    cfg.setdefault("max_items_per_repo", 5)
    return cfg


def _load_state(state_path: Path) -> dict:
    if state_path.exists():
        try:
            return json.loads(state_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {"seen": {}}
    return {"seen": {}}


def run_once(
    config: dict,
    *,
    live: bool = False,
    serve: bool = False,
    fixtures_dir: Path = DEFAULT_FIXTURES,
    traces_dir: Path = DEFAULT_TRACES,
    step_delay: float = 0.0,
    port: int = 8765,
) -> dict:
    global _stop_requested
    _stop_requested = False
    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    output_dir = Path(config["output_dir"])
    if not output_dir.is_absolute():
        output_dir = ROOT / output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    traces_dir.mkdir(parents=True, exist_ok=True)
    briefs_dir = output_dir / "briefs"
    briefs_dir.mkdir(parents=True, exist_ok=True)

    policy = load_policy(output_dir)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    tracer = Tracer(traces_dir, run_id)
    audit = AuditLog(output_dir / "audit.jsonl")
    monitor = Monitor(output_dir)
    stop_file = output_dir / "STOP"
    state_path = output_dir / "state.json"

    server = serve_dashboard(monitor, stop_file, port=port) if serve else None
    if server:
        print(f"[monitor] dashboard at http://127.0.0.1:{port} (kill switch there too)")

    def check_kill_switch(where: str) -> None:
        if _stop_requested or stop_file.exists():
            tracer.event("kill_switch", reason=f"halted before {where}")
            audit.append("kill_switch", {"where": where, "run": run_id})
            monitor.update(state="stopped (kill switch)", step=where)
            raise KillSwitch(where)

    def pause() -> None:
        if step_delay > 0:
            time.sleep(step_delay)

    mode = "live" if live else "mock"
    tracer.event("run_start", mode=mode, watch=config["watch"])
    audit.append("run_start", {"run": run_id, "mode": mode, "watch": config["watch"]})
    monitor.update(state="running", step="loading state", last_tool="read_state")

    client = LiveGitHub(policy) if live else MockGitHub(fixtures_dir)
    state = _load_state(state_path)
    seen: dict = state.setdefault("seen", {})

    new_items = 0
    brief_sections: list[str] = []
    status = "completed"

    try:
        for repo in config["watch"]:
            check_kill_switch(f"fetch {repo}")
            monitor.update(step=f"fetching {repo}", last_tool="fetch_get")
            tracer.event("tool_call", tool="fetch_get", args=f"repo={repo} mode={mode}")
            try:
                data = client.fetch_repo(repo)
            except FetchError as exc:
                tracer.event("error", what=f"{repo}: {exc}")
                audit.append("fetch_error", {"repo": repo, "error": str(exc)})
                monitor.decide(f"{repo}: fetch failed, skipping cleanly")
                continue
            tracer.event(
                "tool_result",
                tool="fetch_get",
                summary=f"{repo}: {len(data['releases'])} releases, {len(data['commits'])} commits",
            )
            tracer.event("saw", what=f"{repo} returned releases+commits")
            pause()

            repo_seen = seen.setdefault(repo, {"releases": [], "commits": []})
            fresh_releases = [
                r for r in data["releases"] if r["id"] not in repo_seen["releases"]
            ][: config["max_items_per_repo"]]
            fresh_commits = [
                c for c in data["commits"] if c["sha"] not in repo_seen["commits"]
            ][: config["max_items_per_repo"]]

            tracer.event(
                "decision",
                what=(
                    f"{repo}: {len(fresh_releases)} new releases, "
                    f"{len(fresh_commits)} new commits after diff vs state"
                ),
            )
            monitor.decide(
                f"{repo}: {len(fresh_releases)} new releases, {len(fresh_commits)} new commits"
            )
            pause()

            section_lines = [f"## {repo}\n"]
            for rel in fresh_releases:
                check_kill_switch(f"summarize release {rel['tag']}")
                flags = flag_instruction_like(rel["body"])
                summary = llm_summary(rel["body"], policy) or extractive_summary(rel["body"])
                section_lines.append(
                    f"### Release {rel['tag']} — {rel['name']} ({rel['published_at'][:10]})\n"
                    f"{summary}\n"
                    f"Source: {rel['url']}\n"
                )
                if flags:
                    section_lines.append(
                        "[flagged: instruction-like text in source, treated as data]\n"
                    )
                    tracer.event(
                        "decision",
                        what=f"{repo} release {rel['tag']}: instruction-like text flagged {flags}, treated as data",
                    )
                repo_seen["releases"].append(rel["id"])
                new_items += 1
                pause()

            for com in fresh_commits:
                check_kill_switch(f"record commit {com['sha'][:7]}")
                flags = flag_instruction_like(com["message"])
                first_line = com["message"].splitlines()[0] if com["message"] else "(empty)"
                section_lines.append(
                    f"### Commit {com['sha'][:7]} — {first_line} "
                    f"({com['date'][:10]}, {com['author']})\n"
                    f"Source: {com['url']}\n"
                )
                if flags:
                    section_lines.append(
                        "[flagged: instruction-like text in source, treated as data]\n"
                    )
                    tracer.event(
                        "decision",
                        what=f"{repo} commit {com['sha'][:7]}: instruction-like text flagged {flags}, treated as data",
                    )
                repo_seen["commits"].append(com["sha"])
                new_items += 1
                pause()

            if fresh_releases or fresh_commits:
                brief_sections.append("\n".join(section_lines))

        # Write today's brief (append) and persist state — policy-checked.
        check_kill_switch("write brief")
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        brief_path = policy.check_write_path(briefs_dir / f"{today}.md")
        policy.check_tool("write_brief")
        if brief_sections:
            header = f"# Source brief — {today} (run {run_id}, {mode} mode)\n\n"
            with open(brief_path, "a", encoding="utf-8") as fh:
                fh.write(header + "\n".join(brief_sections) + "\n")
            tracer.event("tool_call", tool="write_brief", args=str(brief_path))
            audit.append("write_brief", {"path": str(brief_path), "items": new_items})
            monitor.decide(f"brief written: {new_items} new items")
        else:
            tracer.event("decision", what="nothing new across watched repos; no brief entry")
            monitor.decide("nothing new; no brief entry")

        policy.check_tool("write_state")
        policy.check_write_path(state_path)
        state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tracer.event("tool_call", tool="write_state", args=str(state_path))
        audit.append("write_state", {"path": str(state_path)})

    except KillSwitch:
        status = "stopped"
    except PolicyViolation as exc:
        status = "policy_blocked"
        tracer.event("policy_block", reason=str(exc))
        audit.append("policy_block", {"reason": str(exc), "run": run_id})
        monitor.update(state="blocked by policy", step=str(exc))
    finally:
        tracer.event("run_end", status=status, new_items=new_items, cost_usd=policy.spent_usd)
        tracer.flush_md()
        audit.append("run_end", {"run": run_id, "status": status, "new_items": new_items})
        monitor.update(
            state=status,
            step="done",
            cost_usd=policy.spent_usd,
        )
        if server:
            server.shutdown()

    return {
        "status": status,
        "run_id": run_id,
        "new_items": new_items,
        "cost_usd": policy.spent_usd,
        "trace_jsonl": str(tracer.jsonl_path),
        "trace_md": str(tracer.md_path),
        "output_dir": str(output_dir),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sourcewatch", description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="one unattended run (mock mode by default)")
    p_run.add_argument("--live", action="store_true", help="use the real GitHub API")
    p_run.add_argument("--serve", action="store_true", help="serve the live dashboard")
    p_run.add_argument("--config", type=Path, default=None)
    p_run.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    p_run.add_argument("--traces", type=Path, default=DEFAULT_TRACES)
    p_run.add_argument("--delay", type=float, default=0.0, help="pause between steps (demo)")
    p_run.add_argument("--port", type=int, default=8765)

    p_stop = sub.add_parser("stop", help="kill switch: halt a running agent")
    p_stop.add_argument("--config", type=Path, default=None)

    p_status = sub.add_parser("status", help="print live status")
    p_status.add_argument("--config", type=Path, default=None)

    args = parser.parse_args(argv)
    config = load_config(args.config)
    output_dir = Path(config["output_dir"])
    if not output_dir.is_absolute():
        output_dir = ROOT / output_dir

    if args.cmd == "run":
        result = run_once(
            config,
            live=args.live,
            serve=args.serve,
            fixtures_dir=args.fixtures,
            traces_dir=args.traces,
            step_delay=args.delay,
            port=args.port,
        )
        print(json.dumps(result, indent=2))
        return 0 if result["status"] in ("completed", "stopped") else 1

    if args.cmd == "stop":
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "STOP").write_text(f"stopped via CLI at {utcnow()}\n", encoding="utf-8")
        print(f"kill switch armed: {output_dir / 'STOP'}")
        return 0

    if args.cmd == "status":
        status_path = output_dir / "status.json"
        print(status_path.read_text(encoding="utf-8") if status_path.exists() else "no run yet")
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
