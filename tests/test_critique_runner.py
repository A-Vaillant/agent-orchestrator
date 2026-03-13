"""Tests for the critique_runner CLI."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest
from click.testing import CliRunner

from src.vdd import critique_runner
from src.vdd.critique_runner import (
    _discover_tests,
    _expand_paths,
    _check_token_budget,
    _context_window_for_model,
    _WARN_FRACTION,
    main,
)
from src.vdd.model_registry import DEFAULT_CONTEXT_WINDOW
from src.vdd.paranoia_agent import ParanoiaAgentError


class TestExpandPaths:
    """Tests for _expand_paths directory expansion."""

    def test_single_file_passthrough(self, tmp_path: Path) -> None:
        f = tmp_path / "foo.py"
        f.write_text("# hi")
        resolved, errors = _expand_paths([str(f)])
        assert resolved == [f]
        assert errors == 0

    def test_nonexistent_path_counts_error(self, tmp_path: Path) -> None:
        runner = CliRunner()
        with runner.isolated_filesystem():
            resolved, errors = _expand_paths([str(tmp_path / "ghost.py")])
            assert resolved == []
            assert errors == 1

    def test_directory_expands_to_code_files(self, tmp_path: Path) -> None:
        (tmp_path / "a.py").write_text("# a")
        (tmp_path / "b.ts").write_text("// b")
        (tmp_path / "readme.txt").write_text("ignore me")
        resolved, errors = _expand_paths([str(tmp_path)])
        assert errors == 0
        suffixes = {p.suffix for p in resolved}
        assert ".py" in suffixes
        assert ".ts" in suffixes
        assert ".txt" not in suffixes

    def test_directory_recurses_into_subdirs(self, tmp_path: Path) -> None:
        sub = tmp_path / "sub"
        sub.mkdir()
        deep = sub / "deep.py"
        deep.write_text("# deep")
        resolved, errors = _expand_paths([str(tmp_path)])
        assert errors == 0
        assert deep in resolved

    def test_empty_directory_warns(self, tmp_path: Path) -> None:
        resolved, errors = _expand_paths([str(tmp_path)])
        assert errors == 0
        assert resolved == []

    def test_mixed_file_and_directory(self, tmp_path: Path) -> None:
        f = tmp_path / "explicit.py"
        f.write_text("# explicit")
        sub = tmp_path / "sub"
        sub.mkdir()
        nested = sub / "nested.py"
        nested.write_text("# nested")
        resolved, errors = _expand_paths([str(f), str(sub)])
        assert errors == 0
        assert f in resolved
        assert nested in resolved

    def test_excludes_dotdirs(self, tmp_path: Path) -> None:
        """Should skip .vdd/, .git/, and other hidden directories."""
        vdd_dir = tmp_path / ".vdd" / "pipelines"
        vdd_dir.mkdir(parents=True)
        (vdd_dir / "state.json").write_text("{}")
        git_dir = tmp_path / ".git" / "objects"
        git_dir.mkdir(parents=True)
        (git_dir / "pack.py").write_text("# git internal")
        # Legit file should still be found
        (tmp_path / "real.py").write_text("# real code")
        resolved, errors = _expand_paths([str(tmp_path)])
        assert errors == 0
        names = {p.name for p in resolved}
        assert "real.py" in names
        assert "state.json" not in names
        assert "pack.py" not in names

    def test_excludes_pycache(self, tmp_path: Path) -> None:
        cache = tmp_path / "__pycache__"
        cache.mkdir()
        (cache / "mod.cpython-311.pyc").write_text("bytecode")
        (tmp_path / "mod.py").write_text("# source")
        resolved, _ = _expand_paths([str(tmp_path)])
        names = {p.name for p in resolved}
        assert "mod.py" in names
        assert "mod.cpython-311.pyc" not in names

    def test_ignores_non_code_extensions(self, tmp_path: Path) -> None:
        (tmp_path / "binary.exe").write_text("not code")
        (tmp_path / "data.csv").write_text("a,b,c")
        resolved, errors = _expand_paths([str(tmp_path)])
        assert resolved == []

    def test_multiple_errors_accumulate(self, tmp_path: Path) -> None:
        _, errors = _expand_paths([
            str(tmp_path / "missing1.py"),
            str(tmp_path / "missing2.py"),
        ])
        assert errors == 2


class TestContextWindowForModel:
    """Tests for _context_window_for_model lookup."""

    def test_known_gemini_model(self) -> None:
        assert _context_window_for_model("google/gemini-2.0-flash") == 800_000

    def test_known_claude_model(self) -> None:
        assert _context_window_for_model("anthropic/claude-sonnet-4-6") == 160_000

    def test_unknown_model_returns_default(self) -> None:
        assert _context_window_for_model("unknown/model-x") == DEFAULT_CONTEXT_WINDOW

    def test_none_returns_default(self) -> None:
        assert _context_window_for_model(None) == DEFAULT_CONTEXT_WINDOW

    def test_prefix_match(self) -> None:
        # Versioned suffix not in map should still match by prefix
        result = _context_window_for_model("google/gemini-2.0-flash:some-variant")
        assert result == 800_000


class TestCheckTokenBudget:
    """Tests for _check_token_budget threshold logic."""

    # Use a fixed model so thresholds are deterministic
    MODEL = "anthropic/claude-sonnet-4-6"  # hard_limit=160_000, warn=80_000

    def test_below_warn_threshold_proceeds(self) -> None:
        assert _check_token_budget(10_000, "test", self.MODEL) is True

    def test_above_hard_limit_aborts(self) -> None:
        assert _check_token_budget(200_000, "test", self.MODEL) is False

    def test_warn_threshold_non_tty_aborts(self) -> None:
        with patch("sys.stdin.isatty", return_value=False):
            result = _check_token_budget(100_000, "test", self.MODEL)
        assert result is False

    def test_warn_threshold_tty_yes_proceeds(self) -> None:
        with patch("sys.stdin.isatty", return_value=True):
            with patch("builtins.input", return_value="y"):
                result = _check_token_budget(100_000, "test", self.MODEL)
        assert result is True

    def test_warn_threshold_tty_no_aborts(self) -> None:
        with patch("sys.stdin.isatty", return_value=True):
            with patch("builtins.input", return_value="n"):
                result = _check_token_budget(100_000, "test", self.MODEL)
        assert result is False

    def test_warn_threshold_tty_empty_aborts(self) -> None:
        with patch("sys.stdin.isatty", return_value=True):
            with patch("builtins.input", return_value=""):
                result = _check_token_budget(100_000, "test", self.MODEL)
        assert result is False

    def test_warn_threshold_eof_aborts(self) -> None:
        with patch("sys.stdin.isatty", return_value=True):
            with patch("builtins.input", side_effect=EOFError):
                result = _check_token_budget(100_000, "test", self.MODEL)
        assert result is False

    def test_zero_tokens_proceeds_silently(self) -> None:
        assert _check_token_budget(0, "test", self.MODEL) is True

    def test_unknown_model_uses_default_limit(self) -> None:
        # Just above default hard limit
        result = _check_token_budget(DEFAULT_CONTEXT_WINDOW + 1, "test", "unknown/model")
        assert result is False


class TestDiscoverTests:
    """Tests for _discover_tests test file discovery."""

    def test_finds_matching_test_file(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)
        src = tmp_path / "src" / "foo.py"
        src.parent.mkdir()
        src.write_text("# source")
        test = tmp_path / "tests" / "test_foo.py"
        test.parent.mkdir()
        test.write_text("# test")

        result = _discover_tests([src])
        assert len(result) == 1
        assert result[0].name == "test_foo.py"

    def test_skips_test_files(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)
        test_file = tmp_path / "tests" / "test_foo.py"
        test_file.parent.mkdir()
        test_file.write_text("# test")

        result = _discover_tests([test_file])
        assert result == []

    def test_warns_on_missing(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)
        src = tmp_path / "orphan.py"
        src.write_text("# no test")

        result = _discover_tests([src])
        assert result == []

    def test_skips_directories(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)
        d = tmp_path / "somedir"
        d.mkdir()

        result = _discover_tests([d])
        assert result == []

    def test_deduplicates(self, tmp_path: Path, monkeypatch) -> None:
        """Same source file listed twice doesn't produce duplicate test entries."""
        monkeypatch.chdir(tmp_path)
        src = tmp_path / "foo.py"
        src.write_text("# source")
        test = tmp_path / "test_foo.py"
        test.write_text("# test")

        result = _discover_tests([src, src])
        assert len(result) == 1


