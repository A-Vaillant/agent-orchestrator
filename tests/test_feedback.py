"""Tests for the FeedbackRouter."""

from __future__ import annotations

import pytest

from vdd.paranoia_agent import CritiqueResult
from vdd.pipeline.feedback import FeedbackRouter
from vdd.pipeline.models import FindingCategory, Phase


@pytest.fixture
def router():
    return FeedbackRouter()


def _make_critique(the_bad: list[str]) -> CritiqueResult:
    return CritiqueResult(
        the_good=["decent"],
        the_questionable=[],
        the_bad=the_bad,
        verdict="Fix it",
        score=5,
        hallucinated=False,
        raw_response="test",
    )


class TestSeverityExtraction:
    def test_critical(self, router):
        findings = router.classify_findings(_make_critique(["[critical] crash on null"]))
        assert findings[0].severity == "critical"

    def test_real(self, router):
        findings = router.classify_findings(_make_critique(["[real] missing validation"]))
        assert findings[0].severity == "real"

    def test_nitpick(self, router):
        findings = router.classify_findings(_make_critique(["[nitpick] naming style"]))
        assert findings[0].severity == "nitpick"
        assert findings[0].category == FindingCategory.NITPICK

    def test_hypothetical(self, router):
        findings = router.classify_findings(_make_critique(["[hypothetical] race condition"]))
        assert findings[0].severity == "hypothetical"
        assert findings[0].category == FindingCategory.HYPOTHETICAL

    def test_no_tag_defaults_real(self, router):
        findings = router.classify_findings(_make_critique(["missing error handling"]))
        assert findings[0].severity == "real"


class TestCategoryClassification:
    def test_spec_keywords(self, router):
        findings = router.classify_findings(_make_critique(
            ["[real] spec does not define error behavior"]
        ))
        assert findings[0].category == FindingCategory.SPEC

    def test_test_keywords(self, router):
        findings = router.classify_findings(_make_critique(
            ["[real] test coverage missing for edge case"]
        ))
        assert findings[0].category == FindingCategory.TEST

    def test_security_keywords(self, router):
        findings = router.classify_findings(_make_critique(
            ["[critical] SQL injection vulnerability in query builder"]
        ))
        assert findings[0].category == FindingCategory.SECURITY

    def test_impl_default(self, router):
        findings = router.classify_findings(_make_critique(
            ["[real] function returns wrong value for negative input"]
        ))
        assert findings[0].category == FindingCategory.IMPL

    def test_multiple_findings(self, router):
        findings = router.classify_findings(_make_critique([
            "[real] spec ambiguity in error handling",
            "[real] untested edge case",
            "[critical] buffer overflow",
            "[nitpick] naming convention",
        ]))
        assert len(findings) == 4
        assert findings[0].category == FindingCategory.SPEC
        assert findings[1].category == FindingCategory.TEST
        # "buffer overflow" doesn't match security keywords specifically
        assert findings[2].category == FindingCategory.IMPL
        assert findings[3].category == FindingCategory.NITPICK


class TestRouteToPhases:
    def test_routes_actionable_only(self, router):
        findings = router.classify_findings(_make_critique([
            "[real] spec issue",
            "[nitpick] minor style",
            "[hypothetical] race condition",
        ]))
        routed = router.route_to_phases(findings)
        # Only the spec finding is actionable
        assert len(routed) == 1
        assert Phase.SPEC_CRYSTALLIZATION in routed

    def test_empty_findings(self, router):
        findings = router.classify_findings(_make_critique([]))
        routed = router.route_to_phases(findings)
        assert routed == {}

    def test_all_nitpick_routes_nothing(self, router):
        findings = router.classify_findings(_make_critique([
            "[nitpick] style",
            "[hypothetical] edge case",
        ]))
        routed = router.route_to_phases(findings)
        assert routed == {}


class TestEarliestTargetPhase:
    def test_spec_earliest(self, router):
        findings = router.classify_findings(_make_critique([
            "[real] spec ambiguity",
            "[real] missing validation in implementation",
        ]))
        assert router.earliest_target_phase(findings) == Phase.SPEC_CRYSTALLIZATION

    def test_test_if_no_spec(self, router):
        findings = router.classify_findings(_make_critique([
            "[real] test coverage gap",
            "[real] wrong return value",
        ]))
        assert router.earliest_target_phase(findings) == Phase.TEST_FIRST

    def test_none_for_non_actionable(self, router):
        findings = router.classify_findings(_make_critique([
            "[nitpick] minor",
        ]))
        assert router.earliest_target_phase(findings) is None
