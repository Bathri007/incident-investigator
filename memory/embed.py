"""Tiny text embedding with no model download: hashed bag of words.

Each word (and each pair of neighbouring words) is hashed into one of DIM
buckets. Similar incident descriptions share words, so their vectors point the
same way. It is crude next to a neural embedding model, but it is
deterministic, free, works offline, and fits in a pgvector column. Swapping in
a real embedding model later only means replacing embed().
"""

import hashlib
import math
import re

DIM = 256
_WORD = re.compile(r"[a-z0-9][a-z0-9_.-]*")
_STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "was",
    "were", "be", "it", "its", "this", "that", "with", "as", "at", "by", "from", "after",
    "into", "not", "no", "but", "so", "than", "then", "when", "which", "has", "have",
}  # fmt: skip


def tokens(text: str) -> list[str]:
    return [w.strip(".-") for w in _WORD.findall(text.lower()) if w not in _STOP]


def _bucket(token: str) -> tuple[int, float]:
    digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % DIM, 1.0 if (value >> 63) & 1 else -1.0


def embed(text: str) -> list[float]:
    words = tokens(text)
    features = words + [f"{a} {b}" for a, b in zip(words, words[1:], strict=False)]
    vec = [0.0] * DIM
    for feature in features:
        index, sign = _bucket(feature)
        vec[index] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))
