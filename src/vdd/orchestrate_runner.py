"""CLI entry point for the VSDD pipeline orchestrator.

Usage:
    vdd-orchestrate new <title> [options]
    vdd-orchestrate next <issue-id>
    vdd-orchestrate submit <issue-id> [--spec <path>] [--tests <paths>] [--impl <paths>]
    vdd-orchestrate status <issue-id>
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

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
    args: argparse.Namespace, workspace: Path
) -> PipelineOrchestrator:
    """Create an orchestrator from CLI args."""
    tracker = _make_tracker(args.tracker, workspace)
    try:
        reviewer = ParanoiaAgent(model=args.reviewer_model)
    except ParanoiaAgentError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    return PipelineOrchestrator(
        tracker=tracker,
        reviewer=reviewer,
        workspace=workspace,
    )


def cmd_new(args: argparse.Namespace) -> int:
    """Create a new pipeline."""
    workspace = Path(args.workspace)
    orchestrator = _make_orchestrator(args, workspace)

    start_phase = Phase(args.start_phase) if args.start_phase else Phase.SPEC_CRYSTALLIZATION

    state = orchestrator.create_pipeline(
        args.title,
        description=args.description or "",
        priority=args.priority,
        start_phase=start_phase,
        spec_path=args.spec,
        test_paths=args.tests or [],
        impl_paths=args.impl or [],
    )

    print(f"Pipeline created: {state.item_id}", file=sys.stderr)
    print(f"Phase: {state.current_phase.value}", file=sys.stderr)
    print(state.item_id)
    return 0


def cmd_next(args: argparse.Namespace) -> int:
    """Show what the pipeline needs next."""
    workspace = Path(args.workspace)
    state = _load_state(workspace, args.issue_id)

    orchestrator = _make_orchestrator(args, workspace)
    instruction = orchestrator.what_next(state)

    print(f"Phase: {instruction.phase.value}")
    print(f"Action: {instruction.action}")

    if instruction.needs:
        print(f"Needs: {', '.join(instruction.needs)}")

    if instruction.context:
        print("\nContext:")
        for key, val in instruction.context.items():
            if val:
                print(f"  {key}: {val}")

    if instruction.findings:
        print(f"\nFindings to address ({len(instruction.findings)}):")
        for f in instruction.findings:
            print(f"  [{f.severity}] {f.raw_text[:120]}")

    return 0


def cmd_submit(args: argparse.Namespace) -> int:
    """Submit artifacts and advance the pipeline."""
    workspace = Path(args.workspace)
    state = _load_state(workspace, args.issue_id)
    orchestrator = _make_orchestrator(args, workspace)

    artifacts: dict[str, str | list[str]] = {}
    if args.spec:
        artifacts["spec"] = args.spec
    if args.tests:
        artifacts["tests"] = args.tests if len(args.tests) > 1 else args.tests[0]
    if args.impl:
        artifacts["impl"] = args.impl if len(args.impl) > 1 else args.impl[0]

    try:
        result = orchestrator.submit(state, artifacts)
    except (PipelineError, ParanoiaAgentError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    _print_phase_result(result)
    print(f"\nNext phase: {state.current_phase.value}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """Print pipeline status."""
    workspace = Path(args.workspace)
    state = _load_state(workspace, args.issue_id)

    print(f"Issue: {state.item_id} — {state.item_title}")
    print(f"Phase: {state.current_phase.value}")
    print(f"Iteration: {state.iteration}")

    score = state.latest_score
    if score is not None:
        print(f"Last score: {score}/10")
        print(f"Hallucinated: {state.latest_hallucinated}")

    checker = ConvergenceChecker()
    print(f"\n{checker.explain(state)}")

    if state.spec_path:
        print(f"\nSpec: {state.spec_path}")
    if state.test_paths:
        print(f"Tests: {', '.join(state.test_paths)}")
    if state.impl_paths:
        print(f"Impl: {', '.join(state.impl_paths)}")

    return 0


def _load_state(workspace: Path, issue_id: str) -> PipelineState:
    try:
        return PipelineState.load(workspace, issue_id)
    except FileNotFoundError:
        print(f"Error: no pipeline state for {issue_id}", file=sys.stderr)
        sys.exit(1)


def _print_phase_result(result) -> None:
    """Print a phase result summary."""
    print(f"\nPhase: {result.phase.value}", file=sys.stderr)

    if result.critique_score is not None:
        print(f"Score: {result.critique_score}/10", file=sys.stderr)
        print(f"Hallucinated: {result.critique_hallucinated}", file=sys.stderr)

    if result.findings:
        actionable = [
            f for f in result.findings if f.severity in ("critical", "real")
        ]
        if actionable:
            print(f"\nActionable findings ({len(actionable)}):", file=sys.stderr)
            for f in actionable:
                print(f"  [{f.severity}] {f.raw_text[:120]}", file=sys.stderr)

    if result.notes:
        print(f"\nNotes: {result.notes}", file=sys.stderr)


def main() -> int:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="VSDD Pipeline Orchestrator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Greenfield: start from spec
  %(prog)s new "Auth module" -d "Implement OAuth2 flow"
  %(prog)s next 1
  %(prog)s submit 1 --spec docs/auth_spec.md

  # Existing project: start from review
  %(prog)s new "Harden auth" --start-phase adversarial_refinement \\
      --impl src/auth.py --tests tests/test_auth.py
  %(prog)s submit 1

  # Check status
  %(prog)s status 1
        """,
    )

    # Global options
    parser.add_argument(
        "--workspace", default=".", help="Workspace directory (default: cwd)"
    )
    parser.add_argument(
        "--tracker", choices=["file", "chainlink"], default="file",
        help="Issue tracker backend (default: file)",
    )
    parser.add_argument(
        "--reviewer-model", help="Reviewer model (defaults to config default)",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # new
    new_parser = subparsers.add_parser("new", help="Create a new pipeline")
    new_parser.add_argument("title", help="Pipeline title")
    new_parser.add_argument("-d", "--description", help="Feature description")
    new_parser.add_argument(
        "-p", "--priority", choices=["low", "medium", "high"], default="medium",
    )
    new_parser.add_argument(
        "--start-phase",
        choices=[p.value for p in Phase if p != Phase.CONVERGED],
        help="Phase to start at (default: spec_crystallization)",
    )
    new_parser.add_argument("--spec", help="Existing spec file path")
    new_parser.add_argument("--tests", nargs="+", help="Existing test file path(s)")
    new_parser.add_argument("--impl", nargs="+", help="Existing implementation file path(s)")

    # next
    next_parser = subparsers.add_parser("next", help="Show what's needed next")
    next_parser.add_argument("issue_id", help="Issue ID")

    # submit
    submit_parser = subparsers.add_parser("submit", help="Submit artifacts")
    submit_parser.add_argument("issue_id", help="Issue ID")
    submit_parser.add_argument("--spec", help="Spec file path")
    submit_parser.add_argument("--tests", nargs="+", help="Test file path(s)")
    submit_parser.add_argument("--impl", nargs="+", help="Implementation file path(s)")

    # status
    status_parser = subparsers.add_parser("status", help="Show pipeline status")
    status_parser.add_argument("issue_id", help="Issue ID")

    args = parser.parse_args()

    try:
        if args.command == "new":
            return cmd_new(args)
        if args.command == "next":
            return cmd_next(args)
        if args.command == "submit":
            return cmd_submit(args)
        if args.command == "status":
            return cmd_status(args)
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130

    return 1


if __name__ == "__main__":
    sys.exit(main())
