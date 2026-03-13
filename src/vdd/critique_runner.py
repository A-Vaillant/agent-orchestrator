#!/usr/bin/env python3
"""Critique runner — CLI for the Paranoia Agent adversarial reviewer.

Uses click for argument parsing. Entry point: ``vdd-critique``.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

import click

logger = logging.getLogger("vdd")

from .model_registry import ModelRegistry
from .openrouter_client import CallRecord
from .paranoia_agent import ParanoiaAgent, ParanoiaAgentError, CritiqueResult
from .referee import Referee, RefereeError
from .telemetry import TelemetryStore


def _configure_logging(console_level: str) -> None:
    """Set up vdd logger for console output (telemetry goes to sqlite)."""
    vdd_logger = logging.getLogger("vdd")
    if vdd_logger.handlers:
        return
    vdd_logger.setLevel(logging.DEBUG)

    level = getattr(logging, console_level, logging.WARNING)
    if level < logging.WARNING:
        console_handler = logging.StreamHandler()
        console_handler.setLevel(level)
        console_handler.setFormatter(logging.Formatter(
            "%(asctime)s %(name)s %(levelname)s %(message)s", datefmt="%H:%M:%S",
        ))
        vdd_logger.addHandler(console_handler)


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
    click.echo(f"Score: {result.score}/10")
    click.echo(f"Hallucinated: {result.hallucinated}")
    click.echo()
    click.echo("The Bad:")
    for item in result.the_bad:
        click.echo(f"  - {item}")


def write_output(result: CritiqueResult, output_path: Path) -> None:
    """Write critique result to file in markdown format."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    markdown = format_result_markdown(result)
    output_path.write_text(markdown)
    click.echo(f"Review written to {output_path}", err=True)


def _record_telemetry(
    call_log: list[CallRecord], *, mode: str | None = None
) -> None:
    """Write call records to the sqlite telemetry store."""
    if not call_log:
        return
    store = TelemetryStore()
    try:
        store.record_batch(call_log, mode=mode)
    finally:
        store.close()


_REGISTRY = ModelRegistry()
_WARN_FRACTION = 0.5               # Warn at 50% of context window

_CODE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".go", ".rs", ".c", ".cpp",
    ".h", ".hpp", ".cs", ".rb", ".php", ".swift", ".kt", ".sh", ".bash",
    ".yaml", ".yml", ".toml", ".json", ".md",
}


def _context_window_for_model(model: str | None) -> int:
    """Return the conservative token limit for a given model identifier."""
    if model is None:
        return _REGISTRY.context_window("")
    return _REGISTRY.context_window(model)


def _check_token_budget(estimated_tokens: int, label: str, model: str | None = None) -> bool:
    """Check estimated token count against model-specific thresholds.

    Returns True if the caller should proceed, False if it should abort.
    Prints warnings/errors to stderr. Prompts the user interactively when
    between the warn and hard thresholds and stdin is a TTY.
    """
    hard_limit = _context_window_for_model(model)
    warn_threshold = int(hard_limit * _WARN_FRACTION)

    if estimated_tokens > hard_limit:
        click.echo(
            f"Error: {label} (~{estimated_tokens:,} tokens) exceeds the"
            f" {hard_limit:,}-token context limit for {model or 'unknown model'}."
            " Review fewer files.",
            err=True,
        )
        return False

    if estimated_tokens > warn_threshold:
        click.echo(
            f"Warning: {label} is large (~{estimated_tokens:,} tokens,"
            f" {hard_limit:,}-token limit for {model or 'unknown model'}).",
            err=True,
        )
        if not sys.stdin.isatty():
            click.echo("Non-interactive mode: aborting.", err=True)
            return False
        try:
            answer = input("Continue anyway? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes"):
            click.echo("Aborted.", err=True)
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
            click.echo(f"Warning: no test file found for {path}", err=True)
            continue
        for match in matches:
            resolved = match.resolve()
            if resolved not in seen:
                seen.add(resolved)
                result.append(match)

    return result


def _expand_paths(raw_paths: list[str] | tuple[str, ...]) -> tuple[list[Path], int]:
    """Expand file and directory paths into a flat list of files.

    Returns (resolved_files, error_count).
    """
    resolved: list[Path] = []
    errors = 0
    for raw in raw_paths:
        path = Path(raw)
        if not path.exists():
            click.echo(f"Error: {path} does not exist", err=True)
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
                click.echo(f"Warning: no code files found in {path}", err=True)
            resolved.extend(found)
        else:
            resolved.append(path)
    return resolved, errors


