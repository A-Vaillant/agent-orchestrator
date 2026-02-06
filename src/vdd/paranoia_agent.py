"""The Paranoia Agent - adversarial code reviewer for VDD."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from vdd.config import ConfigError, get_api_key, get_default_model, get_timeout
from vdd.openrouter_client import OpenRouterClient, OpenRouterError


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
    """Adversarial code reviewer using OpenRouter API.

    Supports any model available on OpenRouter (Claude, GPT-4, Gemini, etc.).
    API key from OPENROUTER_API_KEY env var or ~/.config/vdd/config.toml.
    """

    def __init__(self, model: str | None = None, timeout: int | None = None):
        """Initialize the Paranoia Agent.

        Args:
            model: Model to use (e.g., "anthropic/claude-3.5-sonnet").
                   If None, uses default_model from config.
            timeout: Request timeout in seconds. If None, uses config or 120s.

        Raises:
            ParanoiaAgentError: If no model specified and no default configured,
                               or if API key not found.
        """
        # Load configuration
        try:
            api_key = get_api_key()
            config_timeout = get_timeout()
            default_model = get_default_model()
        except ConfigError as e:
            raise ParanoiaAgentError(str(e)) from e

        # Determine model to use
        self.model = model or default_model
        if not self.model:
            raise ParanoiaAgentError(
                "No model specified. Provide --model flag or set default_model "
                "in ~/.config/vdd/config.toml"
            )

        # Determine timeout
        self.timeout = timeout if timeout is not None else config_timeout

        # Initialize client
        self.client = OpenRouterClient(api_key=api_key, timeout=self.timeout)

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

        response = self._call_llm(user_prompt)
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

        response = self._call_llm(prompt)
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

        response = self._call_llm(prompt)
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

    def _call_llm(self, prompt: str) -> str:
        """Call LLM via OpenRouter API.

        Args:
            prompt: The user prompt to send

        Raises:
            ParanoiaAgentError: If API call fails
        """
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]

        try:
            return self.client.chat_completion(
                model=self.model,
                messages=messages,
            )
        except OpenRouterError as e:
            raise ParanoiaAgentError(
                f"OpenRouter API call failed: {e}",
                stderr=str(e),
            ) from e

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
