#!/usr/bin/env python3
"""Critique runner for the /critique skill.

This script simplifies invoking the Paranoia Agent from Claude Code skills,
avoiding the need for inline `uv run python -c` invocations.

Usage:
    uv run python -m vdd.critique_runner <path> [<path> ...] [--context <ctx>]
    uv run python -m vdd.critique_runner --diff [--context <ctx>] [--staged]
    uv run python -m vdd.critique_runner --design <path> [--requirements <reqs>]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from .paranoia_agent import ParanoiaAgent, ParanoiaAgentError, CritiqueResult


def format_result_markdown(result: CritiqueResult) -> str:
    """Format critique result as markdown."""
    lines = [
        "# Paranoia Agent Review",
        "",
        f"**Score:** {result.score}/10  ",
        f"**Hallucinated:** {result.hallucinated}",
        "",
    ]

    if result.the_good:
        lines.extend([
            "## The Good",
            "",
        ])
        for item in result.the_good:
            lines.append(f"- {item}")
        lines.append("")

    if result.the_questionable:
        lines.extend([
            "## The Questionable",
            "",
        ])
        for item in result.the_questionable:
            lines.append(f"- {item}")
        lines.append("")

    if result.the_bad:
        lines.extend([
            "## The Bad",
            "",
        ])
        for item in result.the_bad:
            lines.append(f"- {item}")
        lines.append("")

    if result.verdict:
        lines.extend([
            "## Verdict",
            "",
            result.verdict,
            "",
        ])

    lines.extend([
        "---",
        "",
        "## Full Response",
        "",
        result.raw_response,
    ])

    return "\n".join(lines)


def print_result(result: CritiqueResult) -> None:
    """Print critique result in a consistent format."""
    print(f"Score: {result.score}/10")
    print(f"Hallucinated: {result.hallucinated}")
    print()
    print("The Bad:")
    for item in result.the_bad:
        print(f"  - {item}")


def write_output(result: CritiqueResult, output_path: Path) -> None:
    """Write critique result to file in markdown format."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    markdown = format_result_markdown(result)
    output_path.write_text(markdown)
    print(f"Review written to {output_path}", file=sys.stderr)


# Known context window sizes (in tokens) for common OpenRouter models.
# Conservative: leaves ~20% headroom for prompt overhead and response.
_MODEL_CONTEXT_WINDOWS: dict[str, int] = {
    # Gemini
    "google/gemini-2.0-flash": 800_000,
    "google/gemini-2.0-flash-exp": 800_000,
    "google/gemini-1.5-pro": 800_000,
    "google/gemini-1.5-flash": 800_000,
    # Claude
    "anthropic/claude-opus-4-6": 160_000,
    "anthropic/claude-sonnet-4-6": 160_000,
    "anthropic/claude-haiku-4-5": 160_000,
    "anthropic/claude-3.5-sonnet": 160_000,
    "anthropic/claude-3-opus": 160_000,
    # OpenAI
    "openai/gpt-4o": 100_000,
    "openai/gpt-4-turbo": 100_000,
    "openai/o1": 100_000,
    "openai/o3-mini": 160_000,
}
_DEFAULT_CONTEXT_WINDOW = 100_000  # Conservative fallback for unknown models
_WARN_FRACTION = 0.5               # Warn at 50% of context window

_CODE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".go", ".rs", ".c", ".cpp",
    ".h", ".hpp", ".cs", ".rb", ".php", ".swift", ".kt", ".sh", ".bash",
    ".yaml", ".yml", ".toml", ".json", ".md",
}


def _context_window_for_model(model: str | None) -> int:
    """Return the conservative token limit for a given model identifier."""
    if model is None:
        return _DEFAULT_CONTEXT_WINDOW
    # Exact match first, then prefix match for versioned variants
    if model in _MODEL_CONTEXT_WINDOWS:
        return _MODEL_CONTEXT_WINDOWS[model]
    for known, limit in _MODEL_CONTEXT_WINDOWS.items():
        if model.startswith(known):
            return limit
    return _DEFAULT_CONTEXT_WINDOW


