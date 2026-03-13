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

# Pick model by weight (quality or cost)
vdd-critique src/foo.py --weight quality

# Add referee verification (second model double-checks findings)
vdd-critique src/foo.py --referee
vdd-critique src/foo.py --referee --referee-model anthropic/claude-sonnet-4-6
```

#### Programmatic API

```python
from pathlib import Path
import subprocess
from vdd import ParanoiaAgent, ParanoiaAgentError

agent = ParanoiaAgent()

# Review code
try:
    code_path = Path('path/to/file.py')
    result = agent.critique(
        code_path.read_text(),
        file_path=str(code_path),
        context='Optional context'
    )
    print(f'Score: {result.score}/10')
    print(f'Hallucinated: {result.hallucinated}')
    for item in result.the_bad:
        print(f'  - {item}')
except ParanoiaAgentError as e:
    print(f"Critique failed: {e}")

# Review a diff
proc = subprocess.run(['git', 'diff'], capture_output=True, text=True)
if proc.returncode == 0 and proc.stdout.strip():
    result = agent.critique_diff(proc.stdout, context='Description of changes')

# Review a design
design_path = Path('docs/architecture.md')
if design_path.exists():
    result = agent.critique_design(
        design_path.read_text(),
        requirements='Original requirements'
    )
```

#### Adding a referee

The referee is opt-in. Bolt it onto any critique call — it takes the result, asks a second model to verify findings, and returns a corrected result:

```python
from pathlib import Path
from vdd import ParanoiaAgent, Referee

agent = ParanoiaAgent()
paths = [Path('src/foo.py'), Path('src/bar.py')]

# 1. Run the critique as normal
combined = "\n\n".join(f"# {p}\n{p.read_text()}" for p in paths)
result = agent.critique(combined, context='Auth module')

# 2. If there are findings, let the referee verify them
if result.the_bad:
    referee = Referee(model='anthropic/claude-sonnet-4-6')

    # Build file manifest (path -> line count)
    manifest = {str(p): len(p.read_text().splitlines()) for p in paths}

    # read_fn: referee requests specific line ranges, you serve them
    def read_fn(path: str, start: int, end: int) -> str:
        lines = Path(path).read_text().splitlines()
        return '\n'.join(lines[max(0, start - 1):end])

    verdict = referee.verify(result, manifest, read_fn)
    result = referee.apply_to_critique(result, verdict)

    # verdict.dismissed  — findings the referee rejected
    # verdict.adjusted   — findings with changed severity
    # verdict.confirmed  — findings the referee agreed with

print(f'Final score: {result.score}/10')
```

The referee never sees full source — only the critique text, a file manifest, and whatever specific code regions it requests. If it doesn't need to see code (findings are obviously hallucinated), it returns a verdict immediately.

#### Model registry

```python
from vdd import ModelRegistry

registry = ModelRegistry()  # loads builtins + ~/.config/vdd/models.toml

# Pick a model by strategy
model_id = registry.select_by_weight('quality')  # best quality tier
model_id = registry.select_by_weight('cost')     # cheapest (needs pricing data)

# Look up metadata
entry = registry.get('google/gemini-2.0-flash')
if entry:
    print(f'{entry.model_id}: {entry.context_window} tokens, tier {entry.quality_tier}')

# Use with ParanoiaAgent
agent = ParanoiaAgent(model=registry.select_by_weight('quality'))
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
src/vdd/                    - VDD orchestration tools
  __init__.py               - Exports: ParanoiaAgent, Referee, ModelRegistry, CritiqueResult, etc.
  paranoia_agent.py         - Adversarial reviewer: critique(), critique_diff(), critique_design()
                              SYSTEM_PROMPT with severity taxonomy, scoring rubric, location metadata
                              _validate_critique() enforces score/tag consistency
  critique_runner.py        - CLI entry point (vdd-critique)
                              --weight, --referee, --referee-model, --with-tests
                              Token budget management via ModelRegistry
  model_registry.py         - ModelEntry metadata, weight-based selection (quality/cost)
                              14 builtin models, optional ~/.config/vdd/models.toml overlay
  referee.py                - Referee verification with RLM-style selective code access
                              Multi-turn: sees critique + manifest, requests code regions
                              apply_to_critique() removes/adjusts findings, re-validates
  telemetry.py              - SQLite-backed critique telemetry (scores, tokens, timings)
  openrouter_client.py      - httpx-based OpenRouter API client
  config.py                 - Config: API key, default_model, referee_model, timeout
  pipeline/                 - VSDD state machine (orchestrator, convergence, feedback)
  tracker/                  - Issue tracking (chainlink CLI, file-backed)
  builder/                  - Builder protocol + OpenRouter implementation
tests/                      - pytest suite (240 tests)
docs/                       - VDD methodology notes
```

## Dependencies

- External deps: `httpx>=0.27.0`, `click>=8.1` (dev: `pytest>=8.0`)
- OpenRouter API key (`OPENROUTER_API_KEY` or `~/.config/vdd/config.toml`, must start with `sk-or-`)
- `chainlink` binary in PATH
- Python 3.11+ with uv
- Entry points: `vdd-critique`, `vdd-orchestrate`

## Key Design Patterns

- Severity taxonomy: [critical], [real], [nitpick], [hypothetical] — mandatory on every finding
- Location metadata mandatory on findings: `[severity] description (file.py:42, in func_name)`
- Severity post-validation: _validate_critique() enforces score/tag consistency mechanically
- Forced JSON output from LLM with markdown fence extraction fallback
- Token budget enforcement per model via ModelRegistry (hard limit at 100%, interactive warning at 50%)
- Dynamic backtick fencing (CommonMark spec) to prevent prompt injection
- Model registry: weight-based selection (quality/cost), user TOML overlay for pricing
- Referee: multi-turn RLM-style verification — sees findings + manifest, requests code regions
- Exit condition: score >= 8 AND hallucinated: true = Zero-Slop
