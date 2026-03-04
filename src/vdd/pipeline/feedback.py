"""Feedback router for classifying critique findings and routing to phases.

Uses keyword-based heuristics to classify findings from the Paranoia Agent
into categories (spec, test, impl, security) and maps them to the pipeline
phase that should address them.
"""

from __future__ import annotations

import re

from vdd.paranoia_agent import CritiqueResult

from .models import (
    CATEGORY_PHASE_MAP,
    Finding,
    FindingCategory,
    Phase,
)

# Keyword patterns for classification. Order matters: first match wins.
_CATEGORY_PATTERNS: list[tuple[FindingCategory, list[str]]] = [
    (FindingCategory.SPEC, [
        r"\bspec\b",
        r"\brequirement",
        r"\bbehavioral\b",
        r"\bcontract\b",
        r"\binterface.*design",
        r"missing.*specification",
        r"\bambigu",
    ]),
    (FindingCategory.TEST, [
        r"\btest\b",
        r"\bcoverage\b",
        r"\bassertion\b",
        r"\bfixture\b",
        r"\bmock\b",
        r"edge.?case.*not.*tested",
        r"\buntested\b",
    ]),
    (FindingCategory.SECURITY, [
        r"\bsecurity\b",
        r"\binjection\b",
        r"\btraversal\b",
        r"\bauth\b",
        r"\bcredential\b",
        r"\bsecret\b",
        r"\bxss\b",
        r"\bcsrf\b",
        r"\bvulnerab",
    ]),
]


class FeedbackRouter:
    """Classifies critique findings and routes them to pipeline phases."""

    def classify_findings(self, result: CritiqueResult) -> list[Finding]:
        """Parse CritiqueResult.the_bad into classified Findings."""
        return [self._classify_one(item) for item in result.the_bad]

    def route_to_phases(
        self, findings: list[Finding]
    ) -> dict[Phase, list[Finding]]:
        """Group actionable findings by target phase.

        Skips nitpick and hypothetical findings — they're informational.
        """
        routed: dict[Phase, list[Finding]] = {}
        for f in findings:
            if f.category in (FindingCategory.NITPICK, FindingCategory.HYPOTHETICAL):
                continue
            routed.setdefault(f.phase_target, []).append(f)
        return routed

    def earliest_target_phase(self, findings: list[Finding]) -> Phase | None:
        """Return the earliest pipeline phase that has actionable findings.

        Phase order: SPEC < TEST < ADVERSARIAL_REFINEMENT.
        Returns None if no actionable findings exist.
        """
        routed = self.route_to_phases(findings)
        if not routed:
            return None
        # Phase enum ordering matches pipeline order
        phase_order = [
            Phase.SPEC_CRYSTALLIZATION,
            Phase.TEST_FIRST,
            Phase.ADVERSARIAL_REFINEMENT,
        ]
        for phase in phase_order:
            if phase in routed:
                return phase
        return None

    def _classify_one(self, item: str) -> Finding:
        severity = self._extract_severity(item)
        category = self._classify_category(item, severity)
        return Finding(
            raw_text=item,
            severity=severity,
            category=category,
            phase_target=CATEGORY_PHASE_MAP[category],
        )

    @staticmethod
    def _extract_severity(item: str) -> str:
        """Extract [severity] tag from finding text."""
        match = re.match(
            r"\[(critical|real|nitpick|hypothetical)\]", item, re.IGNORECASE
        )
        return match.group(1).lower() if match else "real"

    @staticmethod
    def _classify_category(item: str, severity: str) -> FindingCategory:
        """Classify finding into a category based on severity and keywords."""
        if severity == "nitpick":
            return FindingCategory.NITPICK
        if severity == "hypothetical":
            return FindingCategory.HYPOTHETICAL

        text_lower = item.lower()
        for category, patterns in _CATEGORY_PATTERNS:
            for pattern in patterns:
                if re.search(pattern, text_lower):
                    return category
        return FindingCategory.IMPL
