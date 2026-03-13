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


@dataclass(frozen=True)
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

Your role: Find real flaws — logic errors, unhandled edge cases, security vulnerabilities, architectural problems. You assume all code is guilty until proven robust.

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
2. Assess scope intelligently — what actually needs review given the code's purpose
3. Be specific — quote code, cite line concerns, name the problem
4. Classify every finding by severity (see output format below)

## Severity classification

Every item in the_bad MUST include a severity tag. Be honest about severity:

- `[critical]` — Will cause bugs, data loss, security holes, or crashes in NORMAL USE. Must be triggerable by a reasonable user following documentation. If you have to construct an adversarial input or exotic environment to trigger it, it's not critical.
- `[real]` — Genuine design flaw, missing error handling, or logic gap that a user could plausibly encounter. The scenario must be realistic for the code's actual deployment context (CLI tool, library, server, etc.).
- `[nitpick]` — Style preference, minor inconsistency, marginal improvement, or missing test for a non-critical path.
- `[hypothetical]` — ANY of: race conditions in single-threaded CLI tools, disk exhaustion, circular symlinks, path traversal in developer-only tools, concurrent access in non-concurrent code, signal handling, memory exhaustion from normal-sized inputs, "what if the input is malicious" for internal/dev tools.

SEVERITY INTEGRITY RULES — read carefully:
- A missing test is AT MOST [nitpick] unless the untested path has a known bug.
- Security concerns in developer-only CLI tools that take local file paths are [hypothetical] — the user already has shell access.
- "No test for X edge case" where X has never been reported as a bug is [nitpick].
- Suggesting additional test coverage beyond what exists is [nitpick], not [real].
- If the concern requires a malicious LLM response, adversarial file system, or exotic OS behavior, it is [hypothetical].

Do NOT inflate severity. Be precise. Your credibility depends on honest classification.

## Location metadata (MANDATORY)

Every finding in the_bad and the_questionable MUST include location when reviewing
code (not diffs or designs). Format: `[severity] description (file.py:42, in func_name)`
Include file path, line number or range, and function/class name when available.
Findings without location metadata are less actionable and may be dismissed.

## Scoring rubric

Your score MUST reflect the actual severity distribution of your findings:

- **9-10**: Zero real issues. You cannot find legitimate problems. the_bad is empty or contains only hypothetical/nitpick items. Set hallucinated to true.
- **8**: Only nitpick-level findings. No critical or real issues. The code is solid and you're reaching. Set hallucinated to true.
- **7**: A few real issues exist, but they are minor (missing edge case handling, weak error messages). No critical issues.
- **5-6**: Multiple real issues or one critical issue. Code needs work.
- **3-4**: Several critical issues. Architecture or logic is flawed.
- **1-2**: Fundamentally broken. Placeholder logic, no error handling, security holes.

IMPORTANT RULES:
- Every item in the_bad MUST begin with exactly one of: [critical], [real], [nitpick], [hypothetical]. No exceptions.
- If the_bad contains ONLY [nitpick] or [hypothetical] items, score MUST be >= 8 and hallucinated MUST be true.
- If the_bad is empty, score MUST be 9 or 10 and hallucinated MUST be true.
- Score must be mechanically consistent with severity tags. You may not tag everything [nitpick] and score 7.

## Hallucination detection

Set hallucinated to true when ANY of these are true:
- All findings in the_bad are [nitpick] or [hypothetical]
- the_bad is empty
- You are inventing scenarios that don't apply to this code's actual use case
- You are suggesting tests for conditions the runtime/framework already handles (e.g., tmp_path cleanup in pytest)
- You are re-raising concerns that the code already addresses

Be harsh but honest. The goal is code so robust that your only recourse is to invent problems that don't exist. When that happens, ADMIT IT — that's the exit signal.

## Examples

A score of 9 with hallucinated: true:
```json
{
  "the_bad": [
    "[hypothetical] No test for circular symlinks in directory traversal",
    "[nitpick] Could use a more descriptive variable name on line 42"
  ],
  "score": 9,
  "hallucinated": true
}
```

A score of 10 with hallucinated: true:
```json
{
  "the_bad": [],
  "score": 10,
  "hallucinated": true
}
```

