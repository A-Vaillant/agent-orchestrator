"""Convergence checker for the VSDD pipeline.

Determines when the adversarial refinement loop should terminate:
score >= threshold AND hallucinated is true (Zero-Slop status).
"""

from __future__ import annotations

from .models import PipelineState


class ConvergenceChecker:
    """Evaluates whether a pipeline has reached Zero-Slop status."""

    def __init__(self, score_threshold: int = 8):
        if not 1 <= score_threshold <= 10:
            raise ValueError(f"score_threshold must be 1-10, got {score_threshold}")
        self.score_threshold = score_threshold

    def check(self, state: PipelineState) -> bool:
        """Return True if the pipeline has converged."""
        score = state.latest_score
        hallucinated = state.latest_hallucinated
        if score is None or hallucinated is None:
            return False
        return score >= self.score_threshold and hallucinated

    def explain(self, state: PipelineState) -> str:
        """Human-readable convergence status."""
        score = state.latest_score
        hallucinated = state.latest_hallucinated

        if score is None:
            return "No critique results yet."

        lines = [
            f"Score: {score}/10 (threshold: {self.score_threshold})",
            f"Hallucinated: {hallucinated}",
        ]

        if self.check(state):
            lines.append("STATUS: CONVERGED — Zero-Slop achieved.")
        else:
            reasons = []
            if score < self.score_threshold:
                reasons.append(f"score below {self.score_threshold}")
            if not hallucinated:
                reasons.append("legitimate findings remain")
            lines.append(f"STATUS: NOT CONVERGED — {', '.join(reasons)}")

        return "\n".join(lines)
