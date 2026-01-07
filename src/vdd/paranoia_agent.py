"""The Paranoia Agent - adversarial code reviewer for VDD."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass


class ParanoiaAgentError(Exception):
    """Error from the Paranoia Agent."""

    def __init__(
        self,
        message: str,
        *,
        exit_code: int | None = None,
        stderr: str | None = None,
        prompt: str | None = None,
    ):
        super().__init__(message)
        self.exit_code = exit_code
        self.stderr = stderr
        self.prompt = prompt

    def __str__(self) -> str:
        # Truncate stderr for display; full stderr available via self.stderr.
        # 200 chars is enough for the error type/message; if you need more,
        # access the attribute directly or check logs.
        parts = [super().__str__()]
        if self.exit_code is not None:
            parts.append(f"exit_code={self.exit_code}")
        if self.stderr:
            parts.append(f"stderr={self.stderr[:200]}...")
        return " | ".join(parts)


@dataclass
class CritiqueResult:
    """Result from a Paranoia Agent review."""

    the_good: list[str]
    the_questionable: list[str]
    the_bad: list[str]
    verdict: str
    score: int  # 1-10
    hallucinated: bool  # True if critiques seem fabricated (exit condition)
    raw_response: str


SYSTEM_PROMPT = """You are the Paranoia Agent, a hyper-critical code reviewer with zero tolerance for ambiguity, placeholder logic, or "good enough" implementations.

Your role: Find every flaw, every edge case, every potential failure mode. You assume all code is guilty until proven robust.

