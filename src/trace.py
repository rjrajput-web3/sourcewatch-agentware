"""Trace + audit logging.

Two logs, both append-only:

* **Run trace** (``traces/run-<ts>.jsonl`` + readable ``.md``): what the
  agent saw, decided, which tools it called, and what came back. This is
  the receipt judges read.
* **Audit log** (``audit.jsonl`` in the output dir): every action across
  all runs, hash-chained — each entry carries the SHA-256 of the previous
  entry, so tampering with history is detectable.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Tracer:
    def __init__(self, traces_dir: Path, run_id: str):
        self.run_id = run_id
        self.jsonl_path = traces_dir / f"run-{run_id}.jsonl"
        self.md_path = traces_dir / f"run-{run_id}.md"
        self._md_lines: list[str] = [f"# SourceWatch run {run_id}\n"]

    def event(self, kind: str, **fields) -> None:
        entry = {"ts": utcnow(), "run": self.run_id, "kind": kind, **fields}
        with open(self.jsonl_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._md_lines.append(self._render(kind, fields))

    def _render(self, kind: str, f: dict) -> str:
        ts = utcnow()
        if kind == "run_start":
            return f"- `{ts}` **run started** — mode={f.get('mode')}, watching {f.get('watch')}"
        if kind == "saw":
            return f"- `{ts}` saw: {f.get('what')}"
        if kind == "decision":
            return f"- `{ts}` decided: {f.get('what')}"
        if kind == "tool_call":
            return f"- `{ts}` tool → `{f.get('tool')}` {f.get('args', '')}"
        if kind == "tool_result":
            return f"- `{ts}` tool ← `{f.get('tool')}`: {f.get('summary')}"
        if kind == "policy_block":
            return f"- `{ts}` **policy block**: {f.get('reason')}"
        if kind == "kill_switch":
            return f"- `{ts}` **kill switch**: {f.get('reason')}"
        if kind == "error":
            return f"- `{ts}` error: {f.get('what')}"
        if kind == "run_end":
            return (
                f"- `{ts}` **run ended** — status={f.get('status')}, "
                f"new items={f.get('new_items')}, cost=${f.get('cost_usd', 0):.4f}"
            )
        return f"- `{ts}` {kind}: {f}"

    def flush_md(self) -> None:
        self.md_path.write_text("\n".join(self._md_lines) + "\n", encoding="utf-8")


class AuditLog:
    """Append-only, hash-chained audit trail."""

    def __init__(self, path: Path):
        self.path = path
        self._prev_hash = self._last_hash()

    def _last_hash(self) -> str:
        if not self.path.exists():
            return "GENESIS"
        last = "GENESIS"
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    last = json.loads(line).get("hash", last)
                except json.JSONDecodeError:
                    continue
        return last

    def append(self, action: str, detail: dict) -> None:
        entry = {
            "ts": utcnow(),
            "action": action,
            "detail": detail,
            "prev": self._prev_hash,
        }
        payload = json.dumps(entry, sort_keys=True, ensure_ascii=False)
        entry["hash"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        self._prev_hash = entry["hash"]
