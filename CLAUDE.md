# VDD - Verification-Driven Development

This project implements Verification-Driven Development via Iterative Adversarial Refinement.

## The Process

You (Claude) are the **Builder**. Your code is reviewed by the **Paranoia Agent** (Gemini), a hyper-critical adversarial reviewer. The loop continues until the Paranoia Agent's critiques become hallucinated - meaning it's forced to invent problems because the code is robust.

### Workflow

1. **Decomposition**: Break features into atomic issues via chainlink
2. **Implementation**: Build with test coverage
3. **Adversarial Review**: Submit to Paranoia Agent via `uv run python -m vdd.critique`
4. **Refinement**: Address legitimate concerns, ignore hallucinated ones
5. **Repeat** until Zero-Slop status achieved

### Invoking the Paranoia Agent

```bash
# Review a file
uv run python -c "
from src.vdd import ParanoiaAgent
agent = ParanoiaAgent()
result = agent.critique(open('path/to/file.py').read(), file_path='path/to/file.py')
print(result.raw_response)
print(f'\nScore: {result.score}/10')
print(f'Hallucinated: {result.hallucinated}')
"

# Review a diff
uv run python -c "
from src.vdd import ParanoiaAgent
import subprocess
diff = subprocess.run(['git', 'diff'], capture_output=True, text=True).stdout
agent = ParanoiaAgent()
result = agent.critique_diff(diff, context='Description of changes')
print(result.raw_response)
"

# Review a design
uv run python -c "
from src.vdd import ParanoiaAgent
agent = ParanoiaAgent()
result = agent.critique_design('''
<design document here>
''', requirements='Original requirements')
print(result.raw_response)
"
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
src/vdd/           - VDD orchestration tools
  paranoia_agent.py - Gemini adversarial reviewer
chainlink/         - Issue tracker (run `chainlink` commands)
codescanner/       - Security scanning tools
docs/              - VDD methodology documentation
```

## Dependencies

- `gemini` CLI (OAuth authenticated)
- `chainlink` binary in PATH
- Python 3.11+ with uv