class TestRunCodeReview:
    """Tests for code review mode."""

    def test_file_not_found_returns_error(self, tmp_path: Path) -> None:
        result = critique_runner.run_code_review(
            files=(str(tmp_path / "nonexistent.py"),),
            model=None, context=None, output=None, with_tests=False,
        )
        assert result == 1

    def test_single_file_calls_agent_with_content(self, tmp_path: Path) -> None:
        test_file = tmp_path / "test.py"
        test_file.write_text("def foo(): pass")

        mock_result = MagicMock()
        mock_result.raw_response = "response"
        mock_result.score = 7
        mock_result.hallucinated = False
        mock_result.the_bad = ["issue"]

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result

            result = critique_runner.run_code_review(
                files=(str(test_file),),
                model=None, context="test context", output=None, with_tests=False,
            )

            assert result == 0
            mock_agent.critique.assert_called_once()
            call_kwargs = mock_agent.critique.call_args
            assert "def foo(): pass" in call_kwargs[0][0]
            assert call_kwargs[1]["context"] == "test context"

    def test_empty_file_proceeds_without_warning(self, tmp_path: Path) -> None:
        empty_file = tmp_path / "empty.py"
        empty_file.write_text("")

        mock_result = MagicMock()
        mock_result.score = 9
        mock_result.hallucinated = True
        mock_result.the_bad = []

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result

            result = critique_runner.run_code_review(
                files=(str(empty_file),),
                model="anthropic/claude-sonnet-4-6",
                context=None, output=None, with_tests=False,
            )

            assert result == 0
            mock_agent.critique.assert_called_once()
            assert mock_agent.critique.call_args[0][0] == ""

    def test_one_file_missing_returns_error(self, tmp_path: Path) -> None:
        existing = tmp_path / "exists.py"
        existing.write_text("# exists")

        result = critique_runner.run_code_review(
            files=(str(existing), str(tmp_path / "missing.py")),
            model=None, context=None, output=None, with_tests=False,
        )
        assert result == 1

    def test_empty_files_list_returns_error(self) -> None:
        result = critique_runner.run_code_review(
            files=(), model=None, context=None, output=None, with_tests=False,
        )
        assert result == 1

    def test_large_file_in_warn_range_prompts_and_proceeds(self, tmp_path: Path) -> None:
        model = "anthropic/claude-sonnet-4-6"
        large_content = "x" * 400_000
        file1 = tmp_path / "large.py"
        file1.write_text(large_content)

        mock_result = MagicMock()
        mock_result.score = 8
        mock_result.hallucinated = False
        mock_result.the_bad = []

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result
            with patch("sys.stdin.isatty", return_value=True):
                with patch("builtins.input", return_value="y"):
                    result = critique_runner.run_code_review(
                        files=(str(file1),),
                        model=model, context=None, output=None, with_tests=False,
                    )

            assert result == 0
            mock_agent.critique.assert_called_once()

    def test_file_exceeding_hard_limit_aborts(self, tmp_path: Path) -> None:
        model = "anthropic/claude-sonnet-4-6"
        large_content = "x" * 700_000
        file1 = tmp_path / "huge.py"
        file1.write_text(large_content)

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            result = critique_runner.run_code_review(
                files=(str(file1),),
                model=model, context=None, output=None, with_tests=False,
            )
            assert result == 1
            mock_agent_cls.assert_not_called()

    def test_directory_expands_and_reviews_files(self, tmp_path: Path) -> None:
        sub = tmp_path / "tests"
        sub.mkdir()
        (sub / "test_a.py").write_text("def test_a(): pass")
        (sub / "test_b.py").write_text("def test_b(): pass")

        mock_result = MagicMock()
        mock_result.score = 8
        mock_result.hallucinated = False
        mock_result.the_bad = []

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result

            result = critique_runner.run_code_review(
                files=(str(sub),),
                model=None, context=None, output=None, with_tests=False,
            )

            assert result == 0
            combined = mock_agent.critique.call_args[0][0]
            assert "test_a" in combined
            assert "test_b" in combined

    def test_empty_directory_returns_error(self, tmp_path: Path) -> None:
        sub = tmp_path / "empty"
        sub.mkdir()

        result = critique_runner.run_code_review(
            files=(str(sub),),
            model=None, context=None, output=None, with_tests=False,
        )
        assert result == 1

    def test_combines_multiple_files_with_headers(self, tmp_path: Path) -> None:
        file1 = tmp_path / "a.py"
        file1.write_text("# file a")
        file2 = tmp_path / "b.py"
        file2.write_text("# file b")

        mock_result = MagicMock()
        mock_result.raw_response = "response"
        mock_result.score = 8
        mock_result.hallucinated = False
        mock_result.the_bad = []

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result

            result = critique_runner.run_code_review(
                files=(str(file1), str(file2)),
                model=None, context=None, output=None, with_tests=False,
            )

            assert result == 0
            call_args = mock_agent.critique.call_args[0][0]
            assert f"# {file1}" in call_args
            assert "# file a" in call_args
            assert f"# {file2}" in call_args
            assert "# file b" in call_args

    def test_output_flag_writes_markdown_file(self, tmp_path: Path) -> None:
        src_file = tmp_path / "foo.py"
        src_file.write_text("def foo(): pass")
        output_file = tmp_path / "out" / "review.md"

        mock_result = MagicMock()
        mock_result.score = 8
        mock_result.hallucinated = True
        mock_result.the_bad = []
        mock_result.the_good = []
        mock_result.the_questionable = []
        mock_result.verdict = "Solid."
        mock_result.raw_response = "raw"

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result

            result = critique_runner.run_code_review(
                files=(str(src_file),),
                model=None, context=None, output=str(output_file), with_tests=False,
            )

            assert result == 0
            assert output_file.exists()
            content = output_file.read_text()
            assert "Score" in content
            assert "Hallucinated" in content


