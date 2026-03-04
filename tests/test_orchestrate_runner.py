"""Tests for the orchestrate_runner CLI."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from vdd.orchestrate_runner import main
from vdd.pipeline.models import Phase, PipelineState


class TestMainArgParsing:
    def test_no_args_shows_error(self):
        with pytest.raises(SystemExit) as exc_info:
            with patch("sys.argv", ["vdd-orchestrate"]):
                main()
        assert exc_info.value.code == 2

    def test_unknown_command(self):
        with pytest.raises(SystemExit) as exc_info:
            with patch("sys.argv", ["vdd-orchestrate", "bogus"]):
                main()
        assert exc_info.value.code == 2


class TestStatusCommand:
    def test_missing_pipeline(self, tmp_path, capsys):
        with pytest.raises(SystemExit):
            with patch("sys.argv", [
                "vdd-orchestrate", "--workspace", str(tmp_path), "status", "999"
            ]):
                main()


class TestNewCommand:
    @patch("vdd.orchestrate_runner.ParanoiaAgent")
    def test_creates_pipeline(self, mock_pa, tmp_path, capsys):
        with patch("sys.argv", [
            "vdd-orchestrate",
            "--workspace", str(tmp_path),
            "--tracker", "file",
            "new", "Test Pipeline",
            "-d", "A test pipeline",
        ]):
            code = main()
        assert code == 0
        captured = capsys.readouterr()
        assert "Pipeline created" in captured.err
        assert captured.out.strip() == "1"

        state_file = tmp_path / ".vdd" / "pipelines" / "1.json"
        assert state_file.exists()

    @patch("vdd.orchestrate_runner.ParanoiaAgent")
    def test_creates_with_start_phase(self, mock_pa, tmp_path):
        with patch("sys.argv", [
            "vdd-orchestrate",
            "--workspace", str(tmp_path),
            "new", "Harden auth",
            "--start-phase", "adversarial_refinement",
            "--impl", "src/auth.py",
        ]):
            code = main()
        assert code == 0
        state = PipelineState.load(tmp_path, "1")
        assert state.current_phase == Phase.ADVERSARIAL_REFINEMENT
        assert state.impl_paths == ["src/auth.py"]


class TestNextCommand:
    @patch("vdd.orchestrate_runner.ParanoiaAgent")
    def test_shows_instruction(self, mock_pa, tmp_path, capsys):
        # Create a pipeline first
        state = PipelineState(
            item_id="1", item_title="Test", description="Build X",
            workspace=str(tmp_path),
        )
        state.save(tmp_path)
        # Also need tracker file for the orchestrator
        from vdd.tracker.file_tracker import FileTracker
        t = FileTracker(path=tmp_path / ".vdd" / "tracker.json")
        t.create_issue("Test")

        with patch("sys.argv", [
            "vdd-orchestrate", "--workspace", str(tmp_path), "next", "1"
        ]):
            code = main()
        assert code == 0
        captured = capsys.readouterr()
        assert "spec_crystallization" in captured.out
        assert "spec" in captured.out.lower()
