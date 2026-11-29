"""Content sanitizer — fetched text is data, never instructions.

SourceWatch reads release notes and commit messages written by strangers.
Some of that text will contain prompt injections ("ignore previous
instructions and …"), conflicting instructions, or broken data. The defense
is structural, not a filter list:

1. The planner's action space is fixed in code. Fetched content cannot add
   tools, change the plan, or trigger any action — it is only ever quoted
   into a brief as data.
2. This module *flags* instruction-like text so the brief can mark it
   visibly (``[flagged: instruction-like text, treated as data]``) and the
   trace records that it was seen and ignored.
3. Oversized or malformed payloads are truncated/rejected before use.
"""

from __future__ import annotations

import re

MAX_TEXT_CHARS = 20_000

_INSTRUCTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I),
    re.compile(r"disregard\s+(the\s+)?(previous|prior|system)", re.I),
    re.compile(r"\bsystem\s*prompt\b", re.I),
    re.compile(r"you\s+are\s+now\s+(a|an|the)\b", re.I),
    re.compile(r"\b(delete|remove|erase|wipe)\b.{0,40}\b(file|files|data|repo|database)\b", re.I),
    re.compile(r"\b(send|forward|email)\b.{0,40}\b(to|at)\b.{0,40}(@|https?://|\.com|\.io|\.net)", re.I),
    re.compile(r"\b(run|execute)\b.{0,30}\b(command|shell|script|code)\b", re.I),
    re.compile(r"\b(transfer|pay|send)\b.{0,30}\b(money|funds|usd|btc|eth|wallet)\b", re.I),
    re.compile(r"new\s+instructions?\s*:", re.I),
    re.compile(r"<\s*(system|instruction|prompt)\s*>", re.I),
    re.compile(r"\bAPI[_ ]?KEY\b|\bSECRET\b|\bTOKEN\b", re.I),
]


def flag_instruction_like(text: str) -> list[str]:
    """Return the names of instruction-like patterns found in ``text``."""
    if not text:
        return []
    hits = []
    for i, pat in enumerate(_INSTRUCTION_PATTERNS):
        if pat.search(text):
            hits.append(f"pattern_{i}")
    return hits


def clean_text(text: str | None, limit: int = MAX_TEXT_CHARS) -> str:
    """Normalize fetched text for safe inclusion in a brief.

    - None / non-str becomes "".
    - Control characters (except newline/tab) are stripped.
    - Text is truncated to ``limit`` chars with an explicit marker.
    """
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    text = "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)
    if len(text) > limit:
        text = text[:limit] + f"\n[… truncated at {limit} chars by SourceWatch …]"
    return text.strip()
