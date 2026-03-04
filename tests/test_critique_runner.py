"""Tests for the critique_runner CLI."""

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from src.vdd import critique_runner
from src.vdd.critique_runner import (
    _discover_tests,
    _expand_paths,
    _check_token_budget,
    _context_window_for_model,
    _DEFAULT_CONTEXT_WINDOW,
    _WARN_FRACTION,
)
from src.vdd.paranoia_agent import ParanoiaAgentError


class TestExpandPaths:
    """Tests for _expand_paths directory expansion."""

    def test_single_file_passthrough(self, tmp_path: Path) -> None:
        f = tmp_path / "foo.py"
        f.write_text("# hi")
        resolved, errors = _expand_paths([str(f)])
        assert resolved == [f]
        assert errors == 0

    def test_nonexistent_path_counts_error(self, tmp_path: Path, capsys) -> None:
        resolved, errors = _expand_paths([str(tmp_path / "ghost.py")])
        assert resolved == []
        assert errors == 1
        assert "does not exist" in capsys.readouterr().err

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

    def test_empty_directory_warns(self, tmp_path: Path, capsys) -> None:
        resolved, errors = _expand_paths([str(tmp_path)])
        assert errors == 0
        assert resolved == []
        assert "no code files found" in capsys.readouterr().err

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

    def test_multiple_errors_accumulate(self, tmp_path: Path, capsys) -> None:
        _, errors = _expand_paths([
            str(tmp_path / "missing1.py"),
            str(tmp_path / "missing2.py"),
        ])
        assert errors == 2
        err = capsys.readouterr().err
        assert "missing1.py" in err
        assert "missing2.py" in err
        assert err.count("does not exist") == 2


class TestContextWindowForModel:
    """Tests for _context_window_for_model lookup."""

    def test_known_gemini_model(self) -> None:
        assert _context_window_for_model("google/gemini-2.0-flash") == 800_000

    def test_known_claude_model(self) -> None:
        assert _context_window_for_model("anthropic/claude-sonnet-4-6") == 160_000

    def test_unknown_model_returns_default(self) -> None:
        assert _context_window_for_model("unknown/model-x") == _DEFAULT_CONTEXT_WINDOW

    def test_none_returns_default(self) -> None:
        assert _context_window_for_model(None) == _DEFAULT_CONTEXT_WINDOW

    def test_prefix_match(self) -> None:
        # Versioned suffix not in map should still match by prefix
        result = _context_window_for_model("google/gemini-2.0-flash:some-variant")
        assert result == 800_000


