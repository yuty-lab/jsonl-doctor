"""SimHash fingerprinting for near-duplicate detection.

Implements the classic 64-bit SimHash algorithm (Charikar, 2002):
each token of a document votes +weight / -weight on every bit of a
64-dimensional accumulator, depending on the corresponding bit of the
token's own hash.  The sign of each accumulator cell becomes one bit of
the final fingerprint.  Documents with similar token multisets produce
fingerprints with a small Hamming distance.

Tokenisation modes
------------------
``word``
    Lowercase alphanumeric word tokens.  Individual CJK characters are
    kept as single-character tokens so CJK text still fingerprints in
    this mode, just less accurately.
``char``
    Character bigrams over the whitespace-stripped text.  This is the
    mode that works for scripts without word boundaries (Chinese,
    Japanese, Korean).
``auto`` (default)
    ``char`` when CJK characters make up at least 30% of the text's
    alphanumeric characters, ``word`` otherwise.

Candidate generation (banding)
------------------------------
Comparing every pair of fingerprints is O(n^2).  Instead, the 64-bit
fingerprint is split into bands; two fingerprints can only reach a
given similarity threshold if they agree completely on at least one
band, provided the band count exceeds the maximum Hamming distance
the threshold allows.  :func:`candidate_pairs` picks the widest band
width that keeps that guarantee, so its output is always a superset
of the pairs a brute-force scan would accept — banding changes the
cost, never the result.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter

BITS = 64

_TOKEN_RE = re.compile(r"[a-z0-9]+")
# CJK ranges: Hiragana/Katakana, CJK ext. A, CJK unified, compatibility
# ideographs, Hangul syllables.
_CJK_RE = re.compile(
    r"[぀-ヿ㐀-䶿一-鿿豈-﫿가-힯]"
)
_ALNUM_RE = re.compile(r"[^\s\W_]", re.UNICODE)

#: CJK share of alphanumeric characters at which ``auto`` switches to
#: character-bigram tokenisation.
CJK_CHAR_THRESHOLD = 0.3


def _is_cjk(char: str) -> bool:
    return _CJK_RE.match(char) is not None


def cjk_ratio(text: str) -> float:
    """Share of CJK characters among *text*'s alphanumeric characters."""
    alnum = _ALNUM_RE.findall(text)
    if not alnum:
        return 0.0
    return sum(1 for ch in alnum if _is_cjk(ch)) / len(alnum)


def tokenize_word(text: str) -> list[str]:
    """Word tokens: lowercase alphanumeric runs plus single CJK chars."""
    lowered = text.lower()
    tokens = _TOKEN_RE.findall(lowered)
    tokens.extend(ch for ch in lowered if _is_cjk(ch))
    return tokens


def tokenize_char(text: str) -> list[str]:
    """Character-bigram tokens over the whitespace-stripped text."""
    squashed = re.sub(r"\s+", "", text.lower())
    if len(squashed) < 2:
        return [squashed] if squashed else []
    return [squashed[i:i + 2] for i in range(len(squashed) - 1)]


def detect_tokenize_mode(text: str) -> str:
    """Resolve ``auto`` for *text* to ``"word"`` or ``"char"``."""
    return "char" if cjk_ratio(text) >= CJK_CHAR_THRESHOLD else "word"


def tokenize(text: str, mode: str = "auto") -> list[str]:
    """Split *text* into tokens according to *mode*.

    *mode* is one of ``"auto"``, ``"word"`` or ``"char"``; see the
    module docstring.  Raises ``ValueError`` for unknown modes.
    """
    if mode == "auto":
        mode = detect_tokenize_mode(text)
    if mode == "word":
        return tokenize_word(text)
    if mode == "char":
        return tokenize_char(text)
    raise ValueError(f"unknown tokenize mode: {mode!r}")


