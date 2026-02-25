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
# default_model = "google/gemini-2.0-flash"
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
default_model = "google/gemini-2.0-flash"
timeout = 120
```

Any model on OpenRouter works. Context window limits are known for Gemini, Claude, and OpenAI families; unknown models fall back to a conservative 100k token limit.

## Project structure

```
src/vdd/
  paranoia_agent.py    — core reviewer, structured output parsing
  critique_runner.py   — CLI entry point (vdd-critique)
  openrouter_client.py — HTTP client for OpenRouter API
  config.py            — config file + env var loading
docs/                  — VDD methodology notes
tests/                 — pytest suite
```

## Running tests

```bash
uv run pytest
```

## Credit

The VDD methodology — adversarial refinement loop, Zero-Slop termination condition, anti-slop bias, forced negativity via fresh context windows — was designed by **[doll](https://dollspace.gay)**. This is an implementation of that framework.
