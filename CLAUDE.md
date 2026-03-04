# VDD - Verification-Driven Development

This project implements Verification-Driven Development via Iterative Adversarial Refinement.

## The Process

You (Claude) are the **Builder**. Your code is reviewed by the **Paranoia Agent**, a hyper-critical adversarial reviewer via OpenRouter. The loop continues until the Paranoia Agent's critiques become hallucinated - meaning it's forced to invent problems because the code is robust.

### Workflow

1. **Decomposition**: Break features into atomic issues via chainlink
2. **Implementation**: Build with test coverage
3. **Adversarial Review**: Submit to Paranoia Agent via `vdd-critique`
4. **Refinement**: Address legitimate concerns, ignore hallucinated ones
5. **Repeat** until Zero-Slop status achieved

### Invoking the Paranoia Agent

```bash
# Single file or directory
vdd-critique path/to/file.py
vdd-critique tests/

# Multiple files/directories
vdd-critique src/module_a.py src/module_b.py tests/

# Git diff (unstaged or staged)
vdd-critique --diff
vdd-critique --diff --staged

# Design document
vdd-critique --design docs/architecture.md [-r "requirements"]

# With additional context
vdd-critique src/foo.py -c "Implements X per spec Y"

# Save output to file
vdd-critique src/foo.py -o reviews/foo.review.md

# Override model
vdd-critique src/foo.py --model anthropic/claude-sonnet-4-6
```

#### Programmatic API

```python
from pathlib import Path
import subprocess
from src.vdd import ParanoiaAgent, ParanoiaAgentError

agent = ParanoiaAgent()

# Review code
try:
    code_path = Path('path/to/file.py')
    result = agent.critique(
        code_path.read_text(),
        file_path=str(code_path),
        context='Optional context'
    )
    print(result.raw_response)
    print(f'Score: {result.score}/10')
    print(f'Hallucinated: {result.hallucinated}')
except FileNotFoundError as e:
    print(f"Error: {e}")
except ParanoiaAgentError as e:
    print(f"Critique failed: {e}")

# Review a diff
proc = subprocess.run(['git', 'diff'], capture_output=True, text=True)
if proc.returncode == 0 and proc.stdout.strip():
    result = agent.critique_diff(proc.stdout, context='Description of changes')
else:
    print("No diff available or git command failed")

# Review a design
design_path = Path('docs/architecture.md')
if design_path.exists():
    result = agent.critique_design(
        design_path.read_text(),
        requirements='Original requirements'
    )
```

### Using Chainlink

```bash
# Start a session
# NOTE: Do this before starting any work!
chainlink session start

# Create issues from decomposition
chainlink create "Feature: X" -p high
chainlink subissue 1 "Implement Y component"
chainlink subissue 1 "Add Z validation"

# Track current work
chainlink session work <id>

# After completing
chainlink close <id>
chainlink session end --notes "Context for next session"
```

### The Semi-Auto Loop

When working on an issue:

1. **Implement** the solution
2. **Run** the Paranoia Agent on your changes
3. **Present** the critique to the user
4. **Ask** the user: "Should I address these concerns, or are we satisfied with this iteration?"
5. If addressing: refine and return to step 2
6. If satisfied: close the issue, move to next

### Exit Condition

The loop terminates when:
- Paranoia Agent score >= 8/10, AND
- `hallucinated: True` in the result, OR
- User explicitly approves

### Code Standards

- No stubs or placeholder logic
- Explicit error handling on all paths
- Immutable by default
- Early returns over nested conditionals
- Test coverage for non-trivial logic

## Project Structure

```
src/vdd/                    - VDD orchestration tools (v0.5.0)
  __init__.py               - Exports: ParanoiaAgent, ParanoiaAgentError, CritiqueResult
  paranoia_agent.py         - OpenRouter adversarial reviewer (385 lines)
                              Core classes: ParanoiaAgent, ParanoiaAgentError, CritiqueResult
                              SYSTEM_PROMPT defines severity taxonomy & scoring rubric
                              Methods: critique(), critique_diff(), critique_design()
                              JSON response parsing with markdown fence extraction
  critique_runner.py        - CLI entry point (459 lines)
                              Modes: run_code_review(), run_diff(), run_design()
                              Token budget management (_check_token_budget, _context_window_for_model)
                              Path expansion, test discovery (--with-tests)
                              Output: stdout or markdown file (-o)
  openrouter_client.py      - httpx-based OpenRouter API client (193 lines)
                              chat_completion() with timeout, error handling
                              Context manager support
  config.py                 - Config loading (113 lines)
                              API key: OPENROUTER_API_KEY env > ~/.config/vdd/config.toml
                              Settings: default_model, timeout (validates sk-or- prefix)
tests/
  test_critique_runner.py   - CLI tests (806 lines, ~80 test methods)
  test_paranoia_agent.py    - Agent tests (290 lines, parsing + integration)
chainlink/                  - Issue tracker (run `chainlink` commands)
codescanner/                - Security scanning tools
docs/
  vdd-overview.md           - VDD framework documentation
  vdd-method.md             - Method details
  sarcasmotron-prompt.md    - Adversary persona reference
```

## Dependencies

- Only external dep: `httpx>=0.27.0` (dev: `pytest>=8.0`)
- OpenRouter API key (`OPENROUTER_API_KEY` or `~/.config/vdd/config.toml`, must start with `sk-or-`)
- `chainlink` binary in PATH
- Python 3.11+ with uv
- Entry point: `vdd-critique = "vdd.critique_runner:main"`

## Key Design Patterns

- Severity taxonomy: [critical], [real], [nitpick], [hypothetical] — mandatory on every finding
- Forced JSON output from LLM with markdown fence extraction fallback
- Token budget enforcement per model (hard limit at 100%, interactive warning at 50%)
- Triple-backtick escaping via zero-width space to prevent prompt injection
- Exit condition: score >= 8 AND hallucinated: true = Zero-Slop
