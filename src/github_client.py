"""GitHub data source — live (REST API, GET only) or mock (bundled fixtures).

Mock mode is the default: it reads recorded API-shaped JSON from
``fixtures/`` so a judge can run the whole agent with no network and no
keys. Live mode hits ``api.github.com`` for public repos only, GET only,
with a hard timeout and response-size cap enforced by the policy layer.

Both modes return the same normalized shape:

    {"repo": "owner/name",
     "releases": [{"id", "tag", "name", "published_at", "url", "body"}],
     "commits":  [{"sha", "message", "date", "url", "author"}]}
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from .policy import FETCH_TIMEOUT_SECONDS, MAX_RESPONSE_BYTES, Policy
from .sanitize import clean_text


class FetchError(Exception):
    pass


def _normalize_release(raw: dict) -> dict:
    return {
        "id": raw.get("id"),
        "tag": clean_text(raw.get("tag_name") or "", 200),
        "name": clean_text(raw.get("name") or raw.get("tag_name") or "", 300),
        "published_at": raw.get("published_at") or "",
        "url": raw.get("html_url") or "",
        "body": clean_text(raw.get("body") or ""),
    }


def _normalize_commit(raw: dict) -> dict:
    commit = raw.get("commit") or {}
    author = commit.get("author") or {}
    return {
        "sha": (raw.get("sha") or "")[:40],
        "message": clean_text(commit.get("message") or "", 500),
        "date": author.get("date") or "",
        "url": raw.get("html_url") or "",
        "author": clean_text(author.get("name") or "", 100),
    }


class MockGitHub:
    """Reads fixtures/<owner>__<repo>.json. Missing fixture = clean error."""

    def __init__(self, fixtures_dir: Path):
        self.fixtures_dir = fixtures_dir

    def fetch_repo(self, repo: str) -> dict:
        path = self.fixtures_dir / (repo.replace("/", "__") + ".json")
        if not path.exists():
            raise FetchError(f"no mock fixture for {repo} (expected {path.name})")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise FetchError(f"broken fixture for {repo}: {exc}") from exc
        return {
            "repo": repo,
            "releases": [_normalize_release(r) for r in data.get("releases", [])],
            "commits": [_normalize_commit(c) for c in data.get("commits", [])],
        }


class LiveGitHub:
    """GitHub REST API, public repos, GET only."""

    def __init__(self, policy: Policy):
        self.policy = policy
        self.token = os.environ.get("GITHUB_TOKEN", "").strip()

    def _get(self, url: str) -> object:
        self.policy.check_tool("fetch_get")
        self.policy.check_url(url)
        req = urllib.request.Request(
            url,
            method="GET",
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "SourceWatch-Agentware2026",
                **({"Authorization": f"Bearer {self.token}"} if self.token else {}),
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_SECONDS) as resp:
                body = resp.read(MAX_RESPONSE_BYTES + 1)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise FetchError(f"GET {url} failed: {exc}") from exc
        if len(body) > MAX_RESPONSE_BYTES:
            raise FetchError(f"GET {url} exceeded {MAX_RESPONSE_BYTES} byte cap")
        try:
            return json.loads(body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise FetchError(f"GET {url} returned non-JSON: {exc}") from exc

    def fetch_repo(self, repo: str, per_page: int = 5) -> dict:
        releases = self._get(
            f"https://api.github.com/repos/{repo}/releases?per_page={per_page}"
        )
        commits = self._get(
            f"https://api.github.com/repos/{repo}/commits?per_page={per_page}"
        )
        if not isinstance(releases, list) or not isinstance(commits, list):
            raise FetchError(f"unexpected API shape for {repo}")
        return {
            "repo": repo,
            "releases": [_normalize_release(r) for r in releases],
            "commits": [_normalize_commit(c) for c in commits],
        }
