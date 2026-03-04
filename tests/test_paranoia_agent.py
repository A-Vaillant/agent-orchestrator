"""Tests for the Paranoia Agent."""

import subprocess
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from src.vdd import ParanoiaAgent
from src.vdd.paranoia_agent import ParanoiaAgentError


class TestParanoiaAgentIntegration:
    """Integration tests that call the real Gemini CLI."""

    @pytest.fixture
    def agent(self) -> ParanoiaAgent:
        return ParanoiaAgent()

    def test_critique_self(self, agent: ParanoiaAgent) -> None:
        """Run the Paranoia Agent on its own source code."""
        source_path = Path("src/vdd/paranoia_agent.py")
        code = source_path.read_text()

        result = agent.critique(
            code,
            file_path=str(source_path),
            context="Adversarial code reviewer module for VDD",
        )

        assert result.raw_response, "Should have a response"
        assert 1 <= result.score <= 10, f"Score {result.score} out of range"
        assert isinstance(result.the_good, list)
        assert isinstance(result.the_bad, list)

    def test_critique_simple_code(self, agent: ParanoiaAgent) -> None:
        """Test with a simple code snippet."""
        code = '''
def add(a, b):
    return a + b
'''
        result = agent.critique(code, context="Simple addition function")

        assert result.raw_response
        assert 1 <= result.score <= 10


class TestParanoiaAgentParsing:
    """Unit tests for response parsing (JSON only)."""

    def test_parse_json_response(self) -> None:
        agent = ParanoiaAgent()
        response = '''```json
{
  "the_good": ["Clean code structure", "Good error handling"],
  "the_questionable": ["Could use more comments"],
  "the_bad": ["No tests"],
  "verdict": "Fix it - add tests",
  "score": 5,
  "hallucinated": false
}
```'''
        result = agent._parse_response(response)

        assert result.the_good == ["Clean code structure", "Good error handling"]
        assert result.the_questionable == ["Could use more comments"]
        assert result.the_bad == ["No tests"]
        assert result.verdict == "Fix it - add tests"
        assert result.score == 5
        assert not result.hallucinated

    def test_parse_json_hallucinated(self) -> None:
        agent = ParanoiaAgent()
        response = '''```json
{
  "the_good": ["Everything looks solid"],
  "the_questionable": [],
  "the_bad": [],
  "verdict": "Ship it",
  "score": 9,
  "hallucinated": true
}
```'''
        result = agent._parse_response(response)

        assert result.score == 9
        assert result.hallucinated
        assert result.the_bad == []

    def test_parse_direct_json_no_fences(self) -> None:
        agent = ParanoiaAgent()
        response = '''{
  "the_good": ["Direct JSON"],
  "the_questionable": [],
  "the_bad": [],
  "verdict": "Ship it",
  "score": 8,
  "hallucinated": false
}'''
        result = agent._parse_response(response)

        assert result.the_good == ["Direct JSON"]
        # Empty the_bad → validation forces score >= 9 and hallucinated=True
        assert result.score >= 9
        assert result.hallucinated is True

    def test_parse_malformed_json_raises_error(self) -> None:
        agent = ParanoiaAgent()
        response = '''```json
{
  "the_good": ["Trailing comma issue"],
}
```'''
        with pytest.raises(ParanoiaAgentError) as exc_info:
            agent._parse_response(response)

        assert "failed to parse" in str(exc_info.value)

    def test_parse_non_json_raises_error(self) -> None:
        agent = ParanoiaAgent()
        response = "This is just plain text, not JSON at all."

        with pytest.raises(ParanoiaAgentError) as exc_info:
            agent._parse_response(response)

        assert "not valid JSON" in str(exc_info.value)


class TestCallGeminiFailureModes:
    """Unit tests for _call_gemini failure handling (mocked subprocess)."""

    def test_file_not_found_raises_paranoia_error(self) -> None:
        agent = ParanoiaAgent()
        with patch("src.vdd.paranoia_agent.subprocess.run") as mock_run:
            mock_run.side_effect = FileNotFoundError("gemini not found")

            with pytest.raises(ParanoiaAgentError) as exc_info:
                agent._call_gemini("test prompt")

            assert "not found in PATH" in str(exc_info.value)

    def test_timeout_raises_paranoia_error(self) -> None:
        agent = ParanoiaAgent()
        with patch("src.vdd.paranoia_agent.subprocess.run") as mock_run:
            mock_run.side_effect = subprocess.TimeoutExpired(cmd="gemini", timeout=120)

            with pytest.raises(ParanoiaAgentError) as exc_info:
                agent._call_gemini("test prompt")

            assert "timed out" in str(exc_info.value)

    def test_nonzero_exit_raises_paranoia_error(self) -> None:
        agent = ParanoiaAgent()
        with patch("src.vdd.paranoia_agent.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=1,
                stdout="",
                stderr="API error: rate limited",
            )

            with pytest.raises(ParanoiaAgentError) as exc_info:
                agent._call_gemini("test prompt")

            assert "CLI call failed" in str(exc_info.value)
            assert exc_info.value.exit_code == 1

    def test_successful_call_returns_response(self) -> None:
        agent = ParanoiaAgent()
        with patch("src.vdd.paranoia_agent.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout='{"response": "test response content"}',
                stderr="",
            )

            result = agent._call_gemini("test prompt")

            assert result == "test response content"

    def test_non_json_cli_output_raises_error(self) -> None:
        agent = ParanoiaAgent()
        with patch("src.vdd.paranoia_agent.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout="raw text response",
                stderr="",
            )

            with pytest.raises(ParanoiaAgentError) as exc_info:
                agent._call_gemini("test prompt")

            assert "not valid JSON" in str(exc_info.value)

    def test_missing_response_key_raises_error(self) -> None:
        agent = ParanoiaAgent()
        with patch("src.vdd.paranoia_agent.subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(
                returncode=0,
                stdout='{"content": "wrong schema"}',
                stderr="",
            )

            with pytest.raises(ParanoiaAgentError) as exc_info:
                agent._call_gemini("test prompt")

            assert "missing 'response' key" in str(exc_info.value)


