"""jsonl-doctor: a data-quality checker for JSON Lines files.

Built for LLM data preparation pipelines, where a single malformed or
duplicated line can silently poison a training or evaluation set.
Only the Python standard library is used.
"""

__version__ = "0.2.0"
__all__ = ["__version__"]
