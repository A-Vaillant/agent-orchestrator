"""Tests for pipeline data models and serialization."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from vdd.pipeline.models import (
    CATEGORY_PHASE_MAP,
    Finding,
    FindingCategory,
    Phase,
    PhaseResult,
    PipelineState,
)


class TestPhaseEnum:
    def test_all_phases_exist(self):
        assert len(Phase) == 6
        assert Phase.SPEC_CRYSTALLIZATION.value == "spec_crystallization"
        assert Phase.CONVERGED.value == "converged"

    def test_phases_are_distinct(self):
        values = [p.value for p in Phase]
        assert len(values) == len(set(values))


class TestFindingCategory:
    def test_all_categories_mapped(self):
        for cat in FindingCategory:
            assert cat in CATEGORY_PHASE_MAP


class TestFinding:
    def test_frozen(self):
        f = Finding(
            raw_text="[real] bad thing",
            severity="real",
            category=FindingCategory.IMPL,
            phase_target=Phase.ADVERSARIAL_REFINEMENT,
        )
        with pytest.raises(AttributeError):
            f.severity = "nitpick"  # type: ignore[misc]

    def test_roundtrip(self):
        f = Finding(
            raw_text="[critical] security hole",
            severity="critical",
            category=FindingCategory.SECURITY,
            phase_target=Phase.ADVERSARIAL_REFINEMENT,
        )
        restored = Finding.from_dict(f.to_dict())
        assert restored == f

    def test_from_dict_values(self):
        data = {
            "raw_text": "test",
            "severity": "nitpick",
            "category": "nitpick",
            "phase_target": "adversarial_refinement",
        }
        f = Finding.from_dict(data)
        assert f.category == FindingCategory.NITPICK
        assert f.phase_target == Phase.ADVERSARIAL_REFINEMENT


class TestPhaseResult:
    def test_defaults(self):
        r = PhaseResult(phase=Phase.SPEC_CRYSTALLIZATION)
        assert r.critique_score is None
        assert r.findings == []
        assert r.notes == ""
        assert isinstance(r.timestamp, datetime)

    def test_roundtrip(self):
        finding = Finding(
            raw_text="[real] issue",
            severity="real",
            category=FindingCategory.IMPL,
            phase_target=Phase.ADVERSARIAL_REFINEMENT,
        )
        r = PhaseResult(
            phase=Phase.ADVERSARIAL_REFINEMENT,
            critique_score=7,
            critique_hallucinated=False,
            findings=[finding],
            notes="some notes",
        )
        restored = PhaseResult.from_dict(r.to_dict())
        assert restored.phase == r.phase
        assert restored.critique_score == 7
        assert restored.critique_hallucinated is False
        assert len(restored.findings) == 1
        assert restored.findings[0].raw_text == "[real] issue"

    def test_with_artifacts(self):
        r = PhaseResult(
            phase=Phase.TEST_FIRST,
            artifacts={"tests": "/path/to/tests.py", "impl": "/path/to/impl.py"},
        )
        data = r.to_dict()
        assert data["artifacts"]["tests"] == "/path/to/tests.py"


class TestPipelineState:
    def test_defaults(self):
        s = PipelineState(item_id="1", item_title="test")
        assert s.current_phase == Phase.SPEC_CRYSTALLIZATION
        assert s.iteration == 0
        assert s.latest_score is None
        assert s.latest_hallucinated is None
        assert not s.is_converged

    def test_latest_score_from_history(self):
        s = PipelineState(item_id="1", item_title="test")
        s.phase_history.append(PhaseResult(phase=Phase.SPEC_CRYSTALLIZATION, critique_score=6))
        s.phase_history.append(PhaseResult(phase=Phase.ADVERSARIAL_REFINEMENT, critique_score=8))
        assert s.latest_score == 8

    def test_latest_score_skips_none(self):
        s = PipelineState(item_id="1", item_title="test")
        s.phase_history.append(PhaseResult(phase=Phase.SPEC_CRYSTALLIZATION, critique_score=6))
        s.phase_history.append(PhaseResult(phase=Phase.TEST_FIRST))  # no critique
        assert s.latest_score == 6

    def test_is_converged(self):
        s = PipelineState(item_id="1", item_title="test", current_phase=Phase.CONVERGED)
        assert s.is_converged

    def test_json_roundtrip(self):
        s = PipelineState(
            item_id="42",
            item_title="Auth module",
            current_phase=Phase.TEST_FIRST,
            iteration=3,
            workspace="/tmp/workspace",
            spec_path="/tmp/workspace/specs/spec.md",
            test_paths=["/tmp/workspace/tests/test_auth.py"],
            description="Implement OAuth2",
        )
        s.phase_history.append(
            PhaseResult(phase=Phase.SPEC_CRYSTALLIZATION, critique_score=8, critique_hallucinated=True)
        )

        json_str = s.to_json()
        restored = PipelineState.from_json(json_str)

        assert restored.item_id == "42"
        assert restored.current_phase == Phase.TEST_FIRST
        assert restored.iteration == 3
        assert restored.spec_path == "/tmp/workspace/specs/spec.md"
        assert len(restored.phase_history) == 1
        assert restored.phase_history[0].critique_score == 8

    def test_artifact_hashes_roundtrip(self):
        s = PipelineState(
            item_id="1",
            item_title="test",
            artifact_hashes={"src/x.py": "abc123", "src/y.py": "def456"},
        )
        json_str = s.to_json()
        restored = PipelineState.from_json(json_str)
        assert restored.artifact_hashes == {"src/x.py": "abc123", "src/y.py": "def456"}

    def test_artifact_hashes_default_empty(self):
        s = PipelineState(item_id="1", item_title="test")
        assert s.artifact_hashes == {}

    def test_artifact_hashes_missing_in_json(self):
        """Backward compat: old JSON without artifact_hashes deserializes fine."""
        raw = json.dumps({
            "item_id": "1",
            "item_title": "test",
            "current_phase": "spec_crystallization",
        })
        s = PipelineState.from_json(raw)
        assert s.artifact_hashes == {}

    def test_save_and_load(self, tmp_path):
        s = PipelineState(item_id="1", item_title="test", workspace=str(tmp_path))
        saved_path = s.save(tmp_path)
        assert saved_path.exists()

        loaded = PipelineState.load(tmp_path, "1")
        assert loaded.item_id == "1"
        assert loaded.item_title == "test"

    def test_load_missing_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            PipelineState.load(tmp_path, "nonexistent")

    def test_from_json_malformed_raises(self):
        with pytest.raises(ValueError, match="Invalid pipeline state"):
            PipelineState.from_json('{"not": "valid state"}')

    def test_from_json_bad_json_raises(self):
        with pytest.raises(ValueError, match="Invalid pipeline state"):
            PipelineState.from_json("not json at all")


class TestFindingFromDictErrors:
    def test_missing_key(self):
        with pytest.raises(ValueError, match="Invalid Finding"):
            Finding.from_dict({"raw_text": "x"})  # missing severity, category, phase_target

    def test_bad_enum_value(self):
        with pytest.raises(ValueError, match="Invalid Finding"):
            Finding.from_dict({
                "raw_text": "x",
                "severity": "real",
                "category": "bogus",
                "phase_target": "spec_crystallization",
            })