class TestCritiqueDiff:
    """Unit tests for critique_diff method (mocked _call_gemini)."""

    def test_critique_diff_builds_correct_prompt(self) -> None:
        agent = ParanoiaAgent()
        mock_response = '''```json
{
  "the_good": ["Clean diff"],
  "the_questionable": [],
  "the_bad": [],
  "verdict": "Ship it",
  "score": 8,
  "hallucinated": false
}
```'''
        with patch.object(agent, "_call_gemini", return_value=mock_response) as mock_call:
            result = agent.critique_diff("+ added line\n- removed line")

            mock_call.assert_called_once()
            prompt = mock_call.call_args[0][0]
            assert "```diff" in prompt
            assert "+ added line" in prompt
            assert "- removed line" in prompt

    def test_critique_diff_with_context(self) -> None:
        agent = ParanoiaAgent()
        mock_response = '''```json
{
  "the_good": [],
  "the_questionable": [],
  "the_bad": [],
  "verdict": "Fix it",
  "score": 5,
  "hallucinated": false
}
```'''
        with patch.object(agent, "_call_gemini", return_value=mock_response) as mock_call:
            agent.critique_diff("diff content", context="Refactoring auth module")

            prompt = mock_call.call_args[0][0]
            assert "Refactoring auth module" in prompt


class TestValidateCritique:
    """Tests for _validate_critique severity post-validation."""

    def _make_result(self, the_bad, score, hallucinated):
        from src.vdd.paranoia_agent import CritiqueResult
        return CritiqueResult(
            the_good=["ok"],
            the_questionable=[],
            the_bad=the_bad,
            verdict="test",
            score=score,
            hallucinated=hallucinated,
            raw_response="raw",
        )

    def test_empty_bad_forces_hallucinated_and_floor_9(self):
        agent = ParanoiaAgent()
        result = agent._validate_critique(
            self._make_result([], 5, False)
        )
        assert result.hallucinated is True
        assert result.score >= 9

    def test_all_nitpick_forces_hallucinated_and_floor_8(self):
        agent = ParanoiaAgent()
        result = agent._validate_critique(
            self._make_result(
                ["[nitpick] minor style", "[hypothetical] exotic edge case"],
                6, False,
            )
        )
        assert result.hallucinated is True
        assert result.score >= 8

    def test_real_finding_forces_not_hallucinated(self):
        agent = ParanoiaAgent()
        result = agent._validate_critique(
            self._make_result(
                ["[real] missing validation", "[nitpick] naming"],
                9, True,
            )
        )
        assert result.hallucinated is False
        assert result.score <= 7

    def test_critical_finding_caps_score_at_6(self):
        agent = ParanoiaAgent()
        result = agent._validate_critique(
            self._make_result(
                ["[critical] SQL injection"],
                8, True,
            )
        )
        assert result.hallucinated is False
        assert result.score <= 6

    def test_consistent_result_unchanged(self):
        """A result that's already consistent should not be altered."""
        agent = ParanoiaAgent()
        result = agent._validate_critique(
            self._make_result(
                ["[real] logic error"],
                6, False,
            )
        )
        assert result.hallucinated is False
        assert result.score == 6

    def test_nitpick_only_already_high_score_stays(self):
        agent = ParanoiaAgent()
        result = agent._validate_critique(
            self._make_result(
                ["[nitpick] could rename var"],
                9, True,
            )
        )
        assert result.hallucinated is True
        assert result.score == 9

    def test_validation_integrated_in_parse(self):
        """_parse_response should apply validation automatically."""
        agent = ParanoiaAgent()
        response = '''{
  "the_good": ["ok"],
  "the_questionable": [],
  "the_bad": ["[nitpick] minor thing"],
  "verdict": "Fix it",
  "score": 5,
  "hallucinated": false
}'''
        result = agent._parse_response(response)
        assert result.hallucinated is True
        assert result.score >= 8


class TestCritiqueDesign:
    """Unit tests for critique_design method (mocked _call_gemini)."""

    def test_critique_design_builds_correct_prompt(self) -> None:
        agent = ParanoiaAgent()
        mock_response = '''```json
{
  "the_good": ["Clear architecture"],
  "the_questionable": [],
  "the_bad": [],
  "verdict": "Ship it",
  "score": 7,
  "hallucinated": false
}
```'''
        with patch.object(agent, "_call_gemini", return_value=mock_response) as mock_call:
            result = agent.critique_design("# Design Doc\n\nArchitecture overview...")

            mock_call.assert_called_once()
            prompt = mock_call.call_args[0][0]
            assert "# Design Doc" in prompt
            assert "Architecture overview" in prompt

    def test_critique_design_with_requirements(self) -> None:
        agent = ParanoiaAgent()
        mock_response = '''```json
{
  "the_good": [],
  "the_questionable": [],
  "the_bad": [],
  "verdict": "Fix it",
  "score": 4,
  "hallucinated": false
}
```'''
        with patch.object(agent, "_call_gemini", return_value=mock_response) as mock_call:
            agent.critique_design("design content", requirements="Must support 10k RPS")

            prompt = mock_call.call_args[0][0]
            assert "Must support 10k RPS" in prompt
