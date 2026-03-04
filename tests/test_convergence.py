"""Tests for the ConvergenceChecker."""

from __future__ import annotations

import pytest

from vdd.pipeline.convergence import ConvergenceChecker
from vdd.pipeline.models import Phase, PhaseResult, PipelineState


def _state_with_critique(score: int, hallucinated: bool) -> PipelineState:
    s = PipelineState(item_id="1", item_title="test")
    s.phase_history.append(PhaseResult(
        phase=Phase.ADVERSARIAL_REFINEMENT,
        critique_score=score,
        critique_hallucinated=hallucinated,
    ))
    return s


class TestConvergenceChecker:
    def test_converged_high_score_hallucinated(self):
        checker = ConvergenceChecker(score_threshold=8)
        state = _state_with_critique(9, True)
        assert checker.check(state) is True

    def test_not_converged_low_score(self):
        checker = ConvergenceChecker(score_threshold=8)
        state = _state_with_critique(6, True)
        assert checker.check(state) is False

    def test_not_converged_not_hallucinated(self):
        checker = ConvergenceChecker(score_threshold=8)
        state = _state_with_critique(9, False)
        assert checker.check(state) is False

    def test_not_converged_no_critique(self):
        checker = ConvergenceChecker()
        state = PipelineState(item_id="1", item_title="test")
        assert checker.check(state) is False

    def test_threshold_exact(self):
        checker = ConvergenceChecker(score_threshold=8)
        state = _state_with_critique(8, True)
        assert checker.check(state) is True

    def test_invalid_threshold(self):
        with pytest.raises(ValueError):
            ConvergenceChecker(score_threshold=0)
        with pytest.raises(ValueError):
            ConvergenceChecker(score_threshold=11)

    def test_custom_threshold(self):
        checker = ConvergenceChecker(score_threshold=9)
        state = _state_with_critique(8, True)
        assert checker.check(state) is False


class TestConvergenceExplain:
    def test_no_critique(self):
        checker = ConvergenceChecker()
        state = PipelineState(item_id="1", item_title="test")
        assert "No critique results yet" in checker.explain(state)

    def test_converged_message(self):
        checker = ConvergenceChecker()
        state = _state_with_critique(9, True)
        explanation = checker.explain(state)
        assert "CONVERGED" in explanation
        assert "Zero-Slop" in explanation

    def test_not_converged_reasons(self):
        checker = ConvergenceChecker()
        state = _state_with_critique(5, False)
        explanation = checker.explain(state)
        assert "NOT CONVERGED" in explanation
        assert "score below" in explanation
        assert "legitimate findings" in explanation
