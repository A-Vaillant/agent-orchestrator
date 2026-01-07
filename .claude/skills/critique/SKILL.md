---
name: critique
description: Run the Paranoia Agent (Gemini) as an adversarial code reviewer. Invoked via /critique.
allowed-tools: Bash(uv run python -m vdd.critique_runner:*), Read, Glob
user-invocable: true
---

# /critique - Paranoia Agent Code Review

Submit code to the Paranoia Agent for adversarial review.

## Usage

```
/critique <file_path>           # Review a specific file
/critique <file1> <file2> ...   # Review multiple files together
/critique --diff [context]      # Review current git diff
/critique --design <file_path>  # Review a design document
```

## Process

1. Run the Paranoia Agent on the target
2. Present critique with score (1-10) and hallucination status
3. Ask user: address concerns or accept iteration?
4. If addressing: refine code, re-run critique
5. If satisfied: close issue, move to next

## Exit Condition

Loop terminates when:
- Score >= 8/10 AND hallucinated: true, OR
- User explicitly approves

## Commands

```bash
# Single file
uv run python -m vdd.critique_runner file <path> [-c "context"]

# Multiple files (combined review)
uv run python -m vdd.critique_runner files <path1> <path2> ... [-c "context"]

# Git diff
uv run python -m vdd.critique_runner diff [-c "context"] [--staged]

# Design document
uv run python -m vdd.critique_runner design <path> [-r "requirements"]
```

## Result Interpretation

- **the_good**: Competent aspects (brief)
- **the_questionable**: Works but sighs-worthy
- **the_bad**: Actual problems to fix
- **score**: 1-10 quality rating
- **hallucinated**: True if PA is inventing problems (Zero-Slop achieved)