def run_code_review(
    files: tuple[str, ...],
    model: str | None,
    context: str | None,
    output: str | None,
    with_tests: bool,
    referee_model: str | None = None,
) -> int:
    """Critique one or more code files or directories."""
    if not files:
        click.echo("Error: no files specified", err=True)
        return 1

    resolved, errors = _expand_paths(files)
    if errors:
        return 1
    if not resolved:
        click.echo("Error: no files to review", err=True)
        return 1

    if with_tests:
        discovered = _discover_tests(resolved)
        if discovered:
            click.echo(f"Found {len(discovered)} test file(s)", err=True)
            resolved.extend(discovered)

    # Single file: simpler path
    if len(resolved) == 1:
        path = resolved[0]
        content = path.read_text(encoding="utf-8")

        estimated_tokens = len(content) // 4
        if not _check_token_budget(estimated_tokens, f"file {path}", model):
            return 1

        agent = ParanoiaAgent(model=model)
        click.echo(
            f"Reviewing {path} (~{estimated_tokens:,} tokens) via {agent.model}...",
            err=True,
        )
        result = agent.critique(
            content,
            file_path=str(path),
            context=context,
        )
    else:
        # Multiple files: combine with headers
        parts = []
        for path in resolved:
            file_content = path.read_text(encoding="utf-8")
            parts.append(f"# {path}\n{file_content}")

        combined = "\n\n".join(parts)

        estimated_tokens = len(combined) // 4
        if not _check_token_budget(estimated_tokens, f"{len(resolved)} combined files", model):
            return 1

        agent = ParanoiaAgent(model=model)
        click.echo(
            f"Reviewing {len(resolved)} files (~{estimated_tokens:,} tokens) via {agent.model}...",
            err=True,
        )
        result = agent.critique(combined, context=context)

    call_log = list(agent.client.call_log)
    if referee_model:
        result, referee_log = _run_referee(result, referee_model, resolved)
        call_log.extend(referee_log)

    if output:
        write_output(result, Path(output))
    else:
        print_result(result)
    _record_telemetry(call_log, mode="code")
    return 0


def run_diff(
    staged: bool,
    model: str | None,
    context: str | None,
    output: str | None,
    referee_model: str | None = None,
) -> int:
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
            click.echo("Error: not a git repository", err=True)
            return 1

        cmd = ["git", "diff", "--staged"] if staged else ["git", "diff"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)

        if proc.returncode != 0:
            click.echo(f"Error: git diff failed: {proc.stderr}", err=True)
            return 1

        diff = proc.stdout
        if not diff.strip():
            click.echo("No changes to review", err=True)
            return 1

        estimated_tokens = len(diff) // 4
        agent = ParanoiaAgent(model=model)
        diff_type = "staged diff" if staged else "diff"
        click.echo(
            f"Reviewing {diff_type} (~{estimated_tokens:,} tokens) via {agent.model}...",
            err=True,
        )
        result = agent.critique_diff(diff, context=context)

        call_log = list(agent.client.call_log)
        if referee_model:
            result, referee_log = _run_referee(result, referee_model, [])
            call_log.extend(referee_log)

        if output:
            write_output(result, Path(output))
        else:
            print_result(result)
        _record_telemetry(call_log, mode="diff")
        return 0
    except FileNotFoundError:
        click.echo("Error: git executable not found", err=True)
        click.echo("Hint: Ensure git is installed and in your PATH", err=True)
        return 1


def run_design(
    files: tuple[str, ...],
    model: str | None,
    requirements: str | None,
    output: str | None,
    referee_model: str | None = None,
) -> int:
    """Critique a design document."""
    if not files:
        click.echo("Error: --design requires a file path", err=True)
        return 1

    if len(files) > 1:
        click.echo("Error: --design accepts only one file", err=True)
        return 1

    path = Path(files[0])
    if not path.exists():
        click.echo(f"Error: {path} does not exist", err=True)
        return 1

    content = path.read_text(encoding="utf-8")
    estimated_tokens = len(content) // 4
    agent = ParanoiaAgent(model=model)
    click.echo(
        f"Reviewing design {path} (~{estimated_tokens:,} tokens) via {agent.model}...",
        err=True,
    )
    result = agent.critique_design(content, requirements=requirements)

    call_log = list(agent.client.call_log)
    if referee_model:
        result, referee_log = _run_referee(result, referee_model, [path])
        call_log.extend(referee_log)

    if output:
        write_output(result, Path(output))
    else:
        print_result(result)
    _record_telemetry(call_log, mode="design")
    return 0


