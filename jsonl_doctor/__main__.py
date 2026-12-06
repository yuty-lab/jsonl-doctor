"""Package entry point so ``python -m jsonl_doctor`` works."""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
