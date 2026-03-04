"""Tests for the FileTracker."""

from __future__ import annotations

import json

import pytest

from vdd.tracker.file_tracker import FileTracker


@pytest.fixture
def tracker(tmp_path):
    return FileTracker(path=tmp_path / "tracker.json")


class TestCreateIssue:
    def test_returns_string_id(self, tracker):
        issue_id = tracker.create_issue("Test issue")
        assert isinstance(issue_id, str)
        assert issue_id == "1"

    def test_increments_ids(self, tracker):
        id1 = tracker.create_issue("First")
        id2 = tracker.create_issue("Second")
        assert id1 == "1"
        assert id2 == "2"

    def test_with_priority(self, tracker):
        issue_id = tracker.create_issue("Urgent", priority="high")
        issue = tracker.get_issue(issue_id)
        assert issue["priority"] == "high"

    def test_with_parent(self, tracker):
        parent_id = tracker.create_issue("Parent")
        child_id = tracker.create_issue("Child", parent_id=parent_id)
        child = tracker.get_issue(child_id)
        assert child["parent_id"] == parent_id

    def test_invalid_parent_raises(self, tracker):
        with pytest.raises(KeyError):
            tracker.create_issue("Orphan", parent_id="999")

    def test_default_status_is_open(self, tracker):
        issue_id = tracker.create_issue("Test")
        issue = tracker.get_issue(issue_id)
        assert issue["status"] == "open"


class TestUpdateStatus:
    def test_updates(self, tracker):
        issue_id = tracker.create_issue("Test")
        tracker.update_status(issue_id, "in_progress")
        issue = tracker.get_issue(issue_id)
        assert issue["status"] == "in_progress"

    def test_missing_issue_raises(self, tracker):
        with pytest.raises(KeyError):
            tracker.update_status("999", "done")


class TestAddNote:
    def test_appends_note(self, tracker):
        issue_id = tracker.create_issue("Test")
        tracker.add_note(issue_id, "First note")
        tracker.add_note(issue_id, "Second note")
        issue = tracker.get_issue(issue_id)
        assert len(issue["notes"]) == 2
        assert issue["notes"][0]["text"] == "First note"
        assert issue["notes"][1]["text"] == "Second note"


class TestCloseIssue:
    def test_sets_status_closed(self, tracker):
        issue_id = tracker.create_issue("Test")
        tracker.close_issue(issue_id)
        issue = tracker.get_issue(issue_id)
        assert issue["status"] == "closed"

    def test_with_resolution(self, tracker):
        issue_id = tracker.create_issue("Test")
        tracker.close_issue(issue_id, resolution="Done and dusted")
        issue = tracker.get_issue(issue_id)
        assert issue["status"] == "closed"
        assert any("Done and dusted" in n["text"] for n in issue["notes"])

    def test_missing_issue_raises(self, tracker):
        with pytest.raises(KeyError):
            tracker.close_issue("999")


class TestListIssues:
    def test_list_all(self, tracker):
        tracker.create_issue("A")
        tracker.create_issue("B")
        issues = tracker.list_issues()
        assert len(issues) == 2

    def test_filter_by_status(self, tracker):
        id1 = tracker.create_issue("Open")
        id2 = tracker.create_issue("Closed")
        tracker.close_issue(id2)
        open_issues = tracker.list_issues(status="open")
        assert len(open_issues) == 1
        assert open_issues[0]["id"] == id1

    def test_filter_by_parent(self, tracker):
        parent = tracker.create_issue("Parent")
        tracker.create_issue("Child", parent_id=parent)
        tracker.create_issue("Other")
        children = tracker.list_issues(parent_id=parent)
        assert len(children) == 1

    def test_empty(self, tracker):
        assert tracker.list_issues() == []


class TestPersistence:
    def test_survives_reload(self, tmp_path):
        path = tmp_path / "tracker.json"
        t1 = FileTracker(path=path)
        issue_id = t1.create_issue("Persistent")
        t1.add_note(issue_id, "A note")

        t2 = FileTracker(path=path)
        issue = t2.get_issue(issue_id)
        assert issue["title"] == "Persistent"
        assert len(issue["notes"]) == 1

    def test_creates_parent_dirs(self, tmp_path):
        path = tmp_path / "deep" / "nested" / "tracker.json"
        t = FileTracker(path=path)
        t.create_issue("Deep")
        assert path.exists()
