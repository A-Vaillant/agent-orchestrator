"""CLI entry point for the VSDD pipeline orchestrator.

Uses click for argument parsing. Entry point: ``vdd-orchestrate``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import click

from .paranoia_agent import ParanoiaAgent, ParanoiaAgentError
from .pipeline.convergence import ConvergenceChecker
from .pipeline.models import Phase, PipelineState
from .pipeline.orchestrator import PipelineError, PipelineOrchestrator
from .tracker.file_tracker import FileTracker
from .tracker.protocol import TrackerProtocol


def _make_tracker(tracker_type: str, workspace: Path) -> TrackerProtocol:
    """Create a tracker instance by type name."""
    if tracker_type == "file":
        return FileTracker(path=workspace / ".vdd" / "tracker.json")
    if tracker_type == "chainlink":
        from .tracker.chainlink import ChainlinkTracker
        return ChainlinkTracker()
    raise ValueError(f"Unknown tracker type: {tracker_type}")


def _make_orchestrator(
    tracker_type: str, reviewer_model: str | None, workspace: Path
) -> PipelineOrchestrator:
    """Create an orchestrator from CLI options."""
    tracker = _make_tracker(tracker_type, workspace)
    try:
        reviewer = ParanoiaAgent(model=reviewer_model)
    except ParanoiaAgentError as e:
        click.echo(f"Error: {e}", err=True)
        raise SystemExit(1)

    return PipelineOrchestrator(
        tracker=tracker,
        reviewer=reviewer,
        workspace=workspace,
    )


def _load_state(workspace: Path, issue_id: str) -> PipelineState:
    try:
        return PipelineState.load(workspace, issue_id)
    except FileNotFoundError:
        click.echo(f"Error: no pipeline state for {issue_id}", err=True)
        raise SystemExit(1)


def _print_phase_result(result) -> None:
    """Print a phase result summary."""
    click.echo(f"\nPhase: {result.phase.value}", err=True)

    if result.critique_score is not None:
        click.echo(f"Score: {result.critique_score}/10", err=True)
        click.echo(f"Hallucinated: {result.critique_hallucinated}", err=True)

    if result.findings:
        actionable = [
            f for f in result.findings if f.severity in ("critical", "real")
        ]
        if actionable:
            click.echo(f"\nActionable findings ({len(actionable)}):", err=True)
            for f in actionable:
                click.echo(f"  [{f.severity}] {f.raw_text[:120]}", err=True)

    if result.notes:
        click.echo(f"\nNotes: {result.notes}", err=True)


_AI_HELP = """\
# vdd-orchestrate — LLM usage reference

Pipeline orchestrator for Verification-Driven Development. Manages the
lifecycle of features through phases: spec crystallization, test-first
scaffolding, implementation, adversarial refinement, and convergence.

## Commands

  vdd-orchestrate new <title> [options]    Create a new pipeline
  vdd-orchestrate next <issue-id>          Show what the pipeline needs next
  vdd-orchestrate submit <issue-id> [artifacts]  Submit artifacts, advance phase
  vdd-orchestrate status <issue-id>        Print pipeline status

## Phases (in order)

  spec_crystallization    → Write/refine the spec
  test_first              → Write tests before implementation
  implementation          → Write the implementation
  adversarial_refinement  → Paranoia Agent reviews, iterate until clean
  converged               → Done (score >= 8, hallucinated = true)

## Global options

  --workspace <dir>       Working directory (default: cwd)
  --tracker file|chainlink  Issue tracker backend (default: file)
  --reviewer-model <id>   OpenRouter model for reviews

## 'new' options

  -d, --description <text>   Feature description
  -p, --priority low|medium|high
  --start-phase <phase>      Skip earlier phases (e.g. adversarial_refinement)
  --spec <path>              Existing spec file
  --tests <path> [<path>...] Existing test files
  --impl <path> [<path>...]  Existing implementation files

## 'submit' options

  --spec <path>              Spec artifact
  --tests <path> [<path>...] Test artifacts
  --impl <path> [<path>...]  Implementation artifacts

## Output

  'next' prints: Phase, Action, Needs, Context, Findings
  'submit' prints: Phase, Score, Hallucinated, Actionable findings
  'status' prints: Phase, Iteration, Last score, Convergence status

## Typical agent workflow

  1. id=$(vdd-orchestrate new "Feature X" -d "description")
  2. vdd-orchestrate next $id          # see what's needed
  3. Create artifacts (spec/tests/impl)
  4. vdd-orchestrate submit $id --spec spec.md --tests test_x.py --impl x.py
  5. Parse findings, fix issues, repeat submit until converged
  6. vdd-orchestrate status $id        # verify convergence

## Requirements

  - OPENROUTER_API_KEY env var (or ~/.config/vdd/config.toml)
"""

_PHASE_CHOICES = [p.value for p in Phase if p != Phase.CONVERGED]


@click.group(
    epilog="""\b