def _get_default_referee_model() -> str:
    """Get the default referee model from config, or fall back to a sensible default."""
    from .config import get_referee_model
    return get_referee_model() or "anthropic/claude-sonnet-4-6"


def _resolve_model(model: str | None, weight: str | None) -> str | None:
    """Resolve model from explicit --model or --weight flag.

    --model takes precedence. --weight uses the registry to select.
    Returns None if neither is set (falls through to config default).
    """
    if model:
        return model
    if weight:
        return _REGISTRY.select_by_weight(weight)
    return None


def _run_referee(
    result: CritiqueResult,
    referee_model: str,
    resolved_paths: list[Path],
) -> tuple[CritiqueResult, list[CallRecord]]:
    """Run the referee on a critique result, return adjusted result + call log.

    Args:
        result: Original critique from the Paranoia Agent.
        referee_model: OpenRouter model ID for the referee.
        resolved_paths: List of file paths that were reviewed.

    Returns:
        (adjusted CritiqueResult, referee call records).
    """
    manifest: dict[str, int] = {}
    for p in resolved_paths:
        try:
            manifest[str(p)] = len(p.read_text(encoding="utf-8").splitlines())
        except OSError:
            manifest[str(p)] = 0

    def read_fn(path: str, start: int, end: int) -> str:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
        # 1-indexed, inclusive on both ends
        return "\n".join(lines[max(0, start - 1):end])

    referee = Referee(model=referee_model)
    click.echo(f"Running referee ({referee_model})...", err=True)
    verdict = referee.verify(result, manifest, read_fn)

    click.echo(f"\nReferee verdict: {verdict.commentary}", err=True)
    if verdict.dismissed:
        click.echo(f"  Dismissed: {len(verdict.dismissed)} finding(s)", err=True)
    if verdict.adjusted:
        click.echo(f"  Adjusted: {len(verdict.adjusted)} finding(s)", err=True)
    click.echo("", err=True)

    return referee.apply_to_critique(result, verdict), list(referee.client.call_log)


_AI_HELP = """\
# vdd-critique — LLM usage reference

Adversarial code reviewer. Sends code/diffs/designs to an external LLM
(via OpenRouter) for hyper-critical review. Returns score (1-10),
findings tagged [critical]/[real]/[nitpick]/[hypothetical], and
hallucinated flag. Exit condition: score >= 8 AND hallucinated = true.

## Modes (mutually exclusive)

  vdd-critique <file> [<file>...]          Code review (files or dirs)
  vdd-critique --diff [--staged]           Review git diff
  vdd-critique --design <file>             Review design document

## Options

  -c, --context <text>      Extra context for the reviewer
  -r, --requirements <text> Requirements (--design only)
  -o, --output <path>       Write markdown report to file
  --model <id>              OpenRouter model override
  --with-tests              Auto-discover test_*.py for source files

## Output (stdout unless -o)

  Score: N/10
  Hallucinated: true/false
  The Bad:
    - [severity] finding text

## Exit codes

  0 = success, 1 = error (missing files, no diff, token budget exceeded)

## Typical agent workflow

  1. Make changes
  2. Run: vdd-critique --diff --staged -c "description of changes"
  3. Parse score and findings from stdout
  4. If score < 8 or hallucinated is false: address findings, repeat
  5. If score >= 8 and hallucinated is true: done (Zero-Slop)

## Requirements

  - OPENROUTER_API_KEY env var (or ~/.config/vdd/config.toml)
  - git in PATH (for --diff mode)
"""


