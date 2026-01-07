"""CLI for VDD tools."""

import argparse
import subprocess
import sys
from pathlib import Path

from .paranoia_agent import ParanoiaAgent


def critique_file(args: argparse.Namespace) -> int:
    """Review a file."""
    path = Path(args.file)
    if not path.exists():
        print(f"Error: {path} does not exist", file=sys.stderr)
        return 1

    code = path.read_text()
    agent = ParanoiaAgent(model=args.model)

    print(f"Submitting {path} to Paranoia Agent...\n")
    result = agent.critique(code, context=args.context, file_path=str(path))

    print(result.raw_response)
    print(f"\n{'='*60}")
    print(f"Score: {result.score}/10")
    print(f"Hallucinated: {result.hallucinated}")

    if result.hallucinated:
        print("\n✓ Zero-Slop status achieved - critiques are hallucinated")

    return 0


def critique_diff(args: argparse.Namespace) -> int:
    """Review staged/unstaged changes."""
    if args.staged:
        diff_cmd = ["git", "diff", "--staged"]
    else:
        diff_cmd = ["git", "diff"]

    result = subprocess.run(diff_cmd, capture_output=True, text=True)
    diff = result.stdout

    if not diff.strip():
        print("No changes to review", file=sys.stderr)
        return 1

    agent = ParanoiaAgent(model=args.model)

    print("Submitting diff to Paranoia Agent...\n")
    result = agent.critique_diff(diff, context=args.context)

    print(result.raw_response)
    print(f"\n{'='*60}")
    print(f"Score: {result.score}/10")
    print(f"Hallucinated: {result.hallucinated}")

    return 0


def critique_design(args: argparse.Namespace) -> int:
    """Review a design document."""
    path = Path(args.file)
    if not path.exists():
        print(f"Error: {path} does not exist", file=sys.stderr)
        return 1

    design = path.read_text()
    agent = ParanoiaAgent(model=args.model)

    print(f"Submitting {path} to Paranoia Agent for design review...\n")
    result = agent.critique_design(design, requirements=args.requirements)

    print(result.raw_response)
    print(f"\n{'='*60}")
    print(f"Score: {result.score}/10")

    return 0


def main() -> int:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="VDD - Verification-Driven Development tools",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--model",
        default="gemini-2.0-flash",
        help="Gemini model to use (default: gemini-2.0-flash)",
    )

    subparsers = parser.add_subparsers(dest="command", help="Commands")

    # critique file
    file_parser = subparsers.add_parser("file", help="Review a file")
    file_parser.add_argument("file", help="File to review")
    file_parser.add_argument("-c", "--context", help="Additional context")
    file_parser.set_defaults(func=critique_file)

    # critique diff
    diff_parser = subparsers.add_parser("diff", help="Review git diff")
    diff_parser.add_argument("-c", "--context", help="Description of changes")
    diff_parser.add_argument("--staged", action="store_true", help="Review staged changes only")
    diff_parser.set_defaults(func=critique_diff)

    # critique design
    design_parser = subparsers.add_parser("design", help="Review a design document")
    design_parser.add_argument("file", help="Design document to review")
    design_parser.add_argument("-r", "--requirements", help="Original requirements")
    design_parser.set_defaults(func=critique_design)

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        return 0

    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