def _token_hash(token: str) -> int:
    """Return a stable 64-bit hash for *token* (first 8 bytes of MD5)."""
    digest = hashlib.md5(token.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def simhash(text: str, tokenize_mode: str = "auto") -> int:
    """Compute the 64-bit SimHash fingerprint of *text*.

    Token frequencies act as weights, so repeated terms influence the
    fingerprint more than one-off terms.  *tokenize_mode* is one of
    ``"auto"``, ``"word"`` or ``"char"`` (see :func:`tokenize`).
    """
    weights = [0] * BITS
    for token, count in Counter(tokenize(text, tokenize_mode)).items():
        hashed = _token_hash(token)
        for bit in range(BITS):
            if hashed >> bit & 1:
                weights[bit] += count
            else:
                weights[bit] -= count
    fingerprint = 0
    for bit in range(BITS):
        if weights[bit] > 0:
            fingerprint |= 1 << bit
    return fingerprint


def hamming_distance(left: int, right: int) -> int:
    """Number of differing bits between two fingerprints."""
    return bin(left ^ right).count("1")


def similarity(left: int, right: int) -> float:
    """Similarity in ``[0.0, 1.0]`` derived from the Hamming distance."""
    return 1.0 - hamming_distance(left, right) / BITS


def _band_width(threshold: float) -> int:
    """Widest band width whose band count beats the max Hamming distance.

    A pair with Hamming distance ``d`` can differ in at most ``d``
    bands, so if the number of bands exceeds ``d`` at least one band
    is identical.  ``d_max`` below is the largest distance that can
    still satisfy ``similarity >= threshold``.
    """
    d_max = int((1.0 - threshold) * BITS)
    for width in (16, 8, 4, 2, 1):
        if BITS // width > d_max:
            return width
    return 1  # pragma: no cover - only for threshold <= 0, handled by callers


def _bands(fingerprint: int, width: int) -> list[int]:
    """Split *fingerprint* into ``BITS // width`` band values."""
    mask = (1 << width) - 1
    return [(fingerprint >> (i * width)) & mask for i in range(BITS // width)]


def candidate_pairs(fingerprints: list[int],
                    threshold: float) -> set[tuple[int, int]]:
    """Index pairs ``(i, j)``, ``i < j``, that may meet *threshold*.

    Guaranteed superset of the pairs a brute-force scan would accept
    (for ``0 < threshold <= 1``); callers must still verify each pair
    with :func:`similarity`.
    """
    if threshold <= 0:
        return {(i, j) for i in range(len(fingerprints))
                for j in range(i + 1, len(fingerprints))}
    width = _band_width(threshold)
    buckets: dict[tuple[int, int], list[int]] = {}
    pairs: set[tuple[int, int]] = set()
    for j, fingerprint in enumerate(fingerprints):
        for band, value in enumerate(_bands(fingerprint, width)):
            key = (band, value)
            for i in buckets.get(key, ()):
                pairs.add((i, j))
            buckets.setdefault(key, []).append(j)
    return pairs


def cross_candidates(query_fingerprints: list[int],
                     reference_fingerprints: list[int],
                     threshold: float) -> set[tuple[int, int]]:
    """``(query_index, reference_index)`` pairs that may meet *threshold*.

    Same banding guarantee as :func:`candidate_pairs`, across two
    fingerprint lists (used for dataset-vs-benchmark comparison).
    """
    if threshold <= 0:
        return {(i, j) for i in range(len(query_fingerprints))
                for j in range(len(reference_fingerprints))}
    width = _band_width(threshold)
    buckets: dict[tuple[int, int], list[int]] = {}
    for j, fingerprint in enumerate(reference_fingerprints):
        for band, value in enumerate(_bands(fingerprint, width)):
            buckets.setdefault((band, value), []).append(j)
    pairs: set[tuple[int, int]] = set()
    for i, fingerprint in enumerate(query_fingerprints):
        for band, value in enumerate(_bands(fingerprint, width)):
            for j in buckets.get((band, value), ()):
                pairs.add((i, j))
    return pairs
