"""Abstract interface for issue tracking backends.

Implementations: FileTracker (JSON file), ChainlinkTracker (subprocess).
Future: GitHubTracker, LinearTracker, etc.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class TrackerProtocol(Protocol):
    """Issue tracker abstraction.

    All methods that accept issue_id raise KeyError if the issue
    does not exist (unless documented otherwise).
    """

    def create_issue(
        self,
        title: str,
        *,
        priority: str = "medium",
        parent_id: str | None = None,
    ) -> str:
        """Create an issue. Returns the new issue ID."""
        ...

    def update_status(self, issue_id: str, status: str) -> None:
        """Update issue status (e.g., 'open', 'in_progress', 'done')."""
        ...

    def add_note(self, issue_id: str, note: str) -> None:
        """Append a note/comment to an issue."""
        ...

    def close_issue(self, issue_id: str, *, resolution: str = "") -> None:
        """Close an issue with optional resolution note."""
        ...

    def get_issue(self, issue_id: str) -> dict:
        """Get issue details.

        Returns dict with at minimum: id, title, status, priority, notes.
        """
        ...

    def list_issues(
        self,
        *,
        parent_id: str | None = None,
        status: str | None = None,
    ) -> list[dict]:
        """List issues, optionally filtered by parent or status."""
        ...
