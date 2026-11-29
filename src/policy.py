"""Policy engine — guardrails enforced in code, not in a prompt.

Every action the agent takes goes through ``Policy.check`` first. The policy
is deliberately small and boring:

* Only an allowlist of tools may run. Anything else raises PolicyViolation
  and the run stops cleanly (it does not improvise a workaround).
* Network access is GET-only against an allowlist of hosts.
* File writes are confined to the configured output directory. Paths that
  escape it (``..``, absolute paths, symlinks) are rejected.
* There is no shell/exec tool, no delete tool, no send tool. Destructive or
  irreversible actions are not merely discouraged — they do not exist in
  the tool set, and the policy rejects them by name as a second layer.
* LLM spend is capped by ``MAX_SPEND_USD`` (default 0 = refused).
"""

from __future__ import annotations

import os
from pathlib import Path

ALLOWED_TOOLS = frozenset(
    {
        "fetch_get",       # HTTP GET against allowlisted hosts
        "read_state",      # read local state file
        "write_state",     # write local state file (output dir only)
        "write_brief",     # write/append a brief entry (output dir only)
        "append_trace",    # append to the run trace
        "append_audit",    # append to the audit log
        "llm_summarize",   # optional, spend-capped, off by default
    }
)

# Named explicitly so a hostile input asking for them gets a clear, logged
# refusal instead of a generic error.
FORBIDDEN_ACTIONS = frozenset(
    {
        "delete",
        "send_email",
        "send_message",
        "pay",
        "transfer",
        "deploy",
        "exec",
        "shell",
        "post",
        "put",
        "patch",
    }
)

ALLOWED_HOSTS = frozenset({"api.github.com"})

MAX_RESPONSE_BYTES = 2_000_000  # hard cap on any single fetch
FETCH_TIMEOUT_SECONDS = 15


class PolicyViolation(Exception):
    """Raised when an action is outside policy. The run stops cleanly."""


class Policy:
    def __init__(self, output_dir: str | Path, max_spend_usd: float = 0.0):
        self.output_dir = Path(output_dir).resolve()
        self.max_spend_usd = max_spend_usd
        self.spent_usd = 0.0

    # -- tool gate ---------------------------------------------------------
    def check_tool(self, tool: str) -> None:
        if tool in FORBIDDEN_ACTIONS:
            raise PolicyViolation(f"action '{tool}' is forbidden by policy")
        if tool not in ALLOWED_TOOLS:
            raise PolicyViolation(f"tool '{tool}' is not on the allowlist")

    # -- network gate ------------------------------------------------------
    def check_url(self, url: str) -> None:
        from urllib.parse import urlparse

        parsed = urlparse(url)
        if parsed.scheme != "https":
            raise PolicyViolation(f"only https is allowed, got scheme '{parsed.scheme}'")
        if parsed.hostname not in ALLOWED_HOSTS:
            raise PolicyViolation(f"host '{parsed.hostname}' is not on the allowlist")

    # -- filesystem gate ---------------------------------------------------
    def check_write_path(self, path: str | Path) -> Path:
        target = Path(path)
        if not target.is_absolute():
            target = self.output_dir / target
        target = target.resolve()
        if target != self.output_dir and self.output_dir not in target.parents:
            raise PolicyViolation(f"write outside output dir refused: {target}")
        return target

    # -- spend gate --------------------------------------------------------
    def check_spend(self, estimated_usd: float) -> None:
        if self.max_spend_usd <= 0:
            raise PolicyViolation("LLM spend cap is 0 — paid calls are refused")
        if self.spent_usd + estimated_usd > self.max_spend_usd:
            raise PolicyViolation(
                f"spend cap reached: spent ${self.spent_usd:.4f}, "
                f"next call ~${estimated_usd:.4f}, cap ${self.max_spend_usd:.2f}"
            )

    def record_spend(self, usd: float) -> None:
        self.spent_usd += usd


def load_policy(output_dir: str | Path) -> Policy:
    cap_raw = os.environ.get("MAX_SPEND_USD", "0")
    try:
        cap = float(cap_raw)
    except ValueError:
        cap = 0.0
    return Policy(output_dir=output_dir, max_spend_usd=cap)
