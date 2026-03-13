# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

## [Unreleased]

### Added

### Fixed

### Changed
- Mark integration tests, add .gitignore entries, fix rglob filter, convergence tests, verify vdd-orchestrate (#53)
- Improve ParanoiaAgent test coverage (#10)
- Prevent API key leakage in OpenRouterClient repr/serialization (#41)
- Add subprocess timeout to git calls and encoding to read_text (#40)
- Make CritiqueResult frozen and guard post-close client usage (#39)
- Add type validation for LLM response fields in CritiqueResult parsing (#38)
- Fix zero-width space contamination in paranoia_agent.py (#37)
- Create README.md. (#32)
- Apply VDD to this project. (#2)
- Integrate codescanner into VDD workflow (#8)
- Experiment with a Pro version of Gemini over Flash. (#34)
- Improve Paranoia Agent critique calibration — too cautious, never reaches 8/10 (#52)
- Address real PA critique gaps (second pass, score 7/10) (#47)
- Add test for zero/negative token counts in _check_token_budget (#51)
- Add tests for output file writing (#50)
- Add test: --staged with no staged changes returns error (#49)
- Verify each error message in test_multiple_errors_accumulate (#48)
- Fix test gaps from Paranoia Agent critique (score 7/10) (#42)
- Verify ParanoiaAgent not instantiated in hard-limit abort test (#46)
- Add test for empty file content (zero-byte token budget edge case) (#45)
- Add assertion on error message content in test_warn_threshold_eof_aborts (#44)
- Fix inconsistent empty-input error messages (no files specified vs no files to review) (#43)
