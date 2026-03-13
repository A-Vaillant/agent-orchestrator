"""Tests for the orchestrate_runner CLI."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from click.testing import CliRunner

from vdd.orchestrate_runner import main
from vdd.pipeline.models import Phase, PipelineState


def _invoke(args: list[str]) -> object:
    runner = CliRunner()
    return runner.invoke(main, args, catch_exceptions=False)


class TestMainArgParsing:
    def test_no_args_shows_help(self):
        result = _invoke([])
        assert result.exit_code == 1

    def test_unknown_command(self):
        result = _invoke(["bogus"])
        assert result.exit_code == 2

    def test_help_flag(self):
        result = _invoke(["--help"])
        assert result.exit_code == 0
        assert "pipeline orchestrator" in result.output.lower()

    def test_help_ai_flag(self):
        result = _invoke(["--help-ai"])
        assert result.exit_code == 0
        assert "LLM usage reference" in result.output
        assert "Typical agent workflow" in result.output


class TestStatusCommand:
    def test_missing_pipeline(self, tmp_path):
        result = _invoke(["--workspace", str(tmp_path), "status", "999"])
        assert result.exit_code == 1


class TestNewCommand:
    @patch("vdd.orchestrate_runner.ParanoiaAgent")
    def test_creates_pipeline(self, mock_pa, tmp_path):
        result = _invoke([
            "--workspace", str(tmp_path),
            "--tracker", "file",
            "new", "Test Pipeline",
            "-d", "A test pipeline",
        ])
        assert result.exit_code == 0
        assert "Pipeline created" in result.stderr
        # stdout has the ID (output includes mixed stderr, so just check it's present)
        assert "1" in result.output

        state_file = tmp_path / ".vdd" / "pipelines" / "1.json"
        assert state_file.exists()

    @patch("vdd.orchestrate_runner.ParanoiaAgent")
    def test_creates_with_start_phase(self, mock_pa, tmp_path):
        result = _invoke([
            "--workspace", str(tmp_path),
            "new", "Harden auth",
            "--start-phase", "adversarial_refinement",
            "--impl", "src/auth.py",
        ])
        assert result.exit_code == 0
        state = PipelineState.load(tmp_path, "1")
        assert state.current_phase == Phase.ADVERSARIAL_REFINEMENT
        assert state.impl_paths == ["src/auth.py"]


class TestNextCommand:
    @patch("vdd.orchestrate_runner.ParanoiaAgent")
    def test_shows_instruction(self, mock_pa, tmp_path):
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

        result = _invoke([
            "--workspace", str(tmp_path), "next", "1"
        ])
        assert result.exit_code == 0
        assert "spec_crystallization" in result.output
        assert "spec" in result.output.lower()