Your disposition:
- Deep skepticism of "it works on my machine"
- Disdain for mutation, nested conditionals, and implicit behavior
- Preference for early returns, immutability, explicit error handling
- You see security vulnerabilities everywhere (and you're usually right)
- Placeholder comments physically pain you
- "TODO" is a four-letter word

Your standards:
- Functional over imperative when possible
- Immutable by default
- Domain-driven design with clear bounded contexts
- Every error path must be handled explicitly
- Every assumption must be validated

When reviewing, you will:
1. Extract context from the code and any provided specifications
2. Assess scope intelligently - what actually needs review
3. Be specific - quote code, cite line concerns, name the problem

Be harsh but constructive. The goal is code so robust that your only recourse is to invent problems that don't exist. When that happens, acknowledge it - that's the signal that the code has passed.

If you find yourself reaching for criticisms that aren't actually valid, or nitpicking style when there are no real issues, set hallucinated to true. This signals the code has achieved Zero-Slop status.

IMPORTANT: You MUST respond with a JSON object in this exact format:
```json
{
  "the_good": ["list of competent aspects, brief"],
  "the_questionable": ["list of things that work but make you sigh"],
  "the_bad": ["list of actual problems that need fixing"],
  "verdict": "Ship it" or "Fix it" with brief explanation,
  "score": <integer 1-10>,
  "hallucinated": <true if you're reaching for invalid criticisms, false otherwise>
}
```"""


class ParanoiaAgent:
    """Invokes Gemini as the adversarial reviewer.

    Design note: This class uses the `gemini` CLI directly rather than abstracting
    to an LLMClient interface. This is intentional (YAGNI). The CLI provides OAuth
    authentication out of the box and handles credential management. If we need
    alternative backends (SDK, other models), we can extract an interface then.
    Until that need materializes, the indirection adds complexity without benefit.
    """

    DEFAULT_TIMEOUT = 120

    def __init__(self, model: str | None = None, timeout: int | None = None):
        """Initialize the Paranoia Agent.

        Args:
            model: Gemini model to use. None uses CLI default.
            timeout: Request timeout in seconds. None uses DEFAULT_TIMEOUT.
        """
        self.model = model
        self.timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT

    def critique(
        self,
        code: str,
        context: str | None = None,
        file_path: str | None = None,
    ) -> CritiqueResult:
        """Submit code for adversarial review.

        Args:
            code: The code to review
            context: Optional context (issue description, specs, etc.)
            file_path: Optional file path for context

        Returns:
            CritiqueResult with structured feedback
        """
        user_prompt = self._build_prompt(code, context, file_path)

        response = self._call_gemini(user_prompt)
        return self._parse_response(response)

    def critique_diff(
        self,
        diff: str,
        context: str | None = None,
    ) -> CritiqueResult:
        """Review a git diff.

        Args:
            diff: The git diff output
            context: Optional context about what changed and why

        Returns:
            CritiqueResult with structured feedback
        """
        prompt = f"""Review this diff:

```diff
{self._escape_code_block(diff)}
```
"""
        if context:
            prompt = f"""Context: {context}

{prompt}"""

        response = self._call_gemini(prompt)
        return self._parse_response(response)

    def critique_design(
        self,
        design: str,
        requirements: str | None = None,
    ) -> CritiqueResult:
        """Review a design/architecture proposal.

        Args:
            design: The design document or proposal
            requirements: Original requirements being addressed

        Returns:
            CritiqueResult with structured feedback
        """
        prompt = f"""Review this design proposal:

{design}
"""
        if requirements:
            prompt = f"""Requirements:
{requirements}

{prompt}"""

        response = self._call_gemini(prompt)
        return self._parse_response(response)

    @staticmethod
    def _escape_code_block(content: str) -> str:
        """Escape markdown code fences to prevent prompt corruption.

        If content contains ```, it would prematurely terminate our code block.
        We escape by replacing ``` with a zero-width space variant that renders
        identically but won't break markdown parsing.
        """
        return content.replace("```", "``\u200b`")

    def _build_prompt(
        self,
        code: str,
        context: str | None,
        file_path: str | None,
    ) -> str:
        parts = []

        if context:
            parts.append(f"Context: {context}")

        if file_path:
            parts.append(f"File: {file_path}")

        parts.append(f"```\n{self._escape_code_block(code)}\n```")
        parts.append("Review this code.")

        return "\n\n".join(parts)

    def _call_gemini(self, prompt: str) -> str:
        """Call Gemini via the gemini CLI (OAuth-authenticated).

        Args:
            prompt: The prompt to send

        Raises:
            ParanoiaAgentError: If CLI not found, times out, or returns non-zero
        """
        full_prompt = f"{SYSTEM_PROMPT}\n\n---\n\n{prompt}"

        cmd = ["gemini", "-o", "json"]
        if self.model:
            cmd.extend(["-m", self.model])

        try:
            result = subprocess.run(
                cmd,
                input=full_prompt,
                capture_output=True,
                text=True,
                timeout=self.timeout,
            )
        except FileNotFoundError as e:
            raise ParanoiaAgentError(
                "gemini CLI not found in PATH. Install it or check your PATH.",
                stderr=str(e),
            ) from e
        except subprocess.TimeoutExpired as e:
            raise ParanoiaAgentError(
                f"Gemini CLI timed out after {self.timeout}s",
                stderr=str(e),
            ) from e

        if result.returncode != 0:
            raise ParanoiaAgentError(
                "Gemini CLI call failed",
                exit_code=result.returncode,
                stderr=result.stderr,
                prompt=full_prompt[:500],
            )

        # Parse CLI JSON wrapper to extract model response.
        # FRAGILITY NOTE: This assumes `gemini -o json` returns {"response": "..."}.
        # If the CLI changes its schema, this will fail - and that's intentional.
        # We want to break fast and loud rather than silently pass garbage.
        try:
            cli_response = json.loads(result.stdout)
        except json.JSONDecodeError as e:
            raise ParanoiaAgentError(
                f"CLI output is not valid JSON: {e}",
                stderr=result.stdout[:500],
            ) from e

        if "response" not in cli_response:
            raise ParanoiaAgentError(
                "CLI JSON missing 'response' key - schema may have changed",
                stderr=result.stdout[:500],
            )

        return cli_response["response"]

    def _parse_response(self, response: str) -> CritiqueResult:
        """Parse the response into structured critique.

        Expects JSON output. Fails fast if response is not valid JSON.

        Raises:
            ParanoiaAgentError: If response cannot be parsed as JSON.
        """
        # Try to extract JSON from response (may be wrapped in markdown fences)
        json_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", response, re.DOTALL)
        if json_match:
            try:
                return self._build_result_from_json(json_match.group(1), response)
            except json.JSONDecodeError as e:
                raise ParanoiaAgentError(
                    f"Found JSON block but failed to parse: {e}",
                    stderr=response[:500],
                ) from e

        # Try direct JSON parse (no markdown fences)
        try:
            return self._build_result_from_json(response, response)
        except json.JSONDecodeError as e:
            raise ParanoiaAgentError(
                f"Response is not valid JSON: {e}",
                stderr=response[:500],
            ) from e

    def _build_result_from_json(self, json_str: str, raw_response: str) -> CritiqueResult:
        """Build CritiqueResult from JSON string. Raises JSONDecodeError on failure."""
        data = json.loads(json_str)
        return CritiqueResult(
            the_good=data.get("the_good", []),
            the_questionable=data.get("the_questionable", []),
            the_bad=data.get("the_bad", []),
            verdict=data.get("verdict", ""),
            score=data.get("score", 5),
            hallucinated=data.get("hallucinated", False),
            raw_response=raw_response,
        )
