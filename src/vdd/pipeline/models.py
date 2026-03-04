"""Data models for the VSDD pipeline.

Defines pipeline phases, finding classification, phase results,
and the full pipeline state with JSON serialization.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any


class Phase(Enum):
    """Pipeline phases. Order defines priority for feedback routing."""

    SPEC_CRYSTALLIZATION = "spec_crystallization"
    TEST_FIRST = "test_first"
    ADVERSARIAL_REFINEMENT = "adversarial_refinement"
    FEEDBACK_INTEGRATION = "feedback_integration"
    FORMAL_HARDENING = "formal_hardening"
    CONVERGED = "converged"


class FindingCategory(Enum):
    """Categories for routing critique findings to phases."""

    SPEC = "spec"
    TEST = "test"
    IMPL = "impl"
    SECURITY = "security"
    NITPICK = "nitpick"
    HYPOTHETICAL = "hypothetical"


# Maps finding categories to the phase that should address them.
CATEGORY_PHASE_MAP: dict[FindingCategory, Phase] = {
    FindingCategory.SPEC: Phase.SPEC_CRYSTALLIZATION,
    FindingCategory.TEST: Phase.TEST_FIRST,
    FindingCategory.IMPL: Phase.ADVERSARIAL_REFINEMENT,
    FindingCategory.SECURITY: Phase.ADVERSARIAL_REFINEMENT,
    FindingCategory.NITPICK: Phase.ADVERSARIAL_REFINEMENT,
    FindingCategory.HYPOTHETICAL: Phase.ADVERSARIAL_REFINEMENT,
}


_VALID_SEVERITIES = frozenset({"critical", "real", "nitpick", "hypothetical"})


@dataclass(frozen=True)
class Finding:
    """A single classified finding from a critique."""

    raw_text: str
    severity: str  # "critical", "real", "nitpick", "hypothetical"
    category: FindingCategory
    phase_target: Phase

    def __post_init__(self) -> None:
        if self.severity not in _VALID_SEVERITIES:
            raise ValueError(
                f"Invalid severity {self.severity!r}, "
                f"must be one of {sorted(_VALID_SEVERITIES)}"
            )

    def to_dict(self) -> dict[str, str]:
        return {
            "raw_text": self.raw_text,
            "severity": self.severity,
            "category": self.category.value,
            "phase_target": self.phase_target.value,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Finding:
        try:
            return cls(
                raw_text=data["raw_text"],
                severity=data["severity"],
                category=FindingCategory(data["category"]),
                phase_target=Phase(data["phase_target"]),
            )
        except (KeyError, ValueError) as e:
            raise ValueError(f"Invalid Finding data: {e}") from e


@dataclass
class PhaseResult:
    """Result of executing a single pipeline phase."""

    phase: Phase
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    artifacts: dict[str, str] = field(default_factory=dict)
    critique_score: int | None = None
    critique_hallucinated: bool | None = None
    critique_raw: str | None = None
    findings: list[Finding] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase.value,
            "timestamp": self.timestamp.isoformat(),
            "artifacts": self.artifacts,
            "critique_score": self.critique_score,
            "critique_hallucinated": self.critique_hallucinated,
            "critique_raw": self.critique_raw,
            "findings": [f.to_dict() for f in self.findings],
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PhaseResult:
        try:
            return cls._from_dict_inner(data)
        except (KeyError, ValueError, TypeError) as e:
            raise ValueError(f"Invalid PhaseResult data: {e}") from e

    @classmethod
    def _from_dict_inner(cls, data: dict[str, Any]) -> PhaseResult:
        return cls(
            phase=Phase(data["phase"]),
            timestamp=datetime.fromisoformat(data["timestamp"]),
            artifacts=data.get("artifacts", {}),
            critique_score=data.get("critique_score"),
            critique_hallucinated=data.get("critique_hallucinated"),
            critique_raw=data.get("critique_raw"),
            findings=[Finding.from_dict(f) for f in data.get("findings", [])],
            notes=data.get("notes", ""),
        )


@dataclass
class PipelineState:
    """Full state of a pipeline run for a single work item."""

    item_id: str
    item_title: str
    current_phase: Phase = Phase.SPEC_CRYSTALLIZATION
    iteration: int = 0
    phase_history: list[PhaseResult] = field(default_factory=list)
    workspace: str = ""
    spec_path: str | None = None
    test_paths: list[str] = field(default_factory=list)
    impl_paths: list[str] = field(default_factory=list)
    description: str = ""
    artifact_hashes: dict[str, str] = field(default_factory=dict)

    @property
    def latest_score(self) -> int | None:
        """Most recent critique score, if any."""
        for result in reversed(self.phase_history):
            if result.critique_score is not None:
                return result.critique_score
        return None

    @property
    def latest_hallucinated(self) -> bool | None:
        """Most recent hallucination flag, if any."""
        for result in reversed(self.phase_history):
            if result.critique_hallucinated is not None:
                return result.critique_hallucinated
        return None

    @property
    def is_converged(self) -> bool:
        return self.current_phase == Phase.CONVERGED

    def to_json(self) -> str:
        """Serialize to JSON string."""
        data = {
            "item_id": self.item_id,
            "item_title": self.item_title,
            "current_phase": self.current_phase.value,
            "iteration": self.iteration,
            "phase_history": [r.to_dict() for r in self.phase_history],
            "workspace": self.workspace,
            "spec_path": self.spec_path,
            "test_paths": self.test_paths,
            "impl_paths": self.impl_paths,
            "description": self.description,
            "artifact_hashes": self.artifact_hashes,
        }
        return json.dumps(data, indent=2)

    @classmethod
    def from_json(cls, data: str) -> PipelineState:
        """Deserialize from JSON string.

        Raises:
            ValueError: If required fields are missing or data is malformed.
        """
        try:
            raw = json.loads(data)
            return cls(
                item_id=raw["item_id"],
                item_title=raw["item_title"],
                current_phase=Phase(raw["current_phase"]),
                iteration=raw.get("iteration", 0),
                phase_history=[PhaseResult.from_dict(r) for r in raw.get("phase_history", [])],
                workspace=raw.get("workspace", ""),
                spec_path=raw.get("spec_path"),
                test_paths=raw.get("test_paths", []),
                impl_paths=raw.get("impl_paths", []),
                description=raw.get("description", ""),
                artifact_hashes=raw.get("artifact_hashes", {}),
            )
        except (KeyError, ValueError, json.JSONDecodeError) as e:
            raise ValueError(f"Invalid pipeline state data: {e}") from e

    def save(self, base_dir: Path) -> Path:
        """Persist state to .vdd/pipelines/<item_id>.json."""
        pipelines_dir = base_dir / ".vdd" / "pipelines"
        pipelines_dir.mkdir(parents=True, exist_ok=True)
        path = pipelines_dir / f"{self.item_id}.json"
        path.write_text(self.to_json())
        return path

    @classmethod
    def load(cls, base_dir: Path, item_id: str) -> PipelineState:
        """Load state from .vdd/pipelines/<item_id>.json.

        Raises:
            FileNotFoundError: If no state file exists for the given item_id.
        """
        path = base_dir / ".vdd" / "pipelines" / f"{item_id}.json"
        return cls.from_json(path.read_text())
