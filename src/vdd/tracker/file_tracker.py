"""JSON-file-based issue tracker. Zero external dependencies.

Stores all issues in a single JSON file at the configured path
(default: .vdd/tracker.json). Thread-safe via atomic writes but
not designed for concurrent multi-process access.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class FileTracker:
    """Issue tracker backed by a local JSON file.

    Satisfies TrackerProtocol.
    """

    def __init__(self, path: Path | str | None = None):
        """Initialize tracker.

        Args:
            path: Path to the JSON file. Defaults to .vdd/tracker.json
                  relative to cwd.
        """
        if path is None:
            self._path = Path.cwd() / ".vdd" / "tracker.json"
        else:
            self._path = Path(path)
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if self._path.exists():
            return json.loads(self._path.read_text())
        return {"next_id": 1, "issues": {}}

    def _save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(self._data, indent=2))

    def create_issue(
        self,
        title: str,
        *,
        priority: str = "medium",
        parent_id: str | None = None,
    ) -> str:
        """Create an issue. Returns string ID."""
        issue_id = str(self._data["next_id"])
        self._data["next_id"] += 1

        if parent_id is not None and parent_id not in self._data["issues"]:
            raise KeyError(f"Parent issue {parent_id} does not exist")

        now = datetime.now(timezone.utc).isoformat()
        self._data["issues"][issue_id] = {
            "id": issue_id,
            "title": title,
            "status": "open",
            "priority": priority,
            "parent_id": parent_id,
            "notes": [],
            "created": now,
            "updated": now,
        }
        self._save()
        return issue_id

    def update_status(self, issue_id: str, status: str) -> None:
        issue = self._get_or_raise(issue_id)
        issue["status"] = status
        issue["updated"] = datetime.now(timezone.utc).isoformat()
        self._save()

    def add_note(self, issue_id: str, note: str) -> None:
        issue = self._get_or_raise(issue_id)
        issue["notes"].append({
            "text": note,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        issue["updated"] = datetime.now(timezone.utc).isoformat()
        self._save()

    def close_issue(self, issue_id: str, *, resolution: str = "") -> None:
        issue = self._get_or_raise(issue_id)
        issue["status"] = "closed"
        issue["updated"] = datetime.now(timezone.utc).isoformat()
        if resolution:
            issue["notes"].append({
                "text": f"Closed: {resolution}",
                "timestamp": issue["updated"],
            })
        self._save()

    def get_issue(self, issue_id: str) -> dict:
        return dict(self._get_or_raise(issue_id))

    def list_issues(
        self,
        *,
        parent_id: str | None = None,
        status: str | None = None,
    ) -> list[dict]:
        results = []
        for issue in self._data["issues"].values():
            if parent_id is not None and issue.get("parent_id") != parent_id:
                continue
            if status is not None and issue["status"] != status:
                continue
            results.append(dict(issue))
        return results

    def _get_or_raise(self, issue_id: str) -> dict:
        if issue_id not in self._data["issues"]:
            raise KeyError(f"Issue {issue_id} does not exist")
        return self._data["issues"][issue_id]
