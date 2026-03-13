"""Referee model — verifies critic output using RLM-style selective code access.

The referee sees the full critique and a file manifest (paths + line counts)
but never the full source. It requests specific code regions to verify findings,
similar to the RLM pattern where prompts are treated as external symbolic objects
with selective access.

Current implementation: simplified multi-turn chat (MAX_TURNS rounds).
See _RLM_STUB_NOTE for what true RLM integration would require.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass

from vdd.config import ConfigError, get_api_key, get_timeout
from vdd.openrouter_client import OpenRouterClient, OpenRouterError
from vdd.paranoia_agent import CritiqueResult, ParanoiaAgent, ParanoiaAgentError


class RefereeError(Exception):
    """Error from the Referee."""


@dataclass(frozen=True)
class RefereeVerdict:
    """Result of referee verification."""

    confirmed: list[str]    # findings the referee agrees with
    dismissed: list[str]    # findings the referee rejects (with reason)
    adjusted: list[str]     # findings the referee modified (new text)
    commentary: str         # overall assessment
    raw_response: str


_RLM_STUB_NOTE = """
RLM Integration Stub
=====================
Current implementation uses a fixed multi-turn chat pattern (MAX_TURNS rounds).
True RLM integration would require:

1. Prompt as external symbolic variable: the critique + file manifest live in
   a REPL environment variable, not in the context window. The model writes
   code to slice/transform/query them.

2. Programmatic sub-calls: the referee would write code in loops to inspect
   multiple regions, rather than verbally requesting them one at a time.
   This enables O(n) or O(n^2) inspections over n findings.

3. Recursive depth: sub-calls could themselves be RLMs, enabling hierarchical
   verification (e.g., sub-referee for each file).

Blockers for true RLM:
- No sandboxed REPL execution environment in vdd yet
- Sequential sub-calls only (no parallel execution)
- Brittle answer extraction (FINAL/FINAL_VAR pattern from the paper)
- Model-specific system prompts needed (Qwen vs GPT behave very differently)

When a REPL sandbox is available, replace the multi-turn chat in verify()
with a code-generation loop where the referee writes Python to inspect artifacts.
"""

_REFEREE_SYSTEM_PROMPT = """You are the Referee, a senior reviewer who verifies another model's code critique.

You will receive:
1. A critique (JSON with the_good, the_bad, the_questionable, verdict, score)
2. A file manifest listing all reviewed files with their line counts

You have NOT seen the source code. To verify findings, you can request specific
code regions by including REQUEST_CODE blocks in your response:

```request
file: path/to/file.py
lines: 42-67
```

You may include multiple REQUEST_CODE blocks. After receiving the code regions,
you will produce your final verdict.

## Your job

For each finding in the_bad:
- Does the description make sense given what you can see?
- Is the severity tag appropriate?
- Is the finding specific enough to act on?

## Output format (final turn only)

