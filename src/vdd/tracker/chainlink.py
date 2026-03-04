"""Chainlink-backed issue tracker.

Wraps the `chainlink` CLI binary via subprocess. Requires `chainlink`
in PATH. Falls back to FileTracker if chainlink is not available.
"""

from __future__ import annotations

import json
import subprocess
from typing import Any


class ChainlinkError(Exception):
    """Error from chainlink subprocess."""


class ChainlinkTracker:
    """Issue tracker backed by the chainlink CLI.

    Satisfies TrackerProtocol.
    """

    def __init__(self, binary: str = "chainlink"):
        self._binary = binary
        self._verify_binary()

    def _verify_binary(self) -> None:
        try:
            subprocess.run(
                [self._binary, "--version"],
                capture_output=True,
                text=True,
                timeout=5,
            )
        except FileNotFoundError:
            raise ChainlinkError(
                f"{self._binary} not found in PATH. "
                "Install chainlink or use --tracker file"
            ) from None

    def _run(self, *args: str) -> str:
        """Run a chainlink command. Returns stdout."""
        result = subprocess.run(
            [self._binary, *args],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            raise ChainlinkError(
                f"chainlink {' '.join(args)} failed: {result.stderr.strip()}"
            )
        return result.stdout.strip()

    def create_issue(
        self,
        title: str,
        *,
        priority: str = "medium",
        parent_id: str | None = None,
    ) -> str:
        args = ["create", title, "-p", priority]
        if parent_id is not None:
            # chainlink subissue syntax
            output = self._run("subissue", parent_id, title)
        else:
            output = self._run(*args)
        # Parse issue ID from output. Handles formats like:
        #   "Created issue #42", "Issue #42 created", "42"
        for word in output.split():
            cleaned = word.strip("#").strip(".")
            if cleaned.isdigit():
                return cleaned
        raise ChainlinkError(
            f"Could not parse issue ID from chainlink output: {output!r}. "
            "Expected a numeric ID in the output."
        )

    def update_status(self, issue_id: str, status: str) -> None:
        self._run("update", issue_id, "--status", status)

    def add_note(self, issue_id: str, note: str) -> None:
        self._run("note", issue_id, note)

    def close_issue(self, issue_id: str, *, resolution: str = "") -> None:
        if resolution:
            self._run("close", issue_id, "--note", resolution)
        else:
            self._run("close", issue_id)

    def get_issue(self, issue_id: str) -> dict[str, Any]:
        output = self._run("show", issue_id, "--json")
        return json.loads(output)

    def list_issues(
        self,
        *,
        parent_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        args = ["list", "--json"]
        if parent_id is not None:
            args.extend(["--parent", parent_id])
        if status is not None:
            args.extend(["--status", status])
        output = self._run(*args)
        return json.loads(output)
