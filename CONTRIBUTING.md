# Contributing to jsonl-doctor

Thanks for your interest in improving jsonl-doctor! Contributions of
all kinds are welcome: bug reports, feature ideas, documentation and
code.

## Getting started

You only need Python 3.9 or newer — the project has **no third-party
dependencies**, so there is nothing to install:

```bash
git clone https://github.com/jsonl-doctor/jsonl-doctor.git
cd jsonl-doctor
./jsonl-doctor --help
```

## Running the tests

The test suite uses the standard-library `unittest` framework:

```bash
python3 -m unittest discover -s tests -v
```

All tests must pass before a change is submitted. New behaviour should
come with new tests; bug fixes should come with a regression test that
fails without the fix.

## Code style

- Follow [PEP 8](https://peps.python.org/pep-0008/); the project uses
  4-space indentation and keeps lines reasonably short.
- Public modules and functions carry docstrings, and function
  signatures use type annotations.
- Standard library only: please do not add third-party dependencies.
  Keeping the install footprint at zero is a design goal.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/) style:

```
feat: add --max-errors option to check
fix: count blank lines in report totals
docs: clarify SimHash threshold semantics
test: cover schema inference for mixed numeric types
```

Keep the subject line imperative and under roughly 72 characters, and
explain the *why* in the body when it is not obvious.

## Pull requests

1. Fork the repository and create a topic branch.
2. Make your change, add or update tests, and update `CHANGELOG.md`
   under an "Unreleased" heading.
3. Make sure `python3 -m unittest discover -s tests -v` is green.
4. Open the pull request with a short description of the problem and
   how your change addresses it.

## Reporting bugs

Open an issue with the command you ran, a minimal sample file that
reproduces the problem (a few lines are enough), the output you got,
and the output you expected.
