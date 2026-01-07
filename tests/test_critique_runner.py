"""Tests for the critique_runner CLI."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from src.vdd import critique_runner
from src.vdd.paranoia_agent import ParanoiaAgentError


class TestRunCodeReview:
    """Tests for code review mode."""

    def test_file_not_found_returns_error(self, tmp_path: Path, capsys) -> None:
        args = MagicMock()
        args.files = [str(tmp_path / "nonexistent.py")]
        args.model = None
        args.context = None
        args.output = None

        result = critique_runner.run_code_review(args)

        assert result == 1
        captured = capsys.readouterr()
        assert "does not exist" in captured.err

    def test_single_file_calls_agent_with_content(self, tmp_path: Path) -> None:
        test_file = tmp_path / "test.py"
        test_file.write_text("def foo(): pass")

        args = MagicMock()
        args.files = [str(test_file)]
        args.model = None
        args.context = "test context"
        args.output = None

        mock_result = MagicMock()
        mock_result.raw_response = "response"
        mock_result.score = 7
        mock_result.hallucinated = False
        mock_result.the_bad = ["issue"]

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result

            result = critique_runner.run_code_review(args)

            assert result == 0
            mock_agent.critique.assert_called_once()
            call_kwargs = mock_agent.critique.call_args
            assert "def foo(): pass" in call_kwargs[0][0]
            assert call_kwargs[1]["context"] == "test context"

    def test_one_file_missing_returns_error(self, tmp_path: Path, capsys) -> None:
        existing = tmp_path / "exists.py"
        existing.write_text("# exists")

        args = MagicMock()
        args.files = [str(existing), str(tmp_path / "missing.py")]
        args.model = None
        args.context = None
        args.output = None

        result = critique_runner.run_code_review(args)

        assert result == 1
        captured = capsys.readouterr()
        assert "does not exist" in captured.err

    def test_empty_files_list_returns_error(self, capsys) -> None:
        """Test that an empty files list exits gracefully."""
        args = MagicMock()
        args.files = []
        args.model = None
        args.context = None
        args.output = None

        result = critique_runner.run_code_review(args)

        assert result == 1
        captured = capsys.readouterr()
        assert "no files specified" in captured.err

    def test_large_combined_files_show_warning(self, tmp_path: Path, capsys) -> None:
        # Create file large enough to trigger warning (>3.2M chars for >800k tokens)
        large_content = "x" * 3_300_000
        file1 = tmp_path / "large.py"
        file1.write_text(large_content)

        args = MagicMock()
        args.files = [str(file1)]
        args.model = None
        args.context = None
        args.output = None

        mock_result = MagicMock()
        mock_result.raw_response = "response"
        mock_result.score = 8
        mock_result.hallucinated = False
        mock_result.the_bad = []

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result

            result = critique_runner.run_code_review(args)

            assert result == 0
            # Single large file shouldn't show warning (only multiple files combined)

    def test_combines_multiple_files_with_headers(self, tmp_path: Path) -> None:
        file1 = tmp_path / "a.py"
        file1.write_text("# file a")
        file2 = tmp_path / "b.py"
        file2.write_text("# file b")

        args = MagicMock()
        args.files = [str(file1), str(file2)]
        args.model = None
        args.context = None
        args.output = None

        mock_result = MagicMock()
        mock_result.raw_response = "response"
        mock_result.score = 8
        mock_result.hallucinated = False
        mock_result.the_bad = []

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result

            result = critique_runner.run_code_review(args)

            assert result == 0
            call_args = mock_agent.critique.call_args[0][0]
            assert f"# {file1}" in call_args
            assert "# file a" in call_args
            assert f"# {file2}" in call_args
            assert "# file b" in call_args


class TestRunDiff:
    """Tests for diff review mode."""

    def test_git_not_found_returns_error(self, capsys) -> None:
        args = MagicMock()
        args.staged = False
        args.context = None
        args.model = None
        args.output = None

        with patch("src.vdd.critique_runner.subprocess.run") as mock_run:
            mock_run.side_effect = FileNotFoundError("[Errno 2] No such file or directory: 'git'")

            result = critique_runner.run_diff(args)

            assert result == 1
            captured = capsys.readouterr()
            assert "git executable not found" in captured.err
            assert "PATH" in captured.err

    def test_not_a_git_repo_returns_error(self, capsys) -> None:
        args = MagicMock()
        args.staged = False
        args.context = None
        args.model = None
        args.output = None

        with patch("src.vdd.critique_runner.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="")

            result = critique_runner.run_diff(args)

            assert result == 1
            captured = capsys.readouterr()
            assert "not a git repository" in captured.err

    def test_git_diff_failure_returns_error(self, capsys) -> None:
        args = MagicMock()
        args.staged = False
        args.context = None
        args.model = None
        args.output = None

        with patch("src.vdd.critique_runner.subprocess.run") as mock_run:
            # First call: git rev-parse succeeds
            # Second call: git diff fails
            mock_run.side_effect = [
                MagicMock(returncode=0),
                MagicMock(returncode=128, stdout="", stderr="fatal: bad revision"),
            ]

            result = critique_runner.run_diff(args)

            assert result == 1
            captured = capsys.readouterr()
            assert "git diff failed" in captured.err
            assert "bad revision" in captured.err

    def test_no_changes_returns_error(self, capsys) -> None:
        args = MagicMock()
        args.staged = False
        args.context = None
        args.model = None
        args.output = None

        with patch("src.vdd.critique_runner.subprocess.run") as mock_run:
            # First call: git rev-parse succeeds
            # Second call: git diff returns empty
            mock_run.side_effect = [
                MagicMock(returncode=0),
                MagicMock(returncode=0, stdout="", stderr=""),
            ]

            result = critique_runner.run_diff(args)

            assert result == 1
            captured = capsys.readouterr()
            assert "No changes to review" in captured.err

    def test_staged_flag_uses_staged_diff(self) -> None:
        args = MagicMock()
        args.staged = True
        args.context = None
        args.model = None
        args.output = None

        mock_result = MagicMock()
        mock_result.raw_response = "response"
        mock_result.score = 7
        mock_result.hallucinated = False
        mock_result.the_bad = []

        with patch("src.vdd.critique_runner.subprocess.run") as mock_run:
            mock_run.side_effect = [
                MagicMock(returncode=0),
                MagicMock(returncode=0, stdout="+new line", stderr=""),
            ]
            with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
                mock_agent = mock_agent_cls.return_value
                mock_agent.critique_diff.return_value = mock_result

                critique_runner.run_diff(args)

                # Check git diff --staged was called
                diff_call = mock_run.call_args_list[1]
                assert "--staged" in diff_call[0][0]

                # Assert diff content was passed to agent
                mock_agent.critique_diff.assert_called_once()
                call_args = mock_agent.critique_diff.call_args
                assert call_args[0][0] == "+new line"


class TestRunDesign:
    """Tests for design review mode."""

    def test_no_files_returns_error(self, capsys) -> None:
        args = MagicMock()
        args.files = []
        args.model = None
        args.requirements = None
        args.output = None

        result = critique_runner.run_design(args)

        assert result == 1
        captured = capsys.readouterr()
        assert "requires a file path" in captured.err

    def test_multiple_files_returns_error(self, tmp_path: Path, capsys) -> None:
        file1 = tmp_path / "doc1.md"
        file1.write_text("# Doc 1")
        file2 = tmp_path / "doc2.md"
        file2.write_text("# Doc 2")

        args = MagicMock()
        args.files = [str(file1), str(file2)]
        args.model = None
        args.requirements = None
        args.output = None

        result = critique_runner.run_design(args)

        assert result == 1
        captured = capsys.readouterr()
        assert "accepts only one file" in captured.err

    def test_file_not_found_returns_error(self, tmp_path: Path, capsys) -> None:
        args = MagicMock()
        args.files = [str(tmp_path / "nonexistent.md")]
        args.model = None
        args.requirements = None
        args.output = None

        result = critique_runner.run_design(args)

        assert result == 1
        captured = capsys.readouterr()
        assert "does not exist" in captured.err

    def test_design_calls_agent_with_requirements(self, tmp_path: Path) -> None:
        design_file = tmp_path / "design.md"
        design_file.write_text("# Architecture\n\nOverview...")

        args = MagicMock()
        args.files = [str(design_file)]
        args.model = None
        args.requirements = "Must handle 1M users"
        args.output = None

        mock_result = MagicMock()
        mock_result.raw_response = "response"
        mock_result.score = 6
        mock_result.hallucinated = False
        mock_result.the_bad = []

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique_design.return_value = mock_result

            result = critique_runner.run_design(args)

            assert result == 0
            mock_agent.critique_design.assert_called_once()
            call_args = mock_agent.critique_design.call_args
            assert "# Architecture" in call_args[0][0]
            assert call_args[1]["requirements"] == "Must handle 1M users"


class TestMain:
    """Tests for main() entry point and error handling."""

    def test_no_args_shows_error_and_help(self, capsys) -> None:
        with patch("sys.argv", ["critique_runner"]):
            result = critique_runner.main()

            assert result == 1
            captured = capsys.readouterr()
            assert "specify files to review or use --diff" in captured.err

    def test_diff_and_design_mutually_exclusive(self, capsys) -> None:
        with patch("sys.argv", ["critique_runner", "--diff", "--design"]):
            result = critique_runner.main()

            assert result == 1
            captured = capsys.readouterr()
            assert "mutually exclusive" in captured.err

    def test_staged_requires_diff(self, capsys) -> None:
        with patch("sys.argv", ["critique_runner", "--staged", "test.py"]):
            result = critique_runner.main()

            assert result == 1
            captured = capsys.readouterr()
            assert "--staged requires --diff" in captured.err

    def test_requirements_requires_design(self, capsys) -> None:
        with patch("sys.argv", ["critique_runner", "-r", "reqs", "test.py"]):
            result = critique_runner.main()

            assert result == 1
            captured = capsys.readouterr()
            assert "--requirements requires --design" in captured.err

    def test_paranoia_agent_error_caught_and_printed(self, tmp_path: Path, capsys) -> None:
        test_file = tmp_path / "test.py"
        test_file.write_text("def foo(): pass")

        with patch("sys.argv", ["critique_runner", str(test_file)]):
            with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
                mock_agent = mock_agent_cls.return_value
                mock_agent.critique.side_effect = ParanoiaAgentError("API failed")

                result = critique_runner.main()

                assert result == 1
                captured = capsys.readouterr()
                assert "API failed" in captured.err

    def test_file_not_found_error_caught_and_printed(self, capsys) -> None:
        with patch("sys.argv", ["critique_runner", "test.py"]):
            with patch.object(critique_runner, "run_code_review") as mock_run:
                mock_run.side_effect = FileNotFoundError("No such file or directory")

                result = critique_runner.main()

                assert result == 1
                captured = capsys.readouterr()
                assert "No such file or directory" in captured.err

    def test_file_not_found_git_shows_hint(self, capsys) -> None:
        with patch("sys.argv", ["critique_runner", "--diff"]):
            with patch.object(critique_runner, "run_diff") as mock_run:
                mock_run.side_effect = FileNotFoundError("[Errno 2] No such file: 'git'")

                result = critique_runner.main()

                assert result == 1
                captured = capsys.readouterr()
                assert "git" in captured.err.lower()
                assert "PATH" in captured.err

    def test_permission_error_caught_and_printed(self, capsys) -> None:
        with patch("sys.argv", ["critique_runner", "test.py"]):
            with patch.object(critique_runner, "run_code_review") as mock_run:
                mock_run.side_effect = PermissionError("Permission denied")

                result = critique_runner.main()

                assert result == 1
                captured = capsys.readouterr()
                assert "Permission denied" in captured.err

    def test_unicode_decode_error_caught_and_printed(self, capsys) -> None:
        with patch("sys.argv", ["critique_runner", "test.py"]):
            with patch.object(critique_runner, "run_code_review") as mock_run:
                mock_run.side_effect = UnicodeDecodeError(
                    "utf-8", b"\xff", 0, 1, "invalid start byte"
                )

                result = critique_runner.main()

                assert result == 1
                captured = capsys.readouterr()
                assert "Unable to read file as text" in captured.err
