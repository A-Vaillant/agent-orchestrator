"""VSDD Pipeline Orchestrator.

A state machine that tracks pipeline progress and runs adversarial reviews.
The orchestrator does NOT call the builder — the builder (or human) calls
the orchestrator. The flow is:

    1. what_next(state) → "here's what you need to produce"
    2. caller produces artifacts (spec, tests, code)
    3. submit(state, artifacts) → runs review, routes feedback, advances state
    4. repeat until converged

This inversion means any agent, IDE, or human can drive the pipeline.
The orchestrator owns: state management, adversarial review, feedback
routing, convergence detection, and tracker integration.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vdd.paranoia_agent import ParanoiaAgent
from vdd.referee import Referee
from vdd.tracker.protocol import TrackerProtocol

from .convergence import ConvergenceChecker
from .feedback import FeedbackRouter
from .models import Finding, Phase, PhaseResult, PipelineState


class PipelineError(Exception):
    """Error during pipeline execution."""


@dataclass(frozen=True)
class PhaseInstruction:
    """What the orchestrator needs from the caller.

    Returned by what_next(). The caller reads this, produces the
    requested artifacts, and calls submit().
    """

    phase: Phase
    action: str  # human-readable description of what to do
    needs: list[str]  # artifact keys expected by submit()
    context: dict[str, Any]  # relevant state for the caller
    findings: list[Finding]  # findings to address (if refinement phase)


class PipelineOrchestrator:
    """State machine for the VSDD pipeline.

    The orchestrator does not produce artifacts. It tells the caller
    what to produce (what_next), accepts artifacts (submit), runs
    adversarial review, routes feedback, and tracks convergence.
    """

    def __init__(
        self,
        tracker: TrackerProtocol,
        reviewer: ParanoiaAgent | None = None,
        *,
        referee: Referee | None = None,
        workspace: Path | str = ".",
        score_threshold: int = 8,
        spec_threshold: int = 7,
        max_iterations: int = 10,
    ):
        self.tracker = tracker
        self.reviewer = reviewer or ParanoiaAgent()
        self.referee = referee
        self.workspace = Path(workspace)
        self.router = FeedbackRouter()
        self.convergence = ConvergenceChecker(score_threshold=score_threshold)
        self.spec_threshold = spec_threshold
        self.max_iterations = max_iterations

    def create_pipeline(
        self,
        title: str,
        *,
        description: str = "",
        priority: str = "medium",
        start_phase: Phase = Phase.SPEC_CRYSTALLIZATION,
        spec_path: str | None = None,
        test_paths: list[str] | None = None,
        impl_paths: list[str] | None = None,
    ) -> PipelineState:
        """Initialize a new pipeline.

        For non-greenfield projects, provide existing artifact paths
        and set start_phase to skip earlier phases:

            # Review existing code (skip spec + TDD):
            create_pipeline("Harden auth", start_phase=Phase.ADVERSARIAL_REFINEMENT,
                            impl_paths=["src/auth.py"], test_paths=["tests/test_auth.py"])

            # Add feature to existing project (start from spec):
            create_pipeline("Add OAuth", description="...",
                            impl_paths=["src/auth.py"])  # existing code as context
        """
        issue_id = self.tracker.create_issue(title, priority=priority)
        state = PipelineState(
            item_id=issue_id,
            item_title=title,
            workspace=str(self.workspace),
            description=description,
            current_phase=start_phase,
            spec_path=spec_path,
            test_paths=test_paths or [],
            impl_paths=impl_paths or [],
        )
        state.save(self.workspace)
        return state

    def what_next(self, state: PipelineState) -> PhaseInstruction:
        """Query what the current phase needs from the caller.

        Returns a PhaseInstruction describing what artifacts to produce
        and submit. The caller does the work, then calls submit().
        """
        if state.is_converged:
            return PhaseInstruction(
                phase=Phase.CONVERGED,
                action="Pipeline converged. Nothing to do.",
                needs=[],
                context={"score": state.latest_score},
                findings=[],
            )

        phase = state.current_phase
        latest_findings = self._latest_actionable_findings(state)

        if phase == Phase.SPEC_CRYSTALLIZATION:
            if state.spec_path and latest_findings:
                return PhaseInstruction(
                    phase=phase,
                    action="Refine the spec to address findings.",
                    needs=["spec"],
                    context={
                        "current_spec": state.spec_path,
                        "description": state.description,
                    },
                    findings=latest_findings,
                )
            return PhaseInstruction(
                phase=phase,
                action="Draft a behavioral specification.",
                needs=["spec"],
                context={"description": state.description},
                findings=[],
            )

        if phase == Phase.TEST_FIRST:
            return PhaseInstruction(
                phase=phase,
                action="Write failing tests, then minimal implementation.",
                needs=["tests", "impl"],
                context={
                    "spec": state.spec_path,
                    "description": state.description,
                },
                findings=latest_findings,
            )

        if phase == Phase.ADVERSARIAL_REFINEMENT:
            return PhaseInstruction(
                phase=phase,
                action="Submit current artifacts for adversarial review. "
                "No new artifacts needed — call submit() with empty dict "
                "or updated artifacts if you've made changes.",
                needs=[],
                context={
                    "spec": state.spec_path,
                    "tests": state.test_paths,
                    "impl": state.impl_paths,
                },
                findings=[],
            )

        if phase == Phase.FEEDBACK_INTEGRATION:
            return PhaseInstruction(
                phase=phase,
                action="Address the findings below, then resubmit artifacts.",
                needs=self._needs_for_feedback(latest_findings),
                context={
                    "spec": state.spec_path,
                    "tests": state.test_paths,
                    "impl": state.impl_paths,
                },
                findings=latest_findings,
            )

        if phase == Phase.FORMAL_HARDENING:
            return PhaseInstruction(
                phase=phase,
                action="Run formal verification / fuzz testing / mutation testing. "
                "(Stub: submit empty to pass through.)",
                needs=[],
                context={},
                findings=[],
            )

        return PhaseInstruction(
            phase=phase,
            action=f"Unknown phase: {phase.value}",
            needs=[],
            context={},
            findings=[],
        )

    def submit(
        self,
        state: PipelineState,
        artifacts: dict[str, str | list[str]] | None = None,
    ) -> PhaseResult:
        """Submit artifacts for the current phase.

        Accepts a dict of artifact paths/content. The orchestrator:
        1. Updates state with new artifact paths
        2. Runs adversarial review (for phases that need it)
        3. Routes feedback
        4. Advances to the next phase
        5. Persists state

        Args:
            state: Current pipeline state.
            artifacts: Mapping of artifact type to path(s):
                - "spec": str (path to spec file)
                - "tests": str | list[str] (test file path(s))
                - "impl": str | list[str] (implementation file path(s))

        Returns:
            PhaseResult with review results and the new phase.
        """
        if state.is_converged:
            raise PipelineError("Pipeline already converged")

        artifacts = artifacts or {}
        self._apply_artifacts(state, artifacts)

        phase = state.current_phase
        result: PhaseResult

        if phase in (Phase.SPEC_CRYSTALLIZATION, Phase.ADVERSARIAL_REFINEMENT):
            result = self._review(state)
        elif phase == Phase.FEEDBACK_INTEGRATION:
            # Feedback phase: just record updated artifacts and advance.
            # The next phase (ADVERSARIAL_REFINEMENT) will run the review.
            result = PhaseResult(
                phase=phase,
                artifacts={k: str(v) for k, v in artifacts.items()},
                notes="Artifacts updated after feedback. Advancing to re-review.",
            )
        elif phase == Phase.TEST_FIRST:
            # TDD phase: no review, just record and advance
            result = PhaseResult(
                phase=phase,
                artifacts={k: str(v) for k, v in artifacts.items()},
                notes="Tests and implementation submitted.",
            )
        elif phase == Phase.FORMAL_HARDENING:
            result = PhaseResult(
                phase=phase,
                notes="Formal hardening: passed through (not yet implemented).",
            )
        else:
            raise PipelineError(f"Cannot submit for phase: {phase.value}")

        return self._advance(state, result)

    def _review(self, state: PipelineState) -> PhaseResult:
        """Run adversarial review on current artifacts."""
        combined = self._build_review_content(state)
        prior_ctx = self._prior_findings_context(state)

        # Use design review for spec-only, full review otherwise
        if state.current_phase == Phase.SPEC_CRYSTALLIZATION and not state.impl_paths:
            content = combined
            if prior_ctx:
                content = f"{prior_ctx}\n\n{combined}"
            critique = self.reviewer.critique_design(content)
        else:
            context = (
                f"VSDD review (phase: {state.current_phase.value}): "
                "spec fidelity, test quality, code quality, security"
            )
            if prior_ctx:
                context = f"{context}\n\n{prior_ctx}"
            critique = self.reviewer.critique(combined, context=context)

        # Optional referee verification
        if self.referee and critique.the_bad:
            all_paths = (state.impl_paths or []) + (state.test_paths or [])
            if state.spec_path:
                all_paths = [state.spec_path] + all_paths
            manifest: dict[str, int] = {}
            for p in all_paths:
                path = self.workspace / p
                try:
                    manifest[p] = len(path.read_text(encoding="utf-8").splitlines())
                except OSError:
                    manifest[p] = 0

            def read_fn(fpath: str, start: int, end: int) -> str:
                lines = (self.workspace / fpath).read_text(encoding="utf-8").splitlines()
                return "\n".join(lines[max(0, start - 1):end])

            verdict = self.referee.verify(critique, manifest, read_fn)
            critique = self.referee.apply_to_critique(critique, verdict)

        findings = self.router.classify_findings(critique)

        return PhaseResult(
            phase=state.current_phase,
            critique_score=critique.score,
            critique_hallucinated=critique.hallucinated,
            critique_raw=critique.raw_response,
            findings=findings,
        )

    def _prior_findings_context(self, state: PipelineState) -> str | None:
        """Build context block of previously addressed findings.

        Walks phase_history for results that had findings and were followed
        by a phase advancement (meaning they were addressed). Deduplicates
        and returns a prompt fragment telling the reviewer not to re-raise them.
        """
        addressed: list[str] = []
        history = state.phase_history
        for i, result in enumerate(history):
            if not result.findings:
                continue
            # A result's findings are "addressed" if a later phase result exists
            # (i.e., the pipeline advanced past this review)
            if i < len(history) - 1:
                for f in result.findings:
                    if f.severity in ("critical", "real"):
                        # Strip severity tag for cleaner context
                        text = f.raw_text
                        for tag in ("[critical]", "[real]"):
                            text = text.replace(tag, "").strip()
                        if text and text not in addressed:
                            addressed.append(text)

        if not addressed:
            return None

        items = "\n".join(f"- {item}" for item in addressed)
        return (
            "Previously raised findings (already addressed — do NOT re-raise these):\n"
            f"{items}\n"
            "Find NEW issues only, or confirm the code is clean."
        )

    def _advance(self, state: PipelineState, result: PhaseResult) -> PhaseResult:
        """Apply phase transition, update tracker, persist state."""
        state.phase_history.append(result)
        state.iteration += 1
        self.tracker.update_status(
            state.item_id, f"phase:{state.current_phase.value}"
        )

        next_phase = self._determine_next_phase(state, result)
        state.current_phase = next_phase

        if next_phase == Phase.CONVERGED:
            self.tracker.close_issue(
                state.item_id, resolution="Zero-Slop achieved"
            )
            self.tracker.add_note(
                state.item_id,
                self.convergence.explain(state),
            )

        state.save(self.workspace)
        return result

    def _determine_next_phase(
        self, state: PipelineState, result: PhaseResult
    ) -> Phase:
        """Phase transition logic."""
        if state.iteration >= self.max_iterations:
            return Phase.CONVERGED

        current = result.phase

        if current == Phase.SPEC_CRYSTALLIZATION:
            # Spec gate uses spec_threshold (default 7, lower than convergence)
            if result.critique_score is not None and result.critique_score >= self.spec_threshold:
                return Phase.TEST_FIRST
            return Phase.SPEC_CRYSTALLIZATION

        if current == Phase.TEST_FIRST:
            return Phase.ADVERSARIAL_REFINEMENT

        if current == Phase.ADVERSARIAL_REFINEMENT:
            if self.convergence.check(state):
                return Phase.CONVERGED
            return Phase.FEEDBACK_INTEGRATION

        if current == Phase.FEEDBACK_INTEGRATION:
            # After caller addresses feedback, re-review
            return Phase.ADVERSARIAL_REFINEMENT

        if current == Phase.FORMAL_HARDENING:
            return Phase.ADVERSARIAL_REFINEMENT

        return Phase.CONVERGED

    def _apply_artifacts(
        self, state: PipelineState, artifacts: dict[str, str | list[str]]
    ) -> None:
        """Update state with submitted artifact paths."""
        if "spec" in artifacts:
            state.spec_path = str(artifacts["spec"])
        if "tests" in artifacts:
            val = artifacts["tests"]
            state.test_paths = [str(val)] if isinstance(val, str) else [str(v) for v in val]
        if "impl" in artifacts:
            val = artifacts["impl"]
            state.impl_paths = [str(val)] if isinstance(val, str) else [str(v) for v in val]

    def _build_review_content(self, state: PipelineState) -> str:
        """Build review content, sending only changed files in full.

        On first review (no hashes), all files are sent in full.
        On subsequent reviews, unchanged files get a one-liner summary.
        Updates state.artifact_hashes after building content.
        """
        parts: list[str] = []
        new_hashes: dict[str, str] = {}

        for label, paths in [
            ("Specification", [state.spec_path] if state.spec_path else []),
            ("Tests", state.test_paths),
            ("Implementation", state.impl_paths),
        ]:
            for p in paths:
                try:
                    content = Path(p).read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as e:
                    raise PipelineError(f"Cannot read artifact {p}: {e}") from e

                file_hash = hashlib.sha256(content.encode()).hexdigest()[:16]
                new_hashes[p] = file_hash
                old_hash = state.artifact_hashes.get(p)

                if old_hash and old_hash == file_hash:
                    line_count = content.count("\n") + 1
                    parts.append(
                        f"# {label} ({p}) — unchanged since last review, "
                        f"{line_count} lines"
                    )
                else:
                    parts.append(f"# {label} ({p})\n{content}")

        if not parts:
            raise PipelineError("No artifacts available for review")

        state.artifact_hashes = new_hashes
        return "\n\n".join(parts)

    def _latest_actionable_findings(self, state: PipelineState) -> list[Finding]:
        """Get actionable findings from the most recent critique."""
        for result in reversed(state.phase_history):
            if result.findings:
                return [
                    f for f in result.findings
                    if f.severity in ("critical", "real")
                ]
        return []

    def _needs_for_feedback(self, findings: list[Finding]) -> list[str]:
        """Determine which artifact types need updating based on findings."""
        routed = self.router.route_to_phases(findings)
        needs = []
        if Phase.SPEC_CRYSTALLIZATION in routed:
            needs.append("spec")
        if Phase.TEST_FIRST in routed:
            needs.append("tests")
        if Phase.ADVERSARIAL_REFINEMENT in routed:
            needs.append("impl")
        return needs or ["impl"]  # default to impl if unclear
