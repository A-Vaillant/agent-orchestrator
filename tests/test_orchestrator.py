"""Tests for the PipelineOrchestrator (state machine model)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from vdd.paranoia_agent import CritiqueResult
from vdd.pipeline.models import Phase, PipelineState
from vdd.pipeline.orchestrator import PipelineError, PipelineOrchestrator
from vdd.tracker.file_tracker import FileTracker


def _mock_critique(
    score: int = 9, hallucinated: bool = True, the_bad: list[str] | None = None
) -> CritiqueResult:
    return CritiqueResult(
        the_good=["solid"],
        the_questionable=[],
        the_bad=the_bad or [],
        verdict="Ship it" if score >= 8 else "Fix it",
        score=score,
        hallucinated=hallucinated,
        raw_response="mock response",
    )


@pytest.fixture
def workspace(tmp_path):
    return tmp_path


@pytest.fixture
def tracker(workspace):
    return FileTracker(path=workspace / ".vdd" / "tracker.json")


@pytest.fixture
def reviewer():
    r = MagicMock()
    r.critique.return_value = _mock_critique()
    r.critique_design.return_value = _mock_critique()
    return r


@pytest.fixture
def orchestrator(tracker, reviewer, workspace):
    return PipelineOrchestrator(
        tracker=tracker, reviewer=reviewer, workspace=workspace
    )


class TestCreatePipeline:
    def test_creates_issue_and_state(self, orchestrator, tracker, workspace):
        state = orchestrator.create_pipeline("Auth module", description="OAuth2")
        assert state.item_id == "1"
        assert state.item_title == "Auth module"
        assert state.current_phase == Phase.SPEC_CRYSTALLIZATION
        assert state.description == "OAuth2"

        issue = tracker.get_issue("1")
        assert issue["title"] == "Auth module"

        state_file = workspace / ".vdd" / "pipelines" / "1.json"
        assert state_file.exists()

    def test_custom_start_phase(self, orchestrator):
        state = orchestrator.create_pipeline(
            "Harden auth",
            start_phase=Phase.ADVERSARIAL_REFINEMENT,
            impl_paths=["src/auth.py"],
        )
        assert state.current_phase == Phase.ADVERSARIAL_REFINEMENT
        assert state.impl_paths == ["src/auth.py"]

    def test_with_existing_artifacts(self, orchestrator):
        state = orchestrator.create_pipeline(
            "Feature X",
            spec_path="docs/spec.md",
            test_paths=["tests/test_x.py"],
            impl_paths=["src/x.py", "src/x_util.py"],
        )
        assert state.spec_path == "docs/spec.md"
        assert len(state.test_paths) == 1
        assert len(state.impl_paths) == 2


class TestWhatNext:
    def test_spec_phase_new(self, orchestrator):
        state = orchestrator.create_pipeline("Test", description="Build X")
        instruction = orchestrator.what_next(state)
        assert instruction.phase == Phase.SPEC_CRYSTALLIZATION
        assert "spec" in instruction.needs
        assert instruction.context["description"] == "Build X"

    def test_spec_phase_refinement(self, orchestrator, workspace):
        # Create a spec file so the orchestrator knows one exists
        spec_file = workspace / "spec.md"
        spec_file.write_text("# Spec v1")

        state = orchestrator.create_pipeline("Test", description="Build X", spec_path=str(spec_file))
        # Fake a prior critique with findings
        from vdd.pipeline.models import Finding, FindingCategory, PhaseResult
        state.phase_history.append(PhaseResult(
            phase=Phase.SPEC_CRYSTALLIZATION,
            critique_score=5,
            findings=[Finding(
                raw_text="[real] spec is ambiguous",
                severity="real",
                category=FindingCategory.SPEC,
                phase_target=Phase.SPEC_CRYSTALLIZATION,
            )],
        ))

        instruction = orchestrator.what_next(state)
        assert "Refine" in instruction.action
        assert len(instruction.findings) == 1

    def test_tdd_phase(self, orchestrator, workspace):
        spec_file = workspace / "spec.md"
        spec_file.write_text("# Spec")
        state = orchestrator.create_pipeline(
            "Test", start_phase=Phase.TEST_FIRST, spec_path=str(spec_file)
        )
        instruction = orchestrator.what_next(state)
        assert instruction.phase == Phase.TEST_FIRST
        assert "tests" in instruction.needs
        assert "impl" in instruction.needs

    def test_review_phase(self, orchestrator, workspace):
        impl_file = workspace / "code.py"
        impl_file.write_text("def f(): pass")
        state = orchestrator.create_pipeline(
            "Test", start_phase=Phase.ADVERSARIAL_REFINEMENT, impl_paths=[str(impl_file)]
        )
        instruction = orchestrator.what_next(state)
        assert instruction.phase == Phase.ADVERSARIAL_REFINEMENT
        assert instruction.needs == []  # no new artifacts needed

    def test_converged(self, orchestrator):
        state = orchestrator.create_pipeline("Test")
        state.current_phase = Phase.CONVERGED
        instruction = orchestrator.what_next(state)
        assert instruction.phase == Phase.CONVERGED
        assert instruction.needs == []


class TestSubmit:
    def test_spec_submission_triggers_review(self, orchestrator, reviewer, workspace):
        state = orchestrator.create_pipeline("Test", description="X")

        spec_file = workspace / "spec.md"
        spec_file.write_text("# Behavioral Spec\n...")

        result = orchestrator.submit(state, {"spec": str(spec_file)})
        assert result.phase == Phase.SPEC_CRYSTALLIZATION
        reviewer.critique_design.assert_called_once()
        assert result.critique_score is not None

    def test_spec_advances_to_tdd_on_good_score(self, orchestrator, reviewer, workspace):
        reviewer.critique_design.return_value = _mock_critique(score=8)
        state = orchestrator.create_pipeline("Test", description="X")

        spec_file = workspace / "spec.md"
        spec_file.write_text("# Spec")
        orchestrator.submit(state, {"spec": str(spec_file)})

        assert state.current_phase == Phase.TEST_FIRST

    def test_spec_loops_on_low_score(self, orchestrator, reviewer, workspace):
        reviewer.critique_design.return_value = _mock_critique(
            score=4, hallucinated=False, the_bad=["[real] missing edge cases"]
        )
        state = orchestrator.create_pipeline("Test", description="X")

        spec_file = workspace / "spec.md"
        spec_file.write_text("# Spec")
        orchestrator.submit(state, {"spec": str(spec_file)})

        assert state.current_phase == Phase.SPEC_CRYSTALLIZATION

    def test_tdd_advances_to_review(self, orchestrator, workspace):
        test_file = workspace / "test_x.py"
        test_file.write_text("def test_x(): assert True")
        impl_file = workspace / "x.py"
        impl_file.write_text("def x(): return 1")

        state = orchestrator.create_pipeline(
            "Test", start_phase=Phase.TEST_FIRST,
            spec_path="spec.md",
        )
        orchestrator.submit(state, {"tests": str(test_file), "impl": str(impl_file)})
        assert state.current_phase == Phase.ADVERSARIAL_REFINEMENT

    def test_review_converges(self, orchestrator, reviewer, workspace):
        reviewer.critique.return_value = _mock_critique(score=9, hallucinated=True)

        impl_file = workspace / "x.py"
        impl_file.write_text("def x(): return 1")

        state = orchestrator.create_pipeline(
            "Test",
            start_phase=Phase.ADVERSARIAL_REFINEMENT,
            impl_paths=[str(impl_file)],
        )
        orchestrator.submit(state)
        assert state.current_phase == Phase.CONVERGED

    def test_review_routes_to_feedback(self, orchestrator, reviewer, workspace):
        """When review finds issues, routes to FEEDBACK_INTEGRATION
        so the caller knows what to fix."""
        reviewer.critique.return_value = _mock_critique(
            score=5, hallucinated=False,
            the_bad=["[real] function returns wrong value"],
        )

        impl_file = workspace / "x.py"
        impl_file.write_text("def x(): return 1")

        state = orchestrator.create_pipeline(
            "Test",
            start_phase=Phase.ADVERSARIAL_REFINEMENT,
            impl_paths=[str(impl_file)],
        )
        orchestrator.submit(state)
        assert state.current_phase == Phase.FEEDBACK_INTEGRATION

    def test_submit_when_converged_raises(self, orchestrator):
        state = orchestrator.create_pipeline("Test")
        state.current_phase = Phase.CONVERGED
        with pytest.raises(PipelineError, match="already converged"):
            orchestrator.submit(state)


class TestExistingProjectFlow:
    """Test non-greenfield usage: start at review with existing files."""

    def test_review_only_flow(self, orchestrator, reviewer, workspace):
        """Simulate: existing code → review → converge."""
        reviewer.critique.return_value = _mock_critique(score=9, hallucinated=True)

        impl_file = workspace / "auth.py"
        impl_file.write_text("class Auth: ...")
        test_file = workspace / "test_auth.py"
        test_file.write_text("def test_auth(): ...")

        state = orchestrator.create_pipeline(
            "Harden auth",
            start_phase=Phase.ADVERSARIAL_REFINEMENT,
            impl_paths=[str(impl_file)],
            test_paths=[str(test_file)],
        )

        # Submit for review (no new artifacts)
        orchestrator.submit(state)
        assert state.is_converged

    def test_review_feedback_loop(self, orchestrator, reviewer, workspace):
        """Simulate: review → feedback → fix → re-review → converge."""
        impl_file = workspace / "auth.py"
        impl_file.write_text("class Auth: ...")

        state = orchestrator.create_pipeline(
            "Harden auth",
            start_phase=Phase.ADVERSARIAL_REFINEMENT,
            impl_paths=[str(impl_file)],
        )

        # First review: finds issues → FEEDBACK_INTEGRATION
        reviewer.critique.return_value = _mock_critique(
            score=5, hallucinated=False,
            the_bad=["[real] missing input validation"],
        )
        orchestrator.submit(state)
        assert state.current_phase == Phase.FEEDBACK_INTEGRATION

        # what_next() tells caller what to fix
        instruction = orchestrator.what_next(state)
        assert len(instruction.findings) == 1

        # Caller fixes code, submits during feedback phase → back to review
        impl_file.write_text("class Auth:\n    def validate(self): ...")
        orchestrator.submit(state, {"impl": str(impl_file)})
        assert state.current_phase == Phase.ADVERSARIAL_REFINEMENT

        # Re-review: clean → converge
        reviewer.critique.return_value = _mock_critique(score=9, hallucinated=True)
        orchestrator.submit(state)
        assert state.is_converged


class TestMaxIterations:
    def test_forces_convergence(self, orchestrator, reviewer, workspace):
        reviewer.critique_design.return_value = _mock_critique(
            score=3, hallucinated=False, the_bad=["[real] bad"]
        )

        spec_file = workspace / "spec.md"
        spec_file.write_text("# Spec")

        orchestrator.max_iterations = 3
        state = orchestrator.create_pipeline("Test", description="X")

        for _ in range(3):
            orchestrator.submit(state, {"spec": str(spec_file)})

        assert state.iteration >= 3
        # Max iterations reached — pipeline should be forced to CONVERGED
        assert state.current_phase == Phase.CONVERGED


class TestPriorFindingsContext:
    """Tests for _prior_findings_context injection."""

    def test_no_history_returns_none(self, orchestrator, workspace):
        state = orchestrator.create_pipeline("Test")
        assert orchestrator._prior_findings_context(state) is None

    def test_addressed_findings_included(self, orchestrator, workspace, reviewer):
        from vdd.pipeline.models import Finding, FindingCategory, PhaseResult

        impl_file = workspace / "x.py"
        impl_file.write_text("def x(): pass")
        state = orchestrator.create_pipeline(
            "Test", start_phase=Phase.ADVERSARIAL_REFINEMENT,
            impl_paths=[str(impl_file)],
        )

        # Simulate: review found issue → feedback → fix → re-review
        state.phase_history.append(PhaseResult(
            phase=Phase.ADVERSARIAL_REFINEMENT,
            critique_score=5,
            findings=[Finding(
                raw_text="[real] missing input validation",
                severity="real",
                category=FindingCategory.IMPL,
                phase_target=Phase.ADVERSARIAL_REFINEMENT,
            )],
        ))
        # A subsequent result means the finding was addressed
        state.phase_history.append(PhaseResult(
            phase=Phase.FEEDBACK_INTEGRATION,
            notes="Fixed",
        ))

        ctx = orchestrator._prior_findings_context(state)
        assert ctx is not None
        assert "missing input validation" in ctx
        assert "do NOT re-raise" in ctx

    def test_unaddressed_findings_excluded(self, orchestrator, workspace):
        from vdd.pipeline.models import Finding, FindingCategory, PhaseResult

        state = orchestrator.create_pipeline("Test")
        # Only one result (the latest) — not yet addressed
        state.phase_history.append(PhaseResult(
            phase=Phase.ADVERSARIAL_REFINEMENT,
            critique_score=5,
            findings=[Finding(
                raw_text="[real] bug here",
                severity="real",
                category=FindingCategory.IMPL,
                phase_target=Phase.ADVERSARIAL_REFINEMENT,
            )],
        ))

        assert orchestrator._prior_findings_context(state) is None

    def test_prior_context_passed_to_critique(self, orchestrator, reviewer, workspace):
        from vdd.pipeline.models import Finding, FindingCategory, PhaseResult

        impl_file = workspace / "x.py"
        impl_file.write_text("def x(): return 1")
        state = orchestrator.create_pipeline(
            "Test", start_phase=Phase.ADVERSARIAL_REFINEMENT,
            impl_paths=[str(impl_file)],
        )

        # Seed history with an addressed finding
        state.phase_history.append(PhaseResult(
            phase=Phase.ADVERSARIAL_REFINEMENT,
            critique_score=5,
            findings=[Finding(
                raw_text="[real] old bug",
                severity="real",
                category=FindingCategory.IMPL,
                phase_target=Phase.ADVERSARIAL_REFINEMENT,
            )],
        ))
        state.phase_history.append(PhaseResult(
            phase=Phase.FEEDBACK_INTEGRATION, notes="Fixed",
        ))

        reviewer.critique.return_value = _mock_critique(score=9, hallucinated=True)
        orchestrator.submit(state)

        # Verify context kwarg includes prior findings
        call_kwargs = reviewer.critique.call_args
        context_arg = call_kwargs.kwargs.get("context") or call_kwargs[1].get("context", "")
        assert "old bug" in context_arg


class TestDiffAwareReview:
    """Tests for _build_review_content hash-based diffing."""

    def test_first_review_sends_full_content(self, orchestrator, workspace):
        impl_file = workspace / "x.py"
        impl_file.write_text("def x(): return 1")
        state = orchestrator.create_pipeline(
            "Test", start_phase=Phase.ADVERSARIAL_REFINEMENT,
            impl_paths=[str(impl_file)],
        )

        content = orchestrator._build_review_content(state)
        assert "def x(): return 1" in content
        assert str(impl_file) in state.artifact_hashes

    def test_unchanged_file_gets_summary(self, orchestrator, workspace):
        impl_file = workspace / "x.py"
        impl_file.write_text("def x(): return 1")
        state = orchestrator.create_pipeline(
            "Test", start_phase=Phase.ADVERSARIAL_REFINEMENT,
            impl_paths=[str(impl_file)],
        )

        # First call populates hashes
        orchestrator._build_review_content(state)

        # Second call — file unchanged
        content = orchestrator._build_review_content(state)
        assert "unchanged since last review" in content
        assert "def x(): return 1" not in content

    def test_changed_file_sends_full_content(self, orchestrator, workspace):
        impl_file = workspace / "x.py"
        impl_file.write_text("def x(): return 1")
        state = orchestrator.create_pipeline(
            "Test", start_phase=Phase.ADVERSARIAL_REFINEMENT,
            impl_paths=[str(impl_file)],
        )

        orchestrator._build_review_content(state)

        # Modify file
        impl_file.write_text("def x(): return 2  # fixed")
        content = orchestrator._build_review_content(state)
        assert "def x(): return 2" in content
        assert "unchanged" not in content

    def test_hashes_updated_after_build(self, orchestrator, workspace):
        import hashlib
        impl_file = workspace / "x.py"
        impl_file.write_text("content_v1")
        state = orchestrator.create_pipeline(
            "Test", start_phase=Phase.ADVERSARIAL_REFINEMENT,
            impl_paths=[str(impl_file)],
        )

        orchestrator._build_review_content(state)
        expected = hashlib.sha256(b"content_v1").hexdigest()[:16]
        assert state.artifact_hashes[str(impl_file)] == expected


class TestStatePersistence:
    def test_state_survives_across_submissions(self, orchestrator, workspace, reviewer):
        reviewer.critique_design.return_value = _mock_critique(score=8)
        state = orchestrator.create_pipeline("Test", description="X")

        spec_file = workspace / "spec.md"
        spec_file.write_text("# Spec")
        orchestrator.submit(state, {"spec": str(spec_file)})

        # Reload state from disk
        loaded = PipelineState.load(workspace, state.item_id)
        assert loaded.current_phase == Phase.TEST_FIRST
        assert loaded.iteration == 1
        assert loaded.spec_path == str(spec_file)