examples:
  vdd-orchestrate new "Auth module" -d "OAuth2 flow"           Create pipeline
  vdd-orchestrate next 1                                       What's needed next
  vdd-orchestrate submit 1 --spec docs/auth_spec.md            Submit spec
  vdd-orchestrate submit 1 --impl src/auth.py --tests t.py     Submit code
  vdd-orchestrate status 1                                     Check convergence
  vdd-orchestrate --help-ai                                    LLM usage reference""",
    invoke_without_command=True,
)
@click.option("--workspace", default=".", help="Workspace directory (default: cwd).")
@click.option("--tracker", type=click.Choice(["file", "chainlink"]), default="file",
              help="Issue tracker backend (default: file).")
@click.option("--reviewer-model", default=None, help="Reviewer model (defaults to config default).")
@click.option("--help-ai", is_flag=True, help="Print machine-readable usage for LLM agents.")
@click.pass_context
def main(ctx: click.Context, workspace: str, tracker: str, reviewer_model: str | None, help_ai: bool) -> None:
    """VSDD pipeline orchestrator — manage feature lifecycle through adversarial review."""
    if help_ai:
        click.echo(_AI_HELP)
        raise SystemExit(0)

    ctx.ensure_object(dict)
    ctx.obj["workspace"] = workspace
    ctx.obj["tracker"] = tracker
    ctx.obj["reviewer_model"] = reviewer_model

    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help(), err=True)
        raise SystemExit(1)


@main.command()
@click.argument("title")
@click.option("-d", "--description", default=None, help="Feature description.")
@click.option("-p", "--priority", type=click.Choice(["low", "medium", "high"]), default="medium")
@click.option("--start-phase", type=click.Choice(_PHASE_CHOICES), default=None,
              help="Phase to start at (default: spec_crystallization).")
@click.option("--spec", default=None, help="Existing spec file path.")
@click.option("--tests", multiple=True, help="Existing test file path(s).")
@click.option("--impl", multiple=True, help="Existing implementation file path(s).")
@click.pass_context
def new(ctx: click.Context, title: str, description: str | None, priority: str,
        start_phase: str | None, spec: str | None, tests: tuple[str, ...], impl: tuple[str, ...]) -> None:
    """Create a new pipeline."""
    obj = ctx.obj
    workspace = Path(obj["workspace"])
    orchestrator = _make_orchestrator(obj["tracker"], obj["reviewer_model"], workspace)

    phase = Phase(start_phase) if start_phase else Phase.SPEC_CRYSTALLIZATION

    state = orchestrator.create_pipeline(
        title,
        description=description or "",
        priority=priority,
        start_phase=phase,
        spec_path=spec,
        test_paths=list(tests),
        impl_paths=list(impl),
    )

    click.echo(f"Pipeline created: {state.item_id}", err=True)
    click.echo(f"Phase: {state.current_phase.value}", err=True)
    click.echo(state.item_id)


@main.command("next")
@click.argument("issue_id")
@click.pass_context
def next_cmd(ctx: click.Context, issue_id: str) -> None:
    """Show what the pipeline needs next."""
    obj = ctx.obj
    workspace = Path(obj["workspace"])
    state = _load_state(workspace, issue_id)

    orchestrator = _make_orchestrator(obj["tracker"], obj["reviewer_model"], workspace)
    instruction = orchestrator.what_next(state)

    click.echo(f"Phase: {instruction.phase.value}")
    click.echo(f"Action: {instruction.action}")

    if instruction.needs:
        click.echo(f"Needs: {', '.join(instruction.needs)}")

    if instruction.context:
        click.echo("\nContext:")
        for key, val in instruction.context.items():
            if val:
                click.echo(f"  {key}: {val}")

    if instruction.findings:
        click.echo(f"\nFindings to address ({len(instruction.findings)}):")
        for f in instruction.findings:
            click.echo(f"  [{f.severity}] {f.raw_text[:120]}")


@main.command()
@click.argument("issue_id")
@click.option("--spec", default=None, help="Spec file path.")
@click.option("--tests", multiple=True, help="Test file path(s).")
@click.option("--impl", multiple=True, help="Implementation file path(s).")
@click.pass_context
def submit(ctx: click.Context, issue_id: str, spec: str | None,
           tests: tuple[str, ...], impl: tuple[str, ...]) -> None:
    """Submit artifacts and advance the pipeline."""
    obj = ctx.obj
    workspace = Path(obj["workspace"])
    state = _load_state(workspace, issue_id)
    orchestrator = _make_orchestrator(obj["tracker"], obj["reviewer_model"], workspace)

    artifacts: dict[str, str | list[str]] = {}
    if spec:
        artifacts["spec"] = spec
    if tests:
        artifacts["tests"] = list(tests) if len(tests) > 1 else tests[0]
    if impl:
        artifacts["impl"] = list(impl) if len(impl) > 1 else impl[0]

    try:
        result = orchestrator.submit(state, artifacts)
    except (PipelineError, ParanoiaAgentError) as e:
        click.echo(f"Error: {e}", err=True)
        raise SystemExit(1)

    _print_phase_result(result)
    click.echo(f"\nNext phase: {state.current_phase.value}")


@main.command()
@click.argument("issue_id")
@click.pass_context
def status(ctx: click.Context, issue_id: str) -> None:
    """Print pipeline status."""
    obj = ctx.obj
    workspace = Path(obj["workspace"])
    state = _load_state(workspace, issue_id)

    click.echo(f"Issue: {state.item_id} — {state.item_title}")
    click.echo(f"Phase: {state.current_phase.value}")
    click.echo(f"Iteration: {state.iteration}")

    score = state.latest_score
    if score is not None:
        click.echo(f"Last score: {score}/10")
        click.echo(f"Hallucinated: {state.latest_hallucinated}")

    checker = ConvergenceChecker()
    click.echo(f"\n{checker.explain(state)}")

    if state.spec_path:
        click.echo(f"\nSpec: {state.spec_path}")
    if state.test_paths:
        click.echo(f"Tests: {', '.join(state.test_paths)}")
    if state.impl_paths:
        click.echo(f"Impl: {', '.join(state.impl_paths)}")


if __name__ == "__main__":
    main()
