"""Tests for the Referee model."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from vdd.paranoia_agent import CritiqueResult
from vdd.referee import Referee, RefereeError, RefereeVerdict


def _make_critique(**overrides) -> CritiqueResult:
    defaults = {
        "the_good": ["Clean structure"],
        "the_questionable": [],
        "the_bad": ["[real] missing input validation (foo.py:12, in parse)"],
        "verdict": "Fix it",
        "score": 6,
        "hallucinated": False,
        "raw_response": "raw",
    }
    defaults.update(overrides)
    return CritiqueResult(**defaults)


def _make_referee() -> Referee:
    with patch("vdd.referee.get_api_key", return_value="sk-or-test"):
        return Referee(model="test/model")


class TestParseCodeRequests:
    """Tests for _parse_code_requests static method."""

    def test_single_request(self) -> None:
        response = (
            "I need to see the validation logic.\n\n"
            "```request\n"
            "file: src/foo.py\n"
            "lines: 10-25\n"
            "```\n"
        )
        requests = Referee._parse_code_requests(response)
        assert requests == [("src/foo.py", 10, 25)]

    def test_multiple_requests(self) -> None:
        response = (
            "```request\n"
            "file: src/foo.py\n"
            "lines: 10-25\n"
            "```\n\n"
            "```request\n"
            "file: src/bar.py\n"
            "lines: 1-5\n"
            "```\n"
        )
        requests = Referee._parse_code_requests(response)
        assert len(requests) == 2
        assert requests[0] == ("src/foo.py", 10, 25)
        assert requests[1] == ("src/bar.py", 1, 5)

    def test_no_requests(self) -> None:
        response = '```json\n{"confirmed": [], "dismissed": [], "adjusted": [], "commentary": "ok"}\n```'
        assert Referee._parse_code_requests(response) == []

    def test_malformed_request_ignored(self) -> None:
        response = "```request\nfile: foo.py\n```"  # missing lines
        assert Referee._parse_code_requests(response) == []


class TestParseVerdict:
    """Tests for _parse_verdict static method."""

    def test_parse_fenced_json(self) -> None:
        response = '```json\n{"confirmed": ["[real] issue"], "dismissed": [], "adjusted": [], "commentary": "Looks legit"}\n```'
        verdict = Referee._parse_verdict(response)
        assert verdict.confirmed == ["[real] issue"]
        assert verdict.dismissed == []
        assert verdict.commentary == "Looks legit"
        assert verdict.raw_response == response

    def test_parse_bare_json(self) -> None:
        response = '{"confirmed": [], "dismissed": ["[nitpick] style — not a real issue"], "adjusted": [], "commentary": "Overblown"}'
        verdict = Referee._parse_verdict(response)
        assert len(verdict.dismissed) == 1

    def test_null_lists_default_to_empty(self) -> None:
        response = '{"confirmed": null, "dismissed": null, "adjusted": null, "commentary": "Empty"}'
        verdict = Referee._parse_verdict(response)
        assert verdict.confirmed == []
        assert verdict.dismissed == []
        assert verdict.adjusted == []

    def test_invalid_json_raises(self) -> None:
        with pytest.raises(RefereeError, match="no JSON fence"):
            Referee._parse_verdict("This is not JSON at all")


class TestVerify:
    """Tests for the verify multi-turn flow."""

    def test_empty_the_bad_skips_verification(self) -> None:
        referee = _make_referee()
        critique = _make_critique(the_bad=[])
        verdict = referee.verify(critique, {}, lambda p, s, e: "")
        assert verdict.commentary == "No findings to verify."

    def test_direct_verdict_no_code_request(self) -> None:
        referee = _make_referee()
        verdict_json = (
            '```json\n'
            '{"confirmed": ["[real] missing validation"], '
            '"dismissed": [], "adjusted": [], "commentary": "Agreed"}\n'
            '```'
        )
        referee.client.chat_completion = MagicMock(return_value=verdict_json)

        critique = _make_critique()
        manifest = {"src/foo.py": 100}
        verdict = referee.verify(critique, manifest, lambda p, s, e: "")

        assert verdict.confirmed == ["[real] missing validation"]
        referee.client.chat_completion.assert_called_once()

    def test_code_request_then_verdict(self) -> None:
        referee = _make_referee()

        # Turn 1: request code
        request_response = (
            "I need to verify the validation.\n\n"
            "```request\n"
            "file: src/foo.py\n"
            "lines: 10-20\n"
            "```\n"
        )
        # Turn 2: verdict
        verdict_response = (
            '```json\n'
            '{"confirmed": ["[real] missing input validation (foo.py:12, in parse)"], '
            '"dismissed": [], "adjusted": [], "commentary": "Confirmed after inspection"}\n'
            '```'
        )
        referee.client.chat_completion = MagicMock(
            side_effect=[request_response, verdict_response]
        )

        def read_fn(path: str, start: int, end: int) -> str:
            return "def parse(x):\n    return x  # no validation"

        critique = _make_critique()
        verdict = referee.verify(critique, {"src/foo.py": 100}, read_fn)

        assert verdict.confirmed == ["[real] missing input validation (foo.py:12, in parse)"]
        assert referee.client.chat_completion.call_count == 2

        # Verify the code was sent back in messages
        second_call = referee.client.chat_completion.call_args_list[1]
        messages = second_call.kwargs.get("messages") or second_call[1].get("messages")
        # Should have: system, user (critique), assistant (request), user (code)
        assert len(messages) == 4
        assert "src/foo.py:10-20" in messages[3]["content"]

    def test_caps_at_max_turns(self) -> None:
        referee = _make_referee()

        # Every response requests more code — should stop at MAX_TURNS
        request_response = (
            "```request\n"
            "file: src/foo.py\n"
            "lines: 1-10\n"
            "```\n"
        )
        referee.client.chat_completion = MagicMock(return_value=request_response)

        critique = _make_critique()
        # Should not raise, just parse the last response as a verdict
        # (which will fail — no JSON fence in a request-only response)
        with pytest.raises(RefereeError, match="no JSON fence"):
            referee.verify(critique, {"src/foo.py": 100}, lambda p, s, e: "code")

        assert referee.client.chat_completion.call_count == Referee.MAX_TURNS

    def test_api_error_raises_referee_error(self) -> None:
        referee = _make_referee()
        from vdd.openrouter_client import OpenRouterError
        referee.client.chat_completion = MagicMock(
            side_effect=OpenRouterError("timeout", status_code=504)
        )

        with pytest.raises(RefereeError, match="API call failed"):
            referee.verify(
                _make_critique(), {"src/foo.py": 100}, lambda p, s, e: ""
            )

    def test_read_fn_error_handled(self) -> None:
        referee = _make_referee()

        request_response = "```request\nfile: missing.py\nlines: 1-5\n```\n"
        verdict_response = '{"confirmed": [], "dismissed": ["[real] missing input validation (foo.py:12, in parse) — file not found"], "adjusted": [], "commentary": "Cant verify"}'
        referee.client.chat_completion = MagicMock(
            side_effect=[request_response, verdict_response]
        )

        def bad_read(path: str, start: int, end: int) -> str:
            raise FileNotFoundError(f"{path} not found")

        critique = _make_critique()
        verdict = referee.verify(critique, {"missing.py": 0}, bad_read)

        # Should have continued despite read error
        assert len(verdict.dismissed) == 1


class TestApplyToCritique:
    """Tests for apply_to_critique method."""

    def test_removes_dismissed(self) -> None:
        referee = _make_referee()
        critique = _make_critique(
            the_bad=[
                "[real] missing input validation (foo.py:12, in parse)",
                "[nitpick] could rename var (bar.py:5)",
            ],
            score=6,
            hallucinated=False,
        )
        verdict = RefereeVerdict(
            confirmed=["[real] missing input validation (foo.py:12, in parse)"],
            dismissed=["[nitpick] could rename var (bar.py:5) — trivial"],
            adjusted=[],
            commentary="One real issue remains",
            raw_response="raw",
        )

        result = referee.apply_to_critique(critique, verdict)
        assert len(result.the_bad) == 1
        assert "missing input validation" in result.the_bad[0]

    def test_adjusts_severity(self) -> None:
        referee = _make_referee()
        critique = _make_critique(
            the_bad=["[real] missing validation (foo.py:12, in parse)"],
            score=6,
            hallucinated=False,
        )
        verdict = RefereeVerdict(
            confirmed=[],
            dismissed=[],
            adjusted=["[nitpick] missing validation (foo.py:12, in parse)"],
            commentary="Downgraded to nitpick",
            raw_response="raw",
        )

        result = referee.apply_to_critique(critique, verdict)
        assert result.the_bad == ["[nitpick] missing validation (foo.py:12, in parse)"]
        # Validation should kick in: all nitpick → hallucinated=True, score>=8
        assert result.hallucinated is True
        assert result.score >= 8

    def test_all_dismissed_produces_clean_result(self) -> None:
        referee = _make_referee()
        critique = _make_critique(
            the_bad=["[real] fake issue (foo.py:1)"],
            score=6,
            hallucinated=False,
        )
        verdict = RefereeVerdict(
            confirmed=[],
            dismissed=["[real] fake issue (foo.py:1) — hallucinated"],
            adjusted=[],
            commentary="All findings dismissed",
            raw_response="raw",
        )

        result = referee.apply_to_critique(critique, verdict)
        assert result.the_bad == []
        # Empty the_bad → validation forces hallucinated=True, score>=9
        assert result.hallucinated is True
        assert result.score >= 9

    def test_confirmed_findings_preserved(self) -> None:
        referee = _make_referee()
        critique = _make_critique(
            the_bad=["[critical] SQL injection (db.py:42, in query)"],
            score=4,
            hallucinated=False,
        )
        verdict = RefereeVerdict(
            confirmed=["[critical] SQL injection (db.py:42, in query)"],
            dismissed=[],
            adjusted=[],
            commentary="Confirmed critical issue",
            raw_response="raw",
        )

        result = referee.apply_to_critique(critique, verdict)
        assert result.the_bad == ["[critical] SQL injection (db.py:42, in query)"]
        assert result.hallucinated is False
        assert result.score <= 6


class TestManifestFormat:
    """Tests for how file manifest is sent to the referee."""

    def test_manifest_in_prompt(self) -> None:
        referee = _make_referee()
        verdict_json = '{"confirmed": [], "dismissed": [], "adjusted": [], "commentary": "ok"}'
        referee.client.chat_completion = MagicMock(return_value=verdict_json)

        manifest = {"src/foo.py": 100, "src/bar.py": 42}
        referee.verify(_make_critique(), manifest, lambda p, s, e: "")

        call_kwargs = referee.client.chat_completion.call_args
        messages = call_kwargs.kwargs.get("messages") or call_kwargs[1].get("messages")
        user_msg = messages[1]["content"]
        assert "src/foo.py (100 lines)" in user_msg
        assert "src/bar.py (42 lines)" in user_msg


@pytest.mark.integration
class TestRefereeIntegration:
    """Integration tests that call the real OpenRouter API."""

    def test_referee_verifies_critique(self) -> None:
        """Run referee on a synthetic critique with real API."""
        from vdd.config import get_default_model
        model = get_default_model() or "google/gemini-2.0-flash"
        referee = Referee(model=model)

        critique = _make_critique(
            the_bad=[
                "[real] missing input validation (test.py:1, in add)",
                "[hypothetical] could crash on None input (test.py:1, in add)",
            ],
            score=5,
            hallucinated=False,
        )

        def read_fn(path: str, start: int, end: int) -> str:
            return "def add(a: int, b: int) -> int:\n    return a + b\n"

        verdict = referee.verify(
            critique,
            {"test.py": 2},
            read_fn,
        )

        assert isinstance(verdict, RefereeVerdict)
        assert verdict.raw_response
        total = len(verdict.confirmed) + len(verdict.dismissed) + len(verdict.adjusted)
        assert total > 0, "Referee should have categorized at least one finding"
