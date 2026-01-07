# Verification-Driven Development (VDD): Method Summary

**VDD** is a software engineering framework that combats code quality issues through adversarial collaboration. The methodology pairs a Builder AI with a critical Adversary AI in a structured feedback loop to identify and eliminate logic gaps.

## Key Components

The system uses three primary elements:
- **Builder** - responsible for architecture and implementation
- **Chainlink** - a hierarchical task tracker
- **Sarcasmotron** - a hyper-critical reviewer designed to detect flaws

## The Process

Work begins with decomposition into Epics, Issues, and atomic Sub-issues. The Builder then creates code with mandatory test coverage, followed by human verification. Next comes the adversarial phase—Sarcasmotron critiques the code with intentional harshness, using fresh context windows to maintain critical distance.

The Builder addresses legitimate concerns, refactors weak logic, and updates tests. As refinement progresses, formal verification tools like Kani integrate into CI/CD pipelines to mathematically guarantee correctness properties.

## Termination

The cycle concludes when adversarial critiques become hallucinated—when the code reaches such robustness that the Adversary "is forced to invent problems that do not exist." This "Zero-Slop" state signals completion.

The framework treats code generation as "a survival-of-the-fittest environment where only the most robust logic survives."
