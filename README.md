# paranoia-agent

An adversarial code reviewer. You write code, it finds problems — with escalating hostility until it's forced to invent them.

Built on the VDD (Verification-Driven Development via Iterative Adversarial Refinement) methodology: pair a builder with a hyper-critical adversary, loop until the adversary hallucinates. That's your exit condition.

## How it works

The Paranoia Agent is a prompt-engineered reviewer running via [OpenRouter](https://openrouter.ai), configurable to any model. It reviews code with deliberate harshness, structured into:

- **The Good** — competent aspects (kept brief)
- **The Questionable** — works, but
- **The Bad** — actual problems
- **Score** (1–10) and **Hallucinated** flag

The loop terminates when score ≥ 8 and `hallucinated: true` — meaning the agent was forced to invent issues because the code is genuinely solid. That's Zero-Slop status.

## Installation

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/yourusername/paranoia-agent
cd paranoia-agent
uv tool install .
```

Set your OpenRouter API key:

```bash
export OPENROUTER_API_KEY=sk-or-...
# or add to ~/.config/vdd/config.toml:
# [openrouter]
# api_key = "sk-or-..."
# default_model = "google/gemini-3.1-flash-lite-preview"
```

## Usage

```bash
# Review a file
vdd-critique src/foo.py

# Review a directory (recursively expands code files)
vdd-critique tests/

# Review multiple targets
vdd-critique src/module.py tests/

# Review your current diff
vdd-critique --diff
vdd-critique --diff --staged

# Review a design document
vdd-critique --design docs/architecture.md -r "must handle 10k rps"

# Additional context, output to file, model override
vdd-critique src/foo.py -c "implements auth per RFC 7519"
vdd-critique src/foo.py -o reviews/foo.review.md
vdd-critique src/foo.py --model anthropic/claude-sonnet-4-6
```

Token budget is enforced per-model: warns interactively at 50% of the model's context window, hard-aborts at 100%.

## The loop

```
implement → vdd-critique → address The Bad → repeat
                                    ↓
                          score ≥ 8 + hallucinated: true
                                    ↓
                              Zero-Slop ✓
```

## Configuration

`~/.config/vdd/config.toml`:

```toml
[openrouter]
api_key = "sk-or-..."
default_model = "google/gemini-3.1-flash-lite-preview"
timeout = 120
```

Any model on OpenRouter works. Context window limits are known for Gemini, Claude, and OpenAI families; unknown models fall back to a conservative 100k token limit.

## Pipeline orchestrator

For multi-phase adversarial refinement (spec → TDD → review → feedback loop):

```python
from vdd.pipeline.orchestrator import PipelineOrchestrator
from vdd.tracker.file_tracker import FileTracker

orch = PipelineOrchestrator(tracker=FileTracker(), workspace=".")
state = orch.create_pipeline("Auth module", description="OAuth2 flow")

instruction = orch.what_next(state)  # → "Draft a behavioral specification"
# ... produce artifacts ...
result = orch.submit(state, {"spec": "docs/spec.md"})
# ... loop until state.is_converged ...
```

The orchestrator drives a state machine: spec crystallization → test-first → adversarial refinement → feedback integration → convergence. It handles:

- **Severity post-validation** — corrects LLM score/hallucinated miscalibration against severity tags
- **Prior findings context** — injects addressed findings into prompts to prevent re-raising
- **Diff-aware review** — hashes artifacts, sends only changed files in subsequent rounds

## Severity taxonomy

Every finding in `the_bad` must be tagged:

| Tag | Meaning |
|-----|---------|
| `[critical]` | Bugs, data loss, security holes in normal use |
| `[real]` | Genuine design flaws a user could plausibly hit |
| `[nitpick]` | Style, minor inconsistency, marginal improvement |
| `[hypothetical]` | Exotic scenarios that don't apply to this code's context |

Score is mechanically validated against tags — models can't score 6 with only nitpicks.

## Project structure

```
src/vdd/
  paranoia_agent.py      — core reviewer, severity validation, structured output
  critique_runner.py     — CLI entry point (vdd-critique)
  openrouter_client.py   — HTTP client for OpenRouter API
  config.py              — config file + env var loading
  pipeline/
    orchestrator.py      — state machine, diff-aware review, prior findings
    models.py            — Phase, Finding, PipelineState with JSON serialization
    convergence.py       — convergence detection
    feedback.py          — finding classification and routing
  tracker/
    protocol.py          — tracker interface
    file_tracker.py      — JSON file-backed tracker
    chainlink.py         — chainlink CLI wrapper
docs/                    — VDD methodology notes
tests/                   — pytest suite (191 tests)
```

## Running tests

```bash
uv run pytest
```

## Credit

The VDD methodology — adversarial refinement loop, Zero-Slop termination condition, anti-slop bias, forced negativity via fresh context windows — was designed by **[doll](https://dollspace.gay)**. This is an implementation of that framework.