Respond with JSON (in a ```json fence):
{
  "confirmed": ["[severity] finding text that you agree with"],
  "dismissed": ["[severity] original finding — REASON for dismissal"],
  "adjusted": ["[new_severity] adjusted finding text"],
  "commentary": "Brief overall assessment of the critique quality"
}

Rules:
- Every item from the_bad must appear in exactly one of confirmed/dismissed/adjusted
- dismissed items must include a reason after the em dash
- adjusted items replace the original (use the new severity tag if changed)
- Be concise. Don't pad.
"""


class Referee:
    """Verifies critic output using multi-turn selective code access.

    The referee never sees full source — only regions it explicitly requests.
    This is a simplified RLM pattern: external data as symbolic reference,
    selective access via structured requests.
    """

    MAX_TURNS = 3

    def __init__(self, model: str, timeout: int | None = None) -> None:
        """Initialize the referee.

        Args:
            model: OpenRouter model ID for the referee.
            timeout: Request timeout in seconds. Uses config default if None.

        Raises:
            RefereeError: If API key not found.
        """
        try:
            api_key = get_api_key()
            config_timeout = get_timeout()
        except ConfigError as e:
            raise RefereeError(str(e)) from e

        self.model = model
        self.timeout = timeout if timeout is not None else config_timeout
        self.client = OpenRouterClient(api_key=api_key, timeout=self.timeout)

    def verify(
        self,
        critique: CritiqueResult,
        file_manifest: dict[str, int],
        read_fn: Callable[[str, int, int], str],
    ) -> RefereeVerdict:
        """Verify a critique using selective code access.

        Args:
            critique: The critic's output to verify.
            file_manifest: Mapping of file paths to line counts.
            read_fn: Callable(path, start_line, end_line) -> code string.
                     Lines are 1-indexed, inclusive on both ends.

        Returns:
            RefereeVerdict with confirmed/dismissed/adjusted findings.

        Raises:
            RefereeError: If verification fails.
        """
        if not critique.the_bad:
            return RefereeVerdict(
                confirmed=[],
                dismissed=[],
                adjusted=[],
                commentary="No findings to verify.",
                raw_response="",
            )

        critique_json = json.dumps({
            "the_good": critique.the_good,
            "the_questionable": critique.the_questionable,
            "the_bad": critique.the_bad,
            "verdict": critique.verdict,
            "score": critique.score,
            "hallucinated": critique.hallucinated,
        }, indent=2)

        manifest_text = "\n".join(
            f"  {path} ({lines} lines)" for path, lines in file_manifest.items()
        )

        messages: list[dict[str, str]] = [
            {"role": "system", "content": _REFEREE_SYSTEM_PROMPT},
            {"role": "user", "content": (
                f"## Critique to verify\n\n```json\n{critique_json}\n```\n\n"
                f"## File manifest\n\n{manifest_text}\n\n"
                "Review the findings. Request code regions if needed, "
                "or provide your verdict directly."
            )},
        ]

        last_response = ""
        for turn in range(self.MAX_TURNS):
            try:
                last_response = self.client.chat_completion(
                    model=self.model, messages=messages,
                )
            except OpenRouterError as e:
                raise RefereeError(f"Referee API call failed: {e}") from e

            code_requests = self._parse_code_requests(last_response)
            if not code_requests:
                # No more requests — this is the final response
                break

            # Fulfill code requests
            code_blocks: list[str] = []
            for path, start, end in code_requests:
                try:
                    content = read_fn(path, start, end)
                    code_blocks.append(
                        f"## {path}:{start}-{end}\n```\n{content}\n```"
                    )
                except Exception as e:
                    code_blocks.append(f"## {path}:{start}-{end}\nError: {e}")

            messages.append({"role": "assistant", "content": last_response})

            # On last turn, force a verdict instead of allowing more requests
            if turn == self.MAX_TURNS - 2:
                code_blocks.append(
                    "\n\nThis is the final round. No more code requests. "
                    "Produce your JSON verdict now based on what you've seen."
                )

            messages.append({"role": "user", "content": "\n\n".join(code_blocks)})

        return self._parse_verdict(last_response)

    def apply_to_critique(
        self,
        critique: CritiqueResult,
        verdict: RefereeVerdict,
    ) -> CritiqueResult:
        """Apply referee verdict to produce an adjusted CritiqueResult.

        Removes dismissed findings, replaces adjusted findings, keeps confirmed.
        Re-runs _validate_critique for score/hallucinated consistency.

        Args:
            critique: Original critic output.
            verdict: Referee's verification result.

        Returns:
            New CritiqueResult with referee adjustments applied.
        """
        # Match dismissed/adjusted items to originals by index.
        # The referee sees the_bad in order, so its outputs correspond
        # positionally. We match by checking if the original finding text
        # (stripped of severity tag) appears as a substring of the referee item.
        tag_re = re.compile(r"^\[(?:critical|real|nitpick|hypothetical)\]\s*")

        def _strip_tag(s: str) -> str:
            return tag_re.sub("", s).strip()

        def _match_original(referee_item: str) -> str | None:
            """Find the original the_bad item that this referee item refers to."""
            # Dismissed format: "[severity] original text — REASON"
            before_reason = referee_item.split(" — ")[0].strip() if " — " in referee_item else referee_item
            stripped = _strip_tag(before_reason)
            # Exact match on stripped text (most reliable)
            for orig in critique.the_bad:
                if _strip_tag(orig) == stripped:
                    return orig
            # Substring containment (referee may have truncated)
            for orig in critique.the_bad:
                orig_stripped = _strip_tag(orig)
                if len(stripped) >= 20 and stripped in orig_stripped:
                    return orig
                if len(orig_stripped) >= 20 and orig_stripped in stripped:
                    return orig
            return None

        dismissed_originals: set[str] = set()
        for item in verdict.dismissed:
            orig = _match_original(item)
            if orig:
                dismissed_originals.add(orig)

        adjusted_map: dict[str, str] = {}
        for adj in verdict.adjusted:
            orig = _match_original(adj)
            if orig and orig not in adjusted_map:
                adjusted_map[orig] = adj

        new_bad: list[str] = []
        for item in critique.the_bad:
            if item in dismissed_originals:
                continue
            if item in adjusted_map:
                new_bad.append(adjusted_map[item])
            else:
                new_bad.append(item)

        result = CritiqueResult(
            the_good=critique.the_good,
            the_questionable=critique.the_questionable,
            the_bad=new_bad,
            verdict=critique.verdict,
            score=critique.score,
            hallucinated=critique.hallucinated,
            raw_response=critique.raw_response,
        )
        return ParanoiaAgent._validate_critique(result)

    @staticmethod
    def _parse_code_requests(response: str) -> list[tuple[str, int, int]]:
        """Parse REQUEST_CODE blocks from referee response.

        Expected format::

            ```request
            file: path/to/file.py
            lines: 42-67
            ```

        Returns:
            List of (path, start_line, end_line) tuples.
        """
        requests: list[tuple[str, int, int]] = []
        pattern = re.compile(
            r"```request\s*\n"
            r"file:\s*(.+?)\s*\n"
            r"lines:\s*(\d+)\s*-\s*(\d+)\s*\n"
            r"```",
            re.MULTILINE,
        )
        for match in pattern.finditer(response):
            path = match.group(1).strip()
            start = int(match.group(2))
            end = int(match.group(3))
            requests.append((path, start, end))
        return requests

    @staticmethod
    def _parse_verdict(response: str) -> RefereeVerdict:
        """Parse referee verdict from JSON response.

        Raises:
            RefereeError: If response is not valid JSON or missing fields.
        """
        # Extract JSON from markdown fence — require it or a bare JSON object
        fence_match = re.search(r"```json\s*\n(.*?)\n```", response, re.DOTALL)
        if fence_match:
            text = fence_match.group(1)
        elif response.strip().startswith("{"):
            text = response.strip()
        else:
            raise RefereeError(
                "Referee response contains no JSON fence and doesn't start with '{'. "
                f"Got: {response[:200]}"
            )

        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise RefereeError(
                f"Referee response is not valid JSON: {e}"
            ) from e

        def as_list(val: object) -> list[str]:
            if val is None:
                return []
            if isinstance(val, list):
                return [str(x) for x in val]
            return [str(val)]

        return RefereeVerdict(
            confirmed=as_list(data.get("confirmed")),
            dismissed=as_list(data.get("dismissed")),
            adjusted=as_list(data.get("adjusted")),
            commentary=str(data.get("commentary", "")),
            raw_response=response,
        )
