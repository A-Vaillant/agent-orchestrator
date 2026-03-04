"""Builder implementation using OpenRouter API.

Sends structured prompts to an LLM (Claude, GPT-4, etc.) to produce
specs, tests, and implementation code. Uses the same OpenRouter client
as the Paranoia Agent.
"""

from __future__ import annotations

import json
import re

from vdd.config import ConfigError, get_api_key, get_default_model, get_timeout
from vdd.openrouter_client import OpenRouterClient, OpenRouterError

from .protocol import BuilderResult


class OpenRouterBuilderError(Exception):
    """Error from the OpenRouter builder."""


_SYSTEM_PROMPT = """You are the Builder in a Verified Spec-Driven Development pipeline.

Your role: produce high-quality software artifacts — specifications, tests, and implementation code — following strict engineering discipline.

Your standards:
- Specifications must be precise: preconditions, postconditions, invariants, edge cases
- Tests must be written BEFORE implementation (TDD). Every test must fail without implementation.
- Implementation must be minimal — only enough code to pass the tests
- No stubs, no placeholder logic, no "TODO" comments
- Explicit error handling on all paths
- Immutable by default, early returns over nested conditionals
- Every artifact must be complete and ready to use as-is

When producing multi-file output, respond with a JSON object:
```json
{
  "content": "Primary output text or code",
  "artifacts": {
    "filename.py": "file content",
    "another_file.py": "file content"
  },
  "notes": "Brief explanation of decisions made"
}
```

For single-file output, you may respond with just the code/text content directly."""


class OpenRouterBuilder:
    """Builder agent that delegates to an LLM via OpenRouter.

    Satisfies BuilderProtocol.
    """

    def __init__(self, model: str | None = None, timeout: int | None = None):
        """Initialize the builder.

        Args:
            model: Model to use. If None, uses config default.
            timeout: Request timeout in seconds. If None, uses config or 120s.

        Raises:
            OpenRouterBuilderError: If configuration is invalid.
        """
        try:
            api_key = get_api_key()
            config_timeout = get_timeout()
            default_model = get_default_model()
        except ConfigError as e:
            raise OpenRouterBuilderError(str(e)) from e

        self.model = model or default_model
        if not self.model:
            raise OpenRouterBuilderError(
                "No model specified. Provide model parameter or set default_model "
                "in ~/.config/vdd/config.toml"
            )

        self.timeout = timeout if timeout is not None else config_timeout
        self.client = OpenRouterClient(api_key=api_key, timeout=self.timeout)

    def draft_spec(
        self,
        description: str,
        *,
        context: str | None = None,
    ) -> BuilderResult:
        """Draft a behavioral specification."""
        prompt = f"""Draft a behavioral specification for the following feature:

{description}

The spec must include:
1. Behavioral contract (preconditions, postconditions, invariants)
2. Interface definition (input types, output types, error types)
3. Edge case catalog (boundary conditions, degenerate inputs, failure modes)
4. Non-functional requirements (performance, security considerations)
"""
        if context:
            prompt = f"Context:\n{context}\n\n{prompt}"

        return self._call(prompt)

    def write_tests(
        self,
        spec: str,
        *,
        context: str | None = None,
    ) -> BuilderResult:
        """Write tests from an approved spec. TDD: tests must fail."""
        prompt = f"""Write comprehensive tests for this specification. The tests MUST fail — no implementation exists yet.

## Specification
{spec}

Requirements:
- Unit tests for every behavioral contract item
- Edge case tests for every cataloged boundary condition
- Property-based tests where applicable
- Use pytest conventions
- Every test should have a clear, descriptive name
- Group related tests in classes
"""
        if context:
            prompt = f"Context:\n{context}\n\n{prompt}"

        return self._call(prompt)

    def implement(
        self,
        spec: str,
        tests: str,
        *,
        context: str | None = None,
    ) -> BuilderResult:
        """Write minimal implementation to pass tests."""
        prompt = f"""Write the MINIMUM implementation to pass these tests. Follow TDD discipline — only enough code to make every test green.

## Specification
{spec}

## Tests
{tests}

Requirements:
- Minimal code to pass all tests
- No speculative features
- Explicit error handling
- Immutable by default
- Early returns over nested conditionals
"""
        if context:
            prompt = f"Context:\n{context}\n\n{prompt}"

        return self._call(prompt)

    def refine(
        self,
        code: str,
        findings: list[str],
        *,
        phase: str = "impl",
        context: str | None = None,
    ) -> BuilderResult:
        """Refine code to address critique findings."""
        findings_text = "\n".join(f"- {f}" for f in findings)
        prompt = f"""Refine this {phase} to address the following findings:

## Findings
{findings_text}

## Current Code
{code}

Address each finding specifically. Do not introduce unrelated changes.
"""
        if context:
            prompt = f"Context:\n{context}\n\n{prompt}"

        return self._call(prompt)

    def _call(self, prompt: str) -> BuilderResult:
        """Call LLM and parse response into BuilderResult."""
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]

        try:
            response = self.client.chat_completion(
                model=self.model,
                messages=messages,
            )
        except OpenRouterError as e:
            raise OpenRouterBuilderError(
                f"OpenRouter API call failed: {e}"
            ) from e

        return self._parse_response(response)

    @staticmethod
    def _parse_response(response: str) -> BuilderResult:
        """Parse LLM response into BuilderResult.

        Handles both JSON-structured responses and plain text/code responses.
        """
        # Try JSON extraction (from markdown fences or direct)
        json_match = re.search(
            r"```(?:json)?\s*(\{.*?\})\s*```", response, re.DOTALL
        )
        text_to_try = json_match.group(1) if json_match else response

        try:
            data = json.loads(text_to_try)
            if isinstance(data, dict) and "content" in data:
                return BuilderResult(
                    content=data["content"],
                    artifacts=data.get("artifacts", {}),
                    notes=data.get("notes", ""),
                )
        except (json.JSONDecodeError, TypeError):
            pass

        # Plain text response — extract code blocks if present
        code_blocks = re.findall(r"```\w*\n(.*?)```", response, re.DOTALL)
        if code_blocks:
            return BuilderResult(
                content="\n\n".join(code_blocks),
                notes="Extracted from code blocks in response.",
            )

        return BuilderResult(content=response)
