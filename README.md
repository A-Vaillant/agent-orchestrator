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

# Pick a model by weight instead of by name
vdd-critique src/foo.py --weight quality   # best model in the registry
vdd-critique src/foo.py --weight cost      # cheapest (needs pricing in config)

# Run a referee to verify the critic's findings
vdd-critique src/foo.py --referee
vdd-critique src/foo.py --referee --referee-model anthropic/claude-sonnet-4-6
```

Token budget is enforced per-model: warns interactively at 50% of the model's context window, hard-aborts at 100%.

## Model registry

Instead of picking a model by name every time, you can ask for one by priority:

- `--weight quality` — picks the highest-quality model in the registry (tier 1, fastest latency as tiebreaker)
- `--weight cost` — picks the cheapest model (requires pricing data)

`--model` always wins over `--weight`.

The registry ships with 14 builtin models (Gemini, Claude, OpenAI) but no pricing data. To add pricing or custom models, create `~/.config/vdd/models.toml`:

```toml
# Override an existing model (adds pricing, keeps other fields)
[models."google/gemini-2.0-flash"]
cost_input = 0.15
cost_output = 0.60

# Add a new model
[models."custom/my-fine-tune"]
context_window = 32000
quality_tier = 2
latency_class = "fast"
cost_input = 0.50
cost_output = 1.50
```

Quality tiers: 1 = best, 2 = good, 3 = fast. Latency classes: `"fast"`, `"medium"`, `"slow"`.

## Referee

The referee is a second model that double-checks the critic's work. It never sees the full source code — it gets the critique and a file manifest (paths + line counts), then requests specific code regions to verify findings. This is a simplified version of the [RLM pattern](https://arxiv.org/abs/2512.24601): data stays external, the model pulls in only what it needs.

The flow:
1. Critic reviews your code, produces findings
2. Referee sees findings + file manifest, requests code regions it wants to inspect
3. Referee confirms, dismisses, or adjusts each finding
4. Dismissed findings are removed, adjusted findings get new severity tags
5. Severity validation re-runs on the modified result

Use `--referee` to enable with the default referee model (`anthropic/claude-sonnet-4-6`, or set `referee_model` in config). Use `--referee-model` to specify a different one.

Both flags are optional — if you don't use them, nothing changes.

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
referee_model = "anthropic/claude-sonnet-4-6"  # optional
timeout = 120
```

Any model on OpenRouter works. Context window limits are known for Gemini, Claude, and OpenAI families; unknown models fall back to a conservative 100k token limit. See [Model registry](#model-registry) for per-model pricing and custom models.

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
- **Optional referee** — pass `referee=Referee(model="...")` to verify findings before routing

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
  model_registry.py      — model metadata, weight-based selection, TOML overlay
  referee.py             — referee verification with RLM-style selective code access
  telemetry.py           — SQLite-backed critique telemetry (scores, tokens, timings)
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
tests/                   — pytest suite (240 tests)
```

## Running tests

```bash
uv run pytest
```

## Credit

The VDD methodology — adversarial refinement loop, Zero-Slop termination condition, anti-slop bias, forced negativity via fresh context windows — was designed by **[doll](https://dollspace.gay)**. This is an implementation of that framework.
