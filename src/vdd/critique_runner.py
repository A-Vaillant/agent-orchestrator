#!/usr/bin/env python3
"""Critique runner for the /critique skill.

This script simplifies invoking the Paranoia Agent from Claude Code skills,
avoiding the need for inline `uv run python -c` invocations.

Usage:
    uv run python -m vdd.critique_runner file <path> [--context <ctx>]
    uv run python -m vdd.critique_runner files <path1> <path2> ... [--context <ctx>]
    uv run python -m vdd.critique_runner diff [--context <ctx>] [--staged]
    uv run python -m vdd.critique_runner design <path> [--requirements <reqs>]
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from .paranoia_agent import ParanoiaAgent, ParanoiaAgentError, CritiqueResult


def print_result(result: CritiqueResult) -> None:
    """Print critique result in a consistent format."""
    print(result.raw_response)
    print()
    print("=" * 60)
    print(f"Score: {result.score}/10")
    print(f"Hallucinated: {result.hallucinated}")
    print()
    print("The Bad:")
    for item in result.the_bad:
        print(f"  - {item}")


def run_file(args: argparse.Namespace) -> int:
    """Critique a single file."""
    path = Path(args.file)
    if not path.exists():
        print(f"Error: {path} does not exist", file=sys.stderr)
        return 1

    agent = ParanoiaAgent(model=args.model)
    result = agent.critique(
        path.read_text(),
        file_path=str(path),
        context=args.context,
    )
    print_result(result)
    return 0


def run_files(args: argparse.Namespace) -> int:
    """Critique multiple files combined."""
    if not args.files:
        print("No files to review", file=sys.stderr)
        return 1

    parts = []
    for file_path in args.files:
        path = Path(file_path)
        if not path.exists():
            print(f"Error: {path} does not exist", file=sys.stderr)
            return 1
        parts.append(f"# {path}\n{path.read_text()}")

    combined = "\n\n".join(parts)

    # Rough token estimate: 1 char ≈ 0.25 tokens
    # Gemini 2.0 Flash has ~1M token context, but prompt overhead reduces usable space
    estimated_tokens = len(combined) // 4
    if estimated_tokens > 800_000:  # Conservative limit
        print(
            f"Warning: Combined files (~{estimated_tokens} tokens) may exceed model limits",
            file=sys.stderr,
        )
        print("Consider reviewing files separately", file=sys.stderr)

    agent = ParanoiaAgent(model=args.model)
    result = agent.critique(combined, context=args.context)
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
        )
        if check.returncode != 0:
            print("Error: not a git repository", file=sys.stderr)
            return 1

        cmd = ["git", "diff", "--staged"] if args.staged else ["git", "diff"]
        proc = subprocess.run(cmd, capture_output=True, text=True)

        if proc.returncode != 0:
            print(f"Error: git diff failed: {proc.stderr}", file=sys.stderr)
            return 1

        diff = proc.stdout
        if not diff.strip():
            print("No changes to review", file=sys.stderr)
            return 1

        agent = ParanoiaAgent(model=args.model)
        result = agent.critique_diff(diff, context=args.context)
        print_result(result)
        return 0
    except FileNotFoundError:
        print("Error: git executable not found", file=sys.stderr)
        print("Hint: Ensure git is installed and in your PATH", file=sys.stderr)
        return 1


def run_design(args: argparse.Namespace) -> int:
    """Critique a design document."""
    path = Path(args.file)
    if not path.exists():
        print(f"Error: {path} does not exist", file=sys.stderr)
        return 1

    agent = ParanoiaAgent(model=args.model)
    result = agent.critique_design(path.read_text(), requirements=args.requirements)
    print_result(result)
    return 0


def main() -> int:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Run Paranoia Agent critiques",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--model", help="Gemini model override")

    subparsers = parser.add_subparsers(dest="command", required=True)

    # Single file
    file_p = subparsers.add_parser("file", help="Critique a single file")
    file_p.add_argument("file", help="File to critique")
    file_p.add_argument("-c", "--context", help="Additional context")
    file_p.set_defaults(func=run_file)

    # Multiple files
    files_p = subparsers.add_parser("files", help="Critique multiple files combined")
    files_p.add_argument("files", nargs="+", help="Files to critique")
    files_p.add_argument("-c", "--context", help="Additional context")
    files_p.set_defaults(func=run_files)

    # Diff
    diff_p = subparsers.add_parser("diff", help="Critique git diff")
    diff_p.add_argument("-c", "--context", help="Description of changes")
    diff_p.add_argument("--staged", action="store_true", help="Staged changes only")
    diff_p.set_defaults(func=run_diff)

    # Design
    design_p = subparsers.add_parser("design", help="Critique a design document")
    design_p.add_argument("file", help="Design document")
    design_p.add_argument("-r", "--requirements", help="Original requirements")
    design_p.set_defaults(func=run_design)

    args = parser.parse_args()

    try:
        return args.func(args)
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