class TestCheckTokenBudget:
    """Tests for _check_token_budget threshold logic."""

    # Use a fixed model so thresholds are deterministic
    MODEL = "anthropic/claude-sonnet-4-6"  # hard_limit=160_000, warn=80_000

    def test_below_warn_threshold_proceeds(self, capsys) -> None:
        assert _check_token_budget(10_000, "test", self.MODEL) is True
        assert capsys.readouterr().err == ""

    def test_above_hard_limit_aborts(self, capsys) -> None:
        assert _check_token_budget(200_000, "test", self.MODEL) is False
        assert "exceeds" in capsys.readouterr().err

    def test_hard_limit_message_includes_model(self, capsys) -> None:
        _check_token_budget(200_000, "test", self.MODEL)
        assert self.MODEL in capsys.readouterr().err

    def test_warn_threshold_non_tty_aborts(self, capsys) -> None:
        with patch("sys.stdin.isatty", return_value=False):
            result = _check_token_budget(100_000, "test", self.MODEL)
        assert result is False
        err = capsys.readouterr().err
        assert "Warning" in err
        assert "Non-interactive" in err

    def test_warn_threshold_tty_yes_proceeds(self, capsys) -> None:
        with patch("sys.stdin.isatty", return_value=True):
            with patch("builtins.input", return_value="y"):
                result = _check_token_budget(100_000, "test", self.MODEL)
        assert result is True

    def test_warn_threshold_tty_no_aborts(self, capsys) -> None:
        with patch("sys.stdin.isatty", return_value=True):
            with patch("builtins.input", return_value="n"):
                result = _check_token_budget(100_000, "test", self.MODEL)
        assert result is False
        assert "Aborted" in capsys.readouterr().err

    def test_warn_threshold_tty_empty_aborts(self, capsys) -> None:
        with patch("sys.stdin.isatty", return_value=True):
            with patch("builtins.input", return_value=""):
                result = _check_token_budget(100_000, "test", self.MODEL)
        assert result is False

    def test_warn_threshold_eof_aborts(self, capsys) -> None:
        with patch("sys.stdin.isatty", return_value=True):
            with patch("builtins.input", side_effect=EOFError):
                result = _check_token_budget(100_000, "test", self.MODEL)
        assert result is False
        assert "Aborted" in capsys.readouterr().err

    def test_zero_tokens_proceeds_silently(self, capsys) -> None:
        assert _check_token_budget(0, "test", self.MODEL) is True
        assert capsys.readouterr().err == ""

    def test_unknown_model_uses_default_limit(self, capsys) -> None:
        # Just above default hard limit
        result = _check_token_budget(_DEFAULT_CONTEXT_WINDOW + 1, "test", "unknown/model")
        assert result is False
        assert "exceeds" in capsys.readouterr().err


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

    def test_warns_on_missing(self, tmp_path: Path, monkeypatch, capsys) -> None:
        monkeypatch.chdir(tmp_path)
        src = tmp_path / "orphan.py"
        src.write_text("# no test")

        result = _discover_tests([src])
        assert result == []
        assert "no test file found for" in capsys.readouterr().err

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

    def _make_args(self, **overrides):
        """Create args namespace with sensible defaults for run_code_review."""
        args = MagicMock()
        args.files = overrides.get("files", [])
        args.model = overrides.get("model", None)
        args.context = overrides.get("context", None)
        args.output = overrides.get("output", None)
        args.with_tests = overrides.get("with_tests", False)
        return args

    def test_file_not_found_returns_error(self, tmp_path: Path, capsys) -> None:
        args = self._make_args(files=[str(tmp_path / "nonexistent.py")])

        result = critique_runner.run_code_review(args)

        assert result == 1
        captured = capsys.readouterr()
        assert "does not exist" in captured.err

    def test_single_file_calls_agent_with_content(self, tmp_path: Path) -> None:
        test_file = tmp_path / "test.py"
        test_file.write_text("def foo(): pass")

        args = self._make_args(files=[str(test_file)], context="test context")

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

    def test_empty_file_proceeds_without_warning(self, tmp_path: Path, capsys) -> None:
        empty_file = tmp_path / "empty.py"
        empty_file.write_text("")

        args = self._make_args(files=[str(empty_file)], model="anthropic/claude-sonnet-4-6")

        mock_result = MagicMock()
        mock_result.score = 9
        mock_result.hallucinated = True
        mock_result.the_bad = []

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result

            result = critique_runner.run_code_review(args)

            assert result == 0
            err = capsys.readouterr().err
            assert "Warning" not in err  # No token budget warning
            assert "Reviewing" in err     # Progress message present
            mock_agent.critique.assert_called_once()
            assert mock_agent.critique.call_args[0][0] == ""

    def test_one_file_missing_returns_error(self, tmp_path: Path, capsys) -> None:
        existing = tmp_path / "exists.py"
        existing.write_text("# exists")

        args = self._make_args(files=[str(existing), str(tmp_path / "missing.py")])

        result = critique_runner.run_code_review(args)

        assert result == 1
        captured = capsys.readouterr()
        assert "does not exist" in captured.err

    def test_empty_files_list_returns_error(self, capsys) -> None:
        """Test that an empty files list exits gracefully."""
        args = self._make_args(files=[])

        result = critique_runner.run_code_review(args)

        assert result == 1
        captured = capsys.readouterr()
        assert "no files specified" in captured.err

    def test_large_file_in_warn_range_prompts_and_proceeds(self, tmp_path: Path, capsys) -> None:
        # Use a Claude model: hard_limit=160_000, warn=80_000
        # ~100k tokens (400k chars): above warn, below hard limit
        model = "anthropic/claude-sonnet-4-6"
        large_content = "x" * 400_000
        file1 = tmp_path / "large.py"
        file1.write_text(large_content)

        args = self._make_args(files=[str(file1)], model=model)

        mock_result = MagicMock()
        mock_result.score = 8
        mock_result.hallucinated = False
        mock_result.the_bad = []

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result
            with patch("sys.stdin.isatty", return_value=True):
                with patch("builtins.input", return_value="y"):
                    result = critique_runner.run_code_review(args)

            assert result == 0
            mock_agent.critique.assert_called_once()

    def test_file_exceeding_hard_limit_aborts(self, tmp_path: Path, capsys) -> None:
        # Use a Claude model: hard_limit=160_000 tokens = 640_000 chars
        model = "anthropic/claude-sonnet-4-6"
        large_content = "x" * 700_000  # ~175k tokens > 160k limit
        file1 = tmp_path / "huge.py"
        file1.write_text(large_content)

        args = self._make_args(files=[str(file1)], model=model)

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            result = critique_runner.run_code_review(args)

            assert result == 1
            mock_agent_cls.assert_not_called()
            assert "exceeds" in capsys.readouterr().err

    def test_directory_expands_and_reviews_files(self, tmp_path: Path) -> None:
        sub = tmp_path / "tests"
        sub.mkdir()
        (sub / "test_a.py").write_text("def test_a(): pass")
        (sub / "test_b.py").write_text("def test_b(): pass")

        args = self._make_args(files=[str(sub)])

        mock_result = MagicMock()
        mock_result.score = 8
        mock_result.hallucinated = False
        mock_result.the_bad = []

        with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
            mock_agent = mock_agent_cls.return_value
            mock_agent.critique.return_value = mock_result

            result = critique_runner.run_code_review(args)

            assert result == 0
            combined = mock_agent.critique.call_args[0][0]
            assert "test_a" in combined
            assert "test_b" in combined

    def test_empty_directory_returns_error(self, tmp_path: Path, capsys) -> None:
        sub = tmp_path / "empty"
        sub.mkdir()

        args = self._make_args(files=[str(sub)])

        result = critique_runner.run_code_review(args)

        assert result == 1
        assert "no files to review" in capsys.readouterr().err

    def test_combines_multiple_files_with_headers(self, tmp_path: Path) -> None:
        file1 = tmp_path / "a.py"
        file1.write_text("# file a")
        file2 = tmp_path / "b.py"
        file2.write_text("# file b")

        args = self._make_args(files=[str(file1), str(file2)])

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

    def test_output_flag_writes_markdown_file(self, tmp_path: Path) -> None:
        src_file = tmp_path / "foo.py"
        src_file.write_text("def foo(): pass")
        output_file = tmp_path / "out" / "review.md"

        args = self._make_args(files=[str(src_file)], output=str(output_file))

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

            result = critique_runner.run_code_review(args)

            assert result == 0
            assert output_file.exists()
            content = output_file.read_text()
            assert "Score" in content
            assert "Hallucinated" in content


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

    def test_staged_with_no_staged_changes_returns_error(self, capsys) -> None:
        args = MagicMock()
        args.staged = True
        args.context = None
        args.model = None
        args.output = None

        with patch("src.vdd.critique_runner.subprocess.run") as mock_run:
            mock_run.side_effect = [
                MagicMock(returncode=0),
                MagicMock(returncode=0, stdout="", stderr=""),
            ]

            result = critique_runner.run_diff(args)

            assert result == 1
            assert "No changes to review" in capsys.readouterr().err
            # Verify --staged was passed to git diff
            diff_call = mock_run.call_args_list[1]
            assert "--staged" in diff_call[0][0]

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

                result = critique_runner.run_diff(args)

                assert result == 0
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

    def test_with_tests_and_diff_mutually_exclusive(self, capsys) -> None:
        with patch("sys.argv", ["critique_runner", "--diff", "--with-tests"]):
            result = critique_runner.main()

            assert result == 1
            assert "incompatible" in capsys.readouterr().err

    def test_with_tests_and_design_mutually_exclusive(self, capsys) -> None:
        with patch("sys.argv", ["critique_runner", "--design", "--with-tests", "doc.md"]):
            result = critique_runner.main()

            assert result == 1
            assert "incompatible" in capsys.readouterr().err

    def test_with_tests_integration(self, tmp_path: Path, monkeypatch, capsys) -> None:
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

        with patch("sys.argv", ["critique_runner", "--with-tests", str(src)]):
            with patch.object(critique_runner, "ParanoiaAgent") as mock_agent_cls:
                mock_agent = mock_agent_cls.return_value
                mock_agent.critique.return_value = mock_result

                result = critique_runner.main()

                assert result == 0
                # Should have combined 2 files (source + discovered test)
                combined = mock_agent.critique.call_args[0][0]
                assert "def foo(): pass" in combined
                assert "def test_foo(): pass" in combined
                assert "Found 1 test file" in capsys.readouterr().err
