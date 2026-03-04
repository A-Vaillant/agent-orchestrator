"""Abstract interface for builder agents.

The builder is the entity that produces artifacts: specs, tests,
implementation code. The orchestrator delegates to it and processes
the results.

Implementations: OpenRouterBuilder (LLM via OpenRouter API).
Future: ClaudeCodeBuilder (subprocess), LocalLLMBuilder, etc.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass
class BuilderResult:
    """Result from a builder operation.

    Attributes:
        content: Primary text output (spec text, test code, impl code).
        artifacts: Mapping of filename -> content for multi-file output.
                   When the builder produces multiple files, each gets
                   an entry. The orchestrator writes these to disk.
        notes: Builder's commentary on what it produced and why.
    """

    content: str
    artifacts: dict[str, str] = field(default_factory=dict)
    notes: str = ""


@runtime_checkable
class BuilderProtocol(Protocol):
    """Agent that produces code artifacts on demand.

    Each method receives context about what's needed and returns
    a BuilderResult. The orchestrator handles file I/O and phase
    transitions.
    """

    def draft_spec(
        self,
        description: str,
        *,
        context: str | None = None,
    ) -> BuilderResult:
        """Draft a behavioral specification from a feature description.

        Args:
            description: What needs to be built.
            context: Additional context (prior spec, domain info, etc.).
        """
        ...

    def write_tests(
        self,
        spec: str,
        *,
        context: str | None = None,
    ) -> BuilderResult:
        """Write tests based on the approved spec. Tests must fail.

        Args:
            spec: The approved specification to write tests for.
            context: Additional context (existing code, framework, etc.).
        """
        ...

    def implement(
        self,
        spec: str,
        tests: str,
        *,
        context: str | None = None,
    ) -> BuilderResult:
        """Write minimal implementation to pass the tests.

        Args:
            spec: The approved specification.
            tests: The test code that must pass.
            context: Additional context (project structure, etc.).
        """
        ...

    def refine(
        self,
        code: str,
        findings: list[str],
        *,
        phase: str = "impl",
        context: str | None = None,
    ) -> BuilderResult:
        """Refine existing code to address critique findings.

        Args:
            code: The current code to refine.
            findings: List of specific issues to address.
            phase: Which phase the findings target ("spec", "test", "impl").
            context: Additional context (full critique, etc.).
        """
        ...
