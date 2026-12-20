"""Immutable operator-supplied Flux vocabulary. Never derive terms from a call."""

from pathlib import Path
from unicodedata import normalize

VOCABULARY_STRATEGIES = ("adaptive", "assisted", "local-voice")
MAX_BYTES = 4096


def vocabulary_terms(lines):
    """Validate the whole list at each process boundary. Never truncate a catalog."""
    if lines is None:
        return None
    if not isinstance(lines, (tuple, list)) or not 1 <= len(lines) <= 100:
        raise ValueError("Expected 1 to 100 vocabulary lines")
    result = []
    seen = set()
    for number, line in enumerate(lines, 1):
        if not isinstance(line, str) or not line.isprintable():
            raise ValueError(f"Invalid vocabulary text on line {number}")
        term = normalize("NFC", " ".join(line.split()))
        if not 1 <= len(term) <= 64 or not any(c.isalnum() for c in term) or set(term) & set(",;:="):
            raise ValueError(f"Expected one plain term of 1 to 64 characters on line {number}")
        if term.casefold() in seen:
            raise ValueError(f"Duplicate vocabulary term on line {number}")
        seen.add(term.casefold())
        result.append(term)
    if len("\n".join(result).encode("utf-8")) > MAX_BYTES:
        raise ValueError("Vocabulary exceeds 4096 bytes")
    return tuple(result)


def read_vocabulary(path):
    """Snapshot a bounded UTF-8 file once, before opening the server."""
    source = Path(path)
    try:
        if not source.is_file():
            raise OSError
        with source.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Vocabulary exceeds 4096 bytes")
        text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    except (OSError, UnicodeError):
        raise ValueError("Expected a readable UTF-8 vocabulary file") from None
    return vocabulary_terms(text.removesuffix("\n").split("\n"))