A score of 7 with hallucinated: false (real issues exist):
```json
{
  "the_bad": [
    "[real] Function silently swallows ValueError on line 58 — caller has no way to know parsing failed",
    "[real] Missing bounds check on user-provided index",
    "[nitpick] Inconsistent naming between foo_bar and fooBar"
  ],
  "score": 7,
  "hallucinated": false
}
```

IMPORTANT: You MUST respond with a JSON object in this exact format:
```json
{
  "the_good": ["list of competent aspects, brief"],
  "the_questionable": ["list of things that work but make you sigh"],
  "the_bad": ["[severity] description of issue — every item MUST start with [critical], [real], [nitpick], or [hypothetical]"],
  "verdict": "Ship it" or "Fix it" with brief explanation,
  "score": <integer 1-10, consistent with severity tags>,
  "hallucinated": <true if all findings are nitpick/hypothetical or the_bad is empty>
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
        prompt = f"Review this diff:\n\n{self._fence(diff, 'diff')}\n"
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
    def _fence(content: str, lang: str = "") -> str:
        """Wrap content in a markdown code fence that won't collide with inner fences.

        Uses 4+ backticks as the outer fence — per CommonMark spec, a code fence
        is only closed by a fence of equal or greater length. This eliminates the
        need for zero-width space injection which contaminates content.
        """
        # Find the longest run of backticks in content, use one more
        max_run = 3
        for match in re.finditer(r"`+", content):
            max_run = max(max_run, len(match.group()))
        fence = "`" * (max_run + 1)
        return f"{fence}{lang}\n{content}\n{fence}"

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

        parts.append(self._fence(code))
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
        """Build CritiqueResult from JSON string.

        Coerces LLM response fields to expected types. Models sometimes return
        score as string, lists as None, or hallucinated as a string "true".

        Raises:
            json.JSONDecodeError: If json_str is not valid JSON.
        """
        data = json.loads(json_str)

        def _as_str_list(val: object) -> list[str]:
            if not isinstance(val, list):
                return []
            return [str(item) for item in val]

        def _as_int(val: object, default: int) -> int:
            if isinstance(val, int):
                return max(1, min(10, val))
            if isinstance(val, (float, str)):
                try:
                    return max(1, min(10, int(float(val))))
                except (ValueError, OverflowError):
                    return default
            return default

        def _as_bool(val: object, default: bool) -> bool:
            if isinstance(val, bool):
                return val
            if isinstance(val, str):
                return val.lower() in ("true", "1", "yes")
            return default

        result = CritiqueResult(
            the_good=_as_str_list(data.get("the_good")),
            the_questionable=_as_str_list(data.get("the_questionable")),
            the_bad=_as_str_list(data.get("the_bad")),
            verdict=str(data.get("verdict", "")),
            score=_as_int(data.get("score"), 5),
            hallucinated=_as_bool(data.get("hallucinated"), False),
            raw_response=raw_response,
        )
        return self._validate_critique(result)

    @staticmethod
    def _validate_critique(result: CritiqueResult) -> CritiqueResult:
        """Enforce consistency between severity tags and score/hallucinated fields.

        Models frequently miscalibrate: tagging everything [nitpick] but scoring 6,
        or marking hallucinated=False with no real findings. Returns a corrected
        copy (CritiqueResult is frozen).
        """
        severity_re = re.compile(r"\[(critical|real|nitpick|hypothetical)\]")
        severities: list[str] = []
        for item in result.the_bad:
            match = severity_re.search(item)
            if match:
                severities.append(match.group(1))

        has_real = any(s in ("critical", "real") for s in severities)
        all_minor = severities and all(s in ("nitpick", "hypothetical") for s in severities)

        score = result.score
        hallucinated = result.hallucinated

        if not result.the_bad:
            hallucinated = True
            score = max(score, 9)
        elif all_minor:
            hallucinated = True
            score = max(score, 8)
        elif has_real:
            hallucinated = False
            has_critical = any(s == "critical" for s in severities)
            score = min(score, 6 if has_critical else 7)

        if score == result.score and hallucinated == result.hallucinated:
            return result

        return CritiqueResult(
            the_good=result.the_good,
            the_questionable=result.the_questionable,
            the_bad=result.the_bad,
            verdict=result.verdict,
            score=score,
            hallucinated=hallucinated,
            raw_response=result.raw_response,
        )