class TestRunDiff:
    """Tests for diff review mode."""

    def test_git_not_found_returns_error(self) -> None:
        with patch("src.vdd.critique_runner.subprocess.run") as mock_run:
            mock_run.side_effect = FileNotFoundError("[Errno 2] No such file or directory: 'git'")
            result = critique_runner.run_diff(
                staged=False, model=None, context=None, output=None,
            )
            assert result == 1

    def test_not_a_git_repo_returns_error(self) -> None:
        with patch("src.vdd.critique_runner.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="")
            result = critique_runner.run_diff(
                staged=False, model=None, context=None, output=None,
            )
            assert result == 1

    def test_git_diff_failure_returns_error(self) -> None:
        with patch("src.vdd.critique_runner.subprocess.run") as mock_run:
            mock_run.side_effect = [
                MagicMock(returncode=0),
                MagicMock(returncode=128, stdout="", stderr="fatal: bad revision"),
            ]
            result = critique_runner.run_diff(
                staged=False, model=None, context=None, output=None,
            )
            assert result == 1

    def test_no_changes_returns_error(self) -> None:
        with patch("src.vdd.critique_runner.subprocess.run") as mock_run:
            mock_run.side_effect = [
                MagicMock(returncode=0),
                MagicMock(returncode=0, stdout="", stderr=""),
            ]
            result = critique_runner.run_diff(
                staged=False, model=None, context=None, output=None,
            )
            assert result == 1

    def test_staged_with_no_staged_changes_returns_error(self) -> None:
        with patch("src.vdd.critique_runner.subprocess.run") as mock_run:
            mock_run.side_effect = [
                MagicMock(returncode=0),
                MagicMock(returncode=0, stdout="", stderr=""),
            ]
            result = critique_runner.run_diff(
                staged=True, model=None, context=None, output=None,
            )
            assert result == 1
            # Verify --staged was passed to git diff
            diff_call = mock_run.call_args_list[1]
            assert "--staged" in diff_call[0][0]

    def test_staged_flag_uses_staged_diff(self) -> None:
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

                result = critique_runner.run_diff(
                    staged=True, model=None, context=None, output=None,
                )

                assert result == 0
                diff_call = mock_run.call_args_list[1]
                assert "--staged" in diff_call[0][0]
                mock_agent.critique_diff.assert_called_once()
                call_args = mock_agent.critique_diff.call_args
                assert call_args[0][0] == "+new line"


class TestRunDesign:
    """Tests for design review mode."""

    def test_no_files_returns_error(self) -> None:
        result = critique_runner.run_design(
            files=(), model=None, requirements=None, output=None,
        )
        assert result == 1

    def test_multiple_files_returns_error(self, tmp_path: Path) -> None:
        file1 = tmp_path / "doc1.md"
        file1.write_text("# Doc 1")
        file2 = tmp_path / "doc2.md"
        file2.write_text("# Doc 2")

        result = critique_runner.run_design(
            files=(str(file1), str(file2)),
            model=None, requirements=None, output=None,
        )
        assert result == 1

    def test_file_not_found_returns_error(self, tmp_path: Path) -> None:
        result = critique_runner.run_design(
            files=(str(tmp_path / "nonexistent.md"),),
            model=None, requirements=None, output=None,
        )
        assert result == 1

    def test_design_calls_agent_with_requirements(self, tmp_path: Path) -> None:
        design_file = tmp_path / "design.md"
        design_file.write_text("# Architecture\n\nOverview...")

        mock_result = MagicMock()
        mock_result.raw_response = "response"
        mock_result.score = 6
        mock_result.hallucinated = False
        mock_result.the_bad = []

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique_design.return_value = mock_result

            result = critique_runner.run_design(
                files=(str(design_file),),
                model=None, requirements="Must handle 1M users", output=None,
            )

            assert result == 0
            mock_agent.critique_design.assert_called_once()
            call_args = mock_agent.critique_design.call_args
            assert "# Architecture" in call_args[0][0]
            assert call_args[1]["requirements"] == "Must handle 1M users"


class TestMain:
    """Tests for main() click entry point and error handling."""

    def _invoke(self, args: list[str], **kwargs):
        runner = CliRunner()
        return runner.invoke(main, args, catch_exceptions=False, **kwargs)

    def test_no_args_shows_error(self) -> None:
        result = self._invoke([])
        assert result.exit_code == 1
        assert "specify files to review or use --diff" in result.stderr

    def test_help_flag(self) -> None:
        runner = CliRunner()
        result = runner.invoke(main, ["--help"])
        assert result.exit_code == 0
        assert "Adversarial code reviewer" in result.output

    def test_help_ai_flag(self) -> None:
        result = self._invoke(["--help-ai"])
        assert result.exit_code == 0
        assert "LLM usage reference" in result.output
        assert "Typical agent workflow" in result.output

    def test_diff_and_design_mutually_exclusive(self) -> None:
        result = self._invoke(["--diff", "--design"])
        assert result.exit_code == 1
        assert "mutually exclusive" in result.stderr

    def test_staged_requires_diff(self) -> None:
        result = self._invoke(["--staged", "test.py"])
        assert result.exit_code == 1
        assert "--staged requires --diff" in result.stderr

    def test_requirements_requires_design(self) -> None:
        result = self._invoke(["-r", "reqs", "test.py"])
        assert result.exit_code == 1
        assert "--requirements requires --design" in result.stderr

    def test_paranoia_agent_error_caught_and_printed(self, tmp_path: Path) -> None:
        test_file = tmp_path / "test.py"
        test_file.write_text("def foo(): pass")

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.side_effect = ParanoiaAgentError("API failed")

            result = self._invoke([str(test_file)])

            assert result.exit_code == 1
            assert "API failed" in result.stderr

    def test_file_not_found_error_caught_and_printed(self) -> None:
        with patch.object(critique_runner, "run_code_review") as mock_run:
            mock_run.side_effect = FileNotFoundError("No such file or directory")

            result = self._invoke(["test.py"])

            assert result.exit_code == 1
            assert "No such file or directory" in result.stderr

    def test_file_not_found_git_shows_hint(self) -> None:
        with patch.object(critique_runner, "run_diff") as mock_run:
            mock_run.side_effect = FileNotFoundError("[Errno 2] No such file: 'git'")

            result = self._invoke(["--diff"])

            assert result.exit_code == 1
            assert "git" in result.stderr.lower()
            assert "PATH" in result.stderr

    def test_permission_error_caught_and_printed(self) -> None:
        with patch.object(critique_runner, "run_code_review") as mock_run:
            mock_run.side_effect = PermissionError("Permission denied")

            result = self._invoke(["test.py"])

            assert result.exit_code == 1
            assert "Permission denied" in result.stderr

    def test_unicode_decode_error_caught_and_printed(self) -> None:
        with patch.object(critique_runner, "run_code_review") as mock_run:
            mock_run.side_effect = UnicodeDecodeError(
                "utf-8", b"\xff", 0, 1, "invalid start byte"
            )

            result = self._invoke(["test.py"])

            assert result.exit_code == 1
            assert "Unable to read file as text" in result.stderr

    def test_with_tests_and_diff_mutually_exclusive(self) -> None:
        result = self._invoke(["--diff", "--with-tests"])
        assert result.exit_code == 1
        assert "incompatible" in result.stderr

    def test_with_tests_and_design_mutually_exclusive(self) -> None:
        result = self._invoke(["--design", "--with-tests", "doc.md"])
        assert result.exit_code == 1
        assert "incompatible" in result.stderr

    def test_with_tests_integration(self, tmp_path: Path, monkeypatch) -> None:
        """End-to-end: --with-tests discovers and includes test files."""
        monkeypatch.chdir(tmp_path)
        src = tmp_path / "foo.py"
        src.write_text("def foo(): pass")
        tests_dir = tmp_path / "tests"
        tests_dir.mkdir()
        test_file = tests_dir / "test_foo.py"
        test_file.write_text("def test_foo(): pass")

        mock_result = MagicMock()
        mock_result.score = 8
        mock_result.hallucinated = False
        mock_result.the_bad = []

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result

            result = self._invoke(["--with-tests", str(src)])

            assert result.exit_code == 0
            combined = mock_agent.critique.call_args[0][0]
            assert "def foo(): pass" in combined
            assert "def test_foo(): pass" in combined
            assert "Found 1 test file" in result.stderr