@click.command(
    epilog="""\b
examples:
  vdd-critique src/foo.py                    Review a file
  vdd-critique src/ tests/                   Review directories
  vdd-critique --diff                        Review unstaged changes
  vdd-critique --diff --staged               Review staged changes
  vdd-critique --design docs/arch.md         Review a design document
  vdd-critique src/foo.py --with-tests       Include matching test files
  vdd-critique --help-ai                     Machine-readable usage for LLMs""",
)
@click.argument("files", nargs=-1, type=click.Path())
@click.option("--diff", "diff_mode", is_flag=True, help="Review git diff instead of files.")
@click.option("--design", "design_mode", is_flag=True, help="Review as design document.")
@click.option("--staged", is_flag=True, help="Use staged changes (with --diff).")
@click.option("--with-tests", is_flag=True, help="Auto-discover and include test files.")
@click.option("--model", default=None, help="OpenRouter model override (e.g. google/gemini-2.0-flash).")
@click.option("-c", "--context", default=None, help="Additional context for the reviewer.")
@click.option("-r", "--requirements", default=None, help="Original requirements (with --design).")
@click.option("-o", "--output", default=None, help="Write markdown report to file.")
@click.option("--weight", type=click.Choice(["quality", "cost"]), default=None,
              help="Select critic model by weight strategy (quality or cost).")
@click.option("--referee", "referee_flag", is_flag=True, help="Run referee verification after critique.")
@click.option("--referee-model", default=None, help="OpenRouter model for referee (implies --referee).")
@click.option("--help-ai", is_flag=True, help="Print machine-readable usage for LLM agents.")
def main(
    files: tuple[str, ...],
    diff_mode: bool,
    design_mode: bool,
    staged: bool,
    with_tests: bool,
    model: str | None,
    context: str | None,
    requirements: str | None,
    output: str | None,
    weight: str | None,
    referee_flag: bool,
    referee_model: str | None,
    help_ai: bool,
) -> None:
    """Adversarial code reviewer via OpenRouter (Paranoia Agent)."""
    # Configure logging
    import os
    _configure_logging(os.environ.get("VDD_LOG_LEVEL", "WARNING").upper())

    if help_ai:
        click.echo(_AI_HELP)
        raise SystemExit(0)

    # Validate mode combinations
    if diff_mode and design_mode:
        click.echo("Error: --diff and --design are mutually exclusive", err=True)
        raise SystemExit(1)

    if with_tests and (diff_mode or design_mode):
        click.echo("Error: --with-tests is incompatible with --diff and --design", err=True)
        raise SystemExit(1)

    if staged and not diff_mode:
        click.echo("Error: --staged requires --diff", err=True)
        raise SystemExit(1)

    if requirements and not design_mode:
        click.echo("Error: --requirements requires --design", err=True)
        raise SystemExit(1)

    if model and weight:
        click.echo("Error: --model and --weight are mutually exclusive", err=True)
        raise SystemExit(1)

    # Resolve model from --model or --weight
    try:
        resolved_model = _resolve_model(model, weight)
    except ValueError as e:
        click.echo(f"Error: {e}", err=True)
        raise SystemExit(1)

    # --referee-model implies --referee
    effective_referee = referee_model if referee_model else (
        _get_default_referee_model() if referee_flag else None
    )

    # Route to appropriate handler
    try:
        if diff_mode:
            rc = run_diff(staged=staged, model=resolved_model, context=context,
                          output=output, referee_model=effective_referee)
        elif design_mode:
            rc = run_design(files=files, model=resolved_model, requirements=requirements,
                            output=output, referee_model=effective_referee)
        elif files:
            rc = run_code_review(files=files, model=resolved_model, context=context,
                                 output=output, with_tests=with_tests,
                                 referee_model=effective_referee)
        else:
            click.echo("Error: specify files to review or use --diff", err=True)
            raise SystemExit(1)
    except ParanoiaAgentError as e:
        click.echo(f"Error: {e}", err=True)
        raise SystemExit(1)
    except RefereeError as e:
        click.echo(f"Referee error: {e}", err=True)
        raise SystemExit(1)
    except FileNotFoundError as e:
        click.echo(f"Error: {e}", err=True)
        if "git" in str(e).lower():
            click.echo("Hint: Ensure git is installed and in your PATH", err=True)
        raise SystemExit(1)
    except PermissionError as e:
        click.echo(f"Error: Permission denied - {e}", err=True)
        raise SystemExit(1)
    except UnicodeDecodeError as e:
        click.echo(f"Error: Unable to read file as text - {e}", err=True)
        raise SystemExit(1)

    raise SystemExit(rc)


if __name__ == "__main__":
    main()