def _check_token_budget(estimated_tokens: int, label: str, model: str | None = None) -> bool:
    """Check estimated token count against model-specific thresholds.

    Returns True if the caller should proceed, False if it should abort.
    Prints warnings/errors to stderr. Prompts the user interactively when
    between the warn and hard thresholds and stdin is a TTY.
    """
    hard_limit = _context_window_for_model(model)
    warn_threshold = int(hard_limit * _WARN_FRACTION)

    if estimated_tokens > hard_limit:
        print(
            f"Error: {label} (~{estimated_tokens:,} tokens) exceeds the"
            f" {hard_limit:,}-token context limit for {model or 'unknown model'}."
            " Review fewer files.",
            file=sys.stderr,
        )
        return False

    if estimated_tokens > warn_threshold:
        print(
            f"Warning: {label} is large (~{estimated_tokens:,} tokens,"
            f" {hard_limit:,}-token limit for {model or 'unknown model'}).",
            file=sys.stderr,
        )
        if not sys.stdin.isatty():
            print("Non-interactive mode: aborting.", file=sys.stderr)
            return False
        try:
            answer = input("Continue anyway? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            print("Aborted.", file=sys.stderr)
            return False

    return True


def _discover_tests(paths: list[Path]) -> list[Path]:
    """Discover test files matching the given source files.

    For each source file ``src/foo.py``, searches cwd for ``**/test_foo.py``.
    Skips files whose stem already starts with ``test_`` and directories.
    Warns to stderr when no matching test is found.

    Returns a deduplicated list of discovered test paths.
    """
    seen: set[Path] = set()
    result: list[Path] = []
    cwd = Path.cwd()

    for path in paths:
        if path.is_dir():
            continue
        if path.stem.startswith("test_"):
            continue

        pattern = f"**/test_{path.stem}.py"
        matches = sorted(cwd.glob(pattern))
        if not matches:
            print(f"Warning: no test file found for {path}", file=sys.stderr)
            continue
        for match in matches:
            resolved = match.resolve()
            if resolved not in seen:
                seen.add(resolved)
                result.append(match)

    return result


def _expand_paths(raw_paths: list[str]) -> tuple[list[Path], int]:
    """Expand file and directory paths into a flat list of files.

    Returns (resolved_files, error_count).
    """
    resolved: list[Path] = []
    errors = 0
    for raw in raw_paths:
        path = Path(raw)
        if not path.exists():
            print(f"Error: {path} does not exist", file=sys.stderr)
            errors += 1
        elif path.is_dir():
            found = sorted(
                p for p in path.rglob("*")
                if p.is_file()
                and p.suffix in _CODE_EXTENSIONS
                and not any(part.startswith(".") for part in p.relative_to(path).parts)
                and "__pycache__" not in p.parts
            )
            if not found:
                print(f"Warning: no code files found in {path}", file=sys.stderr)
            resolved.extend(found)
        else:
            resolved.append(path)
    return resolved, errors


def run_code_review(args: argparse.Namespace) -> int:
    """Critique one or more code files or directories."""
    if not args.files:
        print("Error: no files specified", file=sys.stderr)
        return 1

    resolved, errors = _expand_paths(args.files)
    if errors:
        return 1
    if not resolved:
        print("Error: no files to review", file=sys.stderr)
        return 1

    if args.with_tests:
        discovered = _discover_tests(resolved)
        if discovered:
            print(f"Found {len(discovered)} test file(s)", file=sys.stderr)
            resolved.extend(discovered)

    # Single file: simpler path
    if len(resolved) == 1:
        path = resolved[0]
        content = path.read_text(encoding="utf-8")

        estimated_tokens = len(content) // 4
        if not _check_token_budget(estimated_tokens, f"file {path}", args.model):
            return 1

        agent = ParanoiaAgent(model=args.model)
        print(
            f"Reviewing {path} (~{estimated_tokens:,} tokens) via {agent.model}...",
            file=sys.stderr,
        )
        result = agent.critique(
            content,
            file_path=str(path),
            context=args.context,
        )
    else:
        # Multiple files: combine with headers
        parts = []
        for path in resolved:
            file_content = path.read_text(encoding="utf-8")
            parts.append(f"# {path}\n{file_content}")

        combined = "\n\n".join(parts)

        estimated_tokens = len(combined) // 4
        if not _check_token_budget(estimated_tokens, f"{len(resolved)} combined files", args.model):
            return 1

        agent = ParanoiaAgent(model=args.model)
        print(
            f"Reviewing {len(resolved)} files (~{estimated_tokens:,} tokens) via {agent.model}...",
            file=sys.stderr,
        )
        result = agent.critique(combined, context=args.context)

    if args.output:
        write_output(result, Path(args.output))
    else:
        print_result(result)
    return 0


def run_diff(args: argparse.Namespace) -> int:
    """Critique git diff."""
    try:
        # Verify we're in a git repository
        check = subprocess.run(
            ["git", "rev-parse", "--git-dir"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if check.returncode != 0:
            print("Error: not a git repository", file=sys.stderr)
            return 1

        cmd = ["git", "diff", "--staged"] if args.staged else ["git", "diff"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)

        if proc.returncode != 0:
            print(f"Error: git diff failed: {proc.stderr}", file=sys.stderr)
            return 1

        diff = proc.stdout
        if not diff.strip():
            print("No changes to review", file=sys.stderr)
            return 1

        estimated_tokens = len(diff) // 4
        agent = ParanoiaAgent(model=args.model)
        diff_type = "staged diff" if args.staged else "diff"
        print(
            f"Reviewing {diff_type} (~{estimated_tokens:,} tokens) via {agent.model}...",
            file=sys.stderr,
        )
        result = agent.critique_diff(diff, context=args.context)

        if args.output:
            write_output(result, Path(args.output))
        else:
            print_result(result)
        return 0
    except FileNotFoundError:
        print("Error: git executable not found", file=sys.stderr)
        print("Hint: Ensure git is installed and in your PATH", file=sys.stderr)
        return 1


def run_design(args: argparse.Namespace) -> int:
    """Critique a design document."""
    if not args.files:
        print("Error: --design requires a file path", file=sys.stderr)
        return 1

    if len(args.files) > 1:
        print("Error: --design accepts only one file", file=sys.stderr)
        return 1

    path = Path(args.files[0])
    if not path.exists():
        print(f"Error: {path} does not exist", file=sys.stderr)
        return 1

    content = path.read_text(encoding="utf-8")
    estimated_tokens = len(content) // 4
    agent = ParanoiaAgent(model=args.model)
    print(
        f"Reviewing design {path} (~{estimated_tokens:,} tokens) via {agent.model}...",
        file=sys.stderr,
    )
    result = agent.critique_design(content, requirements=args.requirements)

    if args.output:
        write_output(result, Path(args.output))
    else:
        print_result(result)
    return 0


def main() -> int:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Run Paranoia Agent critiques",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s src/foo.py                    # Review single file
  %(prog)s src/foo.py src/bar.py         # Review multiple files
  %(prog)s --diff                         # Review unstaged changes
  %(prog)s --diff --staged                # Review staged changes
  %(prog)s --design docs/arch.md          # Review design document
        """,
    )

    # Mode selection flags
    parser.add_argument("--diff", action="store_true", help="Review git diff instead of files")
    parser.add_argument("--design", action="store_true", help="Review as design document")
    parser.add_argument("--staged", action="store_true", help="Review staged changes (requires --diff)")
    parser.add_argument("--with-tests", action="store_true", help="Auto-discover and include test files")

    # Common options
    parser.add_argument(
        "--model",
        help="Model to use (e.g., anthropic/claude-3.5-sonnet). Overrides config default.",
    )
    parser.add_argument("-c", "--context", help="Additional context or description")
    parser.add_argument("-r", "--requirements", help="Original requirements (for --design)")
    parser.add_argument("-o", "--output", help="Write markdown output to file")

    # File paths (positional)
    parser.add_argument("files", nargs="*", help="Files to critique")

    args = parser.parse_args()

    # Validate mode combinations
    if args.diff and args.design:
        print("Error: --diff and --design are mutually exclusive", file=sys.stderr)
        return 1

    if args.with_tests and (args.diff or args.design):
        print("Error: --with-tests is incompatible with --diff and --design", file=sys.stderr)
        return 1

    if args.staged and not args.diff:
        print("Error: --staged requires --diff", file=sys.stderr)
        return 1

    if args.requirements and not args.design:
        print("Error: --requirements requires --design", file=sys.stderr)
        return 1

    # Route to appropriate handler
    try:
        if args.diff:
            return run_diff(args)
        elif args.design:
            return run_design(args)
        elif args.files:
            return run_code_review(args)
        else:
            print("Error: specify files to review or use --diff", file=sys.stderr)
            parser.print_help(sys.stderr)
            return 1
    except ParanoiaAgentError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        if "git" in str(e).lower():
            print("Hint: Ensure git is installed and in your PATH", file=sys.stderr)
        return 1
    except PermissionError as e:
        print(f"Error: Permission denied - {e}", file=sys.stderr)
        return 1
    except UnicodeDecodeError as e:
        print(f"Error: Unable to read file as text - {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
