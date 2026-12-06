"""text_chunker — split long text into overlapping, boundary-aware chunks.

Standard library only. Chunks are exact slices of the input, cut on the
largest boundary that fits (paragraph, line, sentence, word), never inside a
fenced code block, and never longer than ``max_chars``.

    from text_chunker import chunk_text

    chunks = chunk_text(document, max_chars=1200, overlap=150)
    chunks[0].text          # first slice of the document
    chunks[0].token_estimate

Every chunk carries its ``start``/``end`` offsets, so ``text[chunk.start:
chunk.end] == chunk.text`` always holds and a chunk can be cited back to the
exact place in the source it came from.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Iterator, List, Sequence, Tuple

__all__ = [
    "Chunk",
    "ChunkingError",
    "DEFAULT_CHARS_PER_TOKEN",
    "DEFAULT_MAX_CHARS",
    "DEFAULT_OVERLAP",
    "chunk_text",
    "estimate_tokens",
    "iter_chunks",
    "split_sentences",
]

#: Default chunk size in characters. Roughly 300 tokens of English prose.
DEFAULT_MAX_CHARS = 1200

#: Default number of characters repeated at the start of the next chunk.
DEFAULT_OVERLAP = 150

#: Characters per token used by :func:`estimate_tokens` when none is given.
DEFAULT_CHARS_PER_TOKEN = 4

_MAX_ABBREVIATION_LOOKBACK = 32


class ChunkingError(ValueError):
    """Raised for unusable arguments or non-text input."""


@dataclass(frozen=True)
class Chunk:
    """One slice of the source text.

    Attributes:
        text: The chunk itself, with no leading or trailing whitespace.
        index: Zero-based position of this chunk in the sequence.
        start: Offset of ``text`` in the source string (inclusive).
        end: Offset just past ``text`` in the source string (exclusive).
        overlap: How many leading characters were already served by the
            previous chunk. Zero for the first chunk and whenever the
            requested overlap could not be snapped to a word boundary.
    """

    text: str
    index: int
    start: int
    end: int
    overlap: int = 0

    @property
    def char_count(self) -> int:
        """Length of :attr:`text` in characters."""
        return len(self.text)

    @property
    def token_estimate(self) -> int:
        """Rough token count for :attr:`text` (see :func:`estimate_tokens`)."""
        return estimate_tokens(self.text)

    @property
    def is_continuation(self) -> bool:
        """True when this chunk begins with text the previous chunk ended with."""
        return self.overlap > 0

    def as_dict(self) -> dict:
        """Plain dict form, suitable for JSON logging or a metadata store."""
        return {
            "index": self.index,
            "start": self.start,
            "end": self.end,
            "overlap": self.overlap,
            "char_count": self.char_count,
            "token_estimate": self.token_estimate,
            "text": self.text,
        }

    def __len__(self) -> int:
        return len(self.text)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        head = self.text[:24].replace("\n", "\\n")
        if len(self.text) > 24:
            head += "..."
        return f"Chunk(index={self.index}, chars={len(self.text)}, text={head!r})"


# --------------------------------------------------------------------------
# Input validation
# --------------------------------------------------------------------------


def _require_int(name: str, value: object, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ChunkingError(
            f"{name} must be an int, got {type(value).__name__}"
        )
    if value < minimum:
        raise ChunkingError(f"{name} must be >= {minimum}, got {value}")
    return value


# --------------------------------------------------------------------------
# Markdown fenced code blocks
# --------------------------------------------------------------------------

_FENCE_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})[^\n]*$", re.MULTILINE)


def _fenced_spans(text: str) -> List[Tuple[int, int]]:
    """Return ``(start, end)`` for every fenced code block, closed or not."""
    spans: List[Tuple[int, int]] = []
    opened_at = None
    marker = ""
    for match in _FENCE_RE.finditer(text):
        run = match.group(1)
        if opened_at is None:
            opened_at, marker = match.start(), run
        elif run[0] == marker[0] and len(run) >= len(marker):
            spans.append((opened_at, match.end()))
            opened_at, marker = None, ""
    if opened_at is not None:  # unterminated fence: treat the rest as code
        spans.append((opened_at, len(text)))
    return spans


def _inside(pos: int, spans: Sequence[Tuple[int, int]]) -> bool:
    for start, end in spans:
        if start < pos < end:
            return True
    return False


# --------------------------------------------------------------------------
# Sentence splitting
# --------------------------------------------------------------------------

_TERMINATOR_RE = re.compile(r"[.!?…]+[\"'”’)\]»]*(?=\s)")
_CLOSERS = "\"'”’)]»"
_TRAILING_TOKEN_RE = re.compile(r"([A-Za-z][A-Za-z.\-]*)$")

#: Words whose trailing period is part of the word, not the end of a sentence.
ABBREVIATIONS = frozenset(
    """
    mr mrs ms mx dr prof sr jr st mt vs etc eg ie fig figs no nos inc ltd co
    corp dept est approx al ca cf viz resp sec art para pp vol ed eds jan feb
    mar apr jun jul aug sep sept oct nov dec mon tue wed thu fri sat sun
    u.s u.k u.n e.u a.m p.m i.e e.g
    """.split()
)


def _ends_with_abbreviation(text: str, terminator_pos: int, span_start: int) -> bool:
    """True when the period at ``terminator_pos`` closes an abbreviation."""
    if text[terminator_pos] != ".":
        return False
    head_start = max(span_start, terminator_pos - _MAX_ABBREVIATION_LOOKBACK)
    head = text[head_start : terminator_pos + 1].rstrip(_CLOSERS)
    if not head.endswith("."):
        return False
    match = _TRAILING_TOKEN_RE.search(head[:-1])
    if match is None:
        return False
    token = match.group(1)
    if len(token) == 1 and token.isalpha():
        return True  # an initial: "J. K. Rowling"
    return token.lower() in ABBREVIATIONS


def _sentence_cuts(
    text: str, start: int, end: int, fences: Sequence[Tuple[int, int]]
) -> List[int]:
    cuts: List[int] = []
    for match in _TERMINATOR_RE.finditer(text, start, end):
        cut = match.end()
        if cut >= end:
            continue
        if _inside(cut, fences):
            continue
        if _ends_with_abbreviation(text, match.start(), start):
            continue
        cuts.append(cut)
    return cuts


def split_sentences(text: str) -> List[str]:
    """Split ``text`` into sentences on ``.``, ``!``, ``?`` and ``…``.

    Breaks are only taken where the terminator is followed by whitespace, so
    decimals (``3.14``), domains (``example.com``) and version numbers
    (``v1.2.3``) stay in one sentence. Common abbreviations (``Dr.``,
    ``e.g.``, ``U.S.``) and single-letter initials do not end a sentence.

    This is a heuristic, not a parser: it is tuned for prose and markdown. It
    is exposed because it is useful on its own, and because the chunker's
    sentence boundaries are exactly its output.
    """
    if not isinstance(text, str):
        raise ChunkingError(f"text must be a str, got {type(text).__name__}")
    fences = _fenced_spans(text)
    sentences: List[str] = []
    cursor = 0
    for cut in _sentence_cuts(text, 0, len(text), fences):
        piece = text[cursor:cut]
        if piece.strip():
            sentences.append(piece.strip())
        cursor = cut
    tail = text[cursor:]
    if tail.strip():
        sentences.append(tail.strip())
    return sentences


# --------------------------------------------------------------------------
# Token estimate
# --------------------------------------------------------------------------


def estimate_tokens(text: str, chars_per_token: int = DEFAULT_CHARS_PER_TOKEN) -> int:
    """Estimate the token count of ``text``.

    ``chars_per_token`` divides the character count and the result is rounded
    up. Four characters per token is the usual rule of thumb for English
    prose with BPE tokenisers; use a smaller value for code, Indic scripts or
    anything else that tokenises densely. This is a sizing heuristic for
    budget checks — never a substitute for the real tokeniser of the model you
    are calling.
    """
    if not isinstance(text, str):
        raise ChunkingError(f"text must be a str, got {type(text).__name__}")
    chars_per_token = _require_int("chars_per_token", chars_per_token, 1)
    if not text:
        return 0
    return math.ceil(len(text) / chars_per_token)


# --------------------------------------------------------------------------
# Span splitting
# --------------------------------------------------------------------------

_BLANK_LINE_RE = re.compile(r"\n[ \t]*\n")
_NEWLINE_RE = re.compile(r"\n")
_NON_SPACE_RE = re.compile(r"\S+")


def _trim(text: str, start: int, end: int) -> Tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _segments(text: str, cuts: Sequence[int], start: int, end: int) -> List[Tuple[int, int]]:
    """Turn cut positions into trimmed, non-empty spans."""
    spans: List[Tuple[int, int]] = []
    cursor = start
    for cut in list(cuts) + [end]:
        if cut <= cursor:
            continue
        span = _trim(text, cursor, cut)
        if span[0] < span[1]:
            spans.append(span)
        cursor = cut
    return spans


def _hard_split(text: str, start: int, end: int, max_chars: int) -> List[Tuple[int, int]]:
    """Slice a single unbreakable token into ``max_chars`` pieces."""
    return [(pos, min(pos + max_chars, end)) for pos in range(start, end, max_chars)]


def _next_level(level: str, inside_fence: bool) -> str:
    if level == "paragraph":
        return "line"
    if level == "line":
        return "word" if inside_fence else "sentence"
    return "word"


def _split_span(
    text: str,
    start: int,
    end: int,
    level: str,
    max_chars: int,
    fences: Sequence[Tuple[int, int]],
) -> List[Tuple[int, int]]:
    """Split ``[start, end)`` into atomic spans, each at most ``max_chars``."""
    start, end = _trim(text, start, end)
    if start >= end:
        return []
    if end - start <= max_chars:
        return [(start, end)]

    if level == "word":
        spans: List[Tuple[int, int]] = []
        for match in _NON_SPACE_RE.finditer(text, start, end):
            if match.end() - match.start() <= max_chars:
                spans.append((match.start(), match.end()))
            else:
                spans.extend(_hard_split(text, match.start(), match.end(), max_chars))
        return spans

    if level == "paragraph":
        cuts = [
            match.start()
            for match in _BLANK_LINE_RE.finditer(text, start, end)
            if not _inside(match.start(), fences)
        ]
    elif level == "line":
        cuts = [match.start() for match in _NEWLINE_RE.finditer(text, start, end)]
    else:  # sentence
        cuts = _sentence_cuts(text, start, end, fences)

    spans = _segments(text, cuts, start, end)
    if len(spans) <= 1:
        next_level = _next_level(level, _inside(start, fences))
        return _split_span(text, start, end, next_level, max_chars, fences)

    out: List[Tuple[int, int]] = []
    for span_start, span_end in spans:
        next_level = _next_level(level, _inside(span_start, fences))
        out.extend(_split_span(text, span_start, span_end, next_level, max_chars, fences))
    return out


def _widen_fences(
    text: str,
    spans: Sequence[Tuple[int, int]],
    fences: Sequence[Tuple[int, int]],
    max_chars: int,
) -> List[Tuple[int, int]]:
    """Collapse the spans of a fence that fits into one unbreakable span.

    A fence shorter than ``max_chars`` should survive whole even when it does
    not fit in the space left in the current chunk. Widening it here means
    packing starts it in the next chunk instead of cutting through it. A fence
    that is itself too long is left as line-level spans.
    """
    if not fences:
        return list(spans)

    widened: List[Tuple[int, int]] = []
    index = 0
    total = len(spans)
    while index < total:
        start, end = spans[index]
        enclosing = next((f for f in fences if f[0] <= start < f[1]), None)
        if enclosing is None:
            widened.append((start, end))
            index += 1
            continue

        fence_end = enclosing[1]
        last = index
        while last + 1 < total and spans[last][1] < fence_end:
            last += 1
        merged_end = max(spans[last][1], fence_end)
        if merged_end - start <= max_chars:
            widened.append(_trim(text, start, merged_end))
            index = last + 1
        else:
            widened.append((start, end))
            index += 1
    return widened


# --------------------------------------------------------------------------
# Packing
# --------------------------------------------------------------------------


def _snap_forward(text: str, pos: int, limit: int) -> int:
    """First word start at or after ``pos``, or ``limit`` if there is none."""
    index = pos
    while index < limit:
        if not text[index].isspace() and (index == 0 or text[index - 1].isspace()):
            return index
        index += 1
    return limit


def _overlap_start(
    text: str,
    spans: Sequence[Tuple[int, int]],
    last: int,
    start: int,
    end: int,
    overlap: int,
    max_chars: int,
) -> int:
    """Where the next chunk should begin, given this chunk's ``[start, end)``.

    The overlap is snapped forward to a word start, then pulled forward again
    if it would leave no room to reach past this chunk's end. A chunk made
    only of text the previous chunk already served is never worth emitting:
    it carries no new content and would waste an embedding call.
    """
    candidate = _snap_forward(text, max(end - overlap, start + 1), end)
    if candidate <= start or candidate >= end:
        return end
    next_end = spans[last + 1][1]
    if next_end - candidate > max_chars:
        candidate = _snap_forward(text, next_end - max_chars, end)
        if candidate >= end:
            return end
    return candidate


def _pack(
    text: str,
    spans: Sequence[Tuple[int, int]],
    max_chars: int,
    overlap: int,
) -> List[Chunk]:
    chunks: List[Chunk] = []
    total = len(spans)
    index = 0
    chunk_start = spans[0][0]
    previous: Chunk | None = None

    while index < total:
        span_start, span_end = spans[index]
        if span_end <= chunk_start:
            index += 1
            continue
        if span_end - chunk_start > max_chars:
            # A whole unit that only fails because of the whitespace before
            # it: start the chunk at the unit rather than overflow.
            chunk_start = span_start
        span_start = max(span_start, chunk_start)

        last = index
        chunk_end = span_end
        while last + 1 < total:
            next_start, next_end = spans[last + 1]
            if next_end - chunk_start > max_chars:
                break
            last += 1
            chunk_end = next_end

        start, end = _trim(text, chunk_start, chunk_end)
        if start < end:
            carried = 0 if previous is None else max(0, previous.end - start)
            previous = Chunk(
                text=text[start:end],
                index=len(chunks),
                start=start,
                end=end,
                overlap=carried,
            )
            chunks.append(previous)

        if last == total - 1:
            break

        if overlap > 0:
            chunk_start = _overlap_start(
                text, spans, last, start, end, overlap, max_chars
            )
        else:
            chunk_start = end
        index = last

    return chunks


def _balance_tail(
    text: str, chunks: List[Chunk], min_chars: int, max_chars: int
) -> List[Chunk]:
    """Move the last split earlier so the final chunk reaches ``min_chars``.

    Greedy packing fills every chunk before it starts the next one, so the last
    two chunks cannot simply be glued together — the join would overflow
    ``max_chars``. Instead the boundary between them moves back to a word
    start that leaves both chunks within ``max_chars`` and the final one at
    least ``min_chars`` long. When no such word start exists the tail is left
    alone, because an over-long chunk is worse than a short one.
    """
    if min_chars <= 0 or len(chunks) < 2:
        return chunks
    last, previous = chunks[-1], chunks[-2]
    if last.char_count >= min_chars:
        return chunks

    floor = max(last.end - max_chars, previous.start + 1)
    if len(chunks) > 2:
        # The shortened chunk must still reach past the one before it.
        floor = max(floor, chunks[-3].end + 1)
    ceiling = min(last.end - min_chars, previous.start + max_chars)
    if floor > ceiling:
        return chunks

    boundary = None
    pos = ceiling
    while pos >= floor:
        at_word_start = pos < len(text) and not text[pos].isspace() and text[pos - 1].isspace()
        if at_word_start:
            boundary = pos
            break
        pos -= 1
    if boundary is None:
        return chunks

    previous_end = boundary
    while previous_end > previous.start and text[previous_end - 1].isspace():
        previous_end -= 1
    last_start = boundary
    while last_start < last.end and text[last_start].isspace():
        last_start += 1
    if last_start >= last.end or previous_end <= previous.start:
        return chunks
    if last.end - last_start < min_chars:
        return chunks
    if len(chunks) > 2 and previous_end <= chunks[-3].end:
        # Trimming moved the cut back inside the chunk before it.
        return chunks

    return chunks[:-2] + [
        Chunk(
            text=text[previous.start:previous_end],
            index=previous.index,
            start=previous.start,
            end=previous_end,
            overlap=previous.overlap,
        ),
        Chunk(
            text=text[last_start:last.end],
            index=last.index,
            start=last_start,
            end=last.end,
            overlap=max(0, previous.end - last_start),
        ),
    ]


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------


def chunk_text(
    text: str,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int | None = None,
    min_chars: int = 0,
    respect_fences: bool = True,
) -> List[Chunk]:
    """Split ``text`` into chunks of at most ``max_chars`` characters.

    Args:
        text: The document. Line endings may be ``\\n``, ``\\r\\n`` or ``\\r``.
        max_chars: Upper bound on each chunk's length, after trimming. Must be
            at least 1.
        overlap: Characters repeated from the end of one chunk at the start of
            the next, so a fact split across a boundary is still whole in one
            of them. Must be ``>= 0`` and smaller than ``max_chars``. The
            actual overlap is snapped forward to the next word start, so it is
            often a little shorter than requested. ``None`` (the default)
            means ``min(DEFAULT_OVERLAP, max_chars // 4)``, so a small
            ``max_chars`` needs no explicit overlap.
        min_chars: Avoid a stubby final chunk. If the last chunk would be
            shorter than this, the boundary between the last two chunks moves
            back to a word start that leaves both within ``max_chars`` and the
            final chunk at least ``min_chars`` long. Zero (the default) leaves
            the tail exactly as it falls.
        respect_fences: Keep fenced code blocks (```` ``` ```` and ``~~~``)
            whole unless one is longer than ``max_chars``, in which case it is
            split at line boundaries only.

    Returns:
        A list of :class:`Chunk`, in document order. Empty or whitespace-only
        input yields ``[]``. Every chunk satisfies
        ``text[chunk.start:chunk.end] == chunk.text``, chunks never exceed
        ``max_chars``, and every non-whitespace character of the input appears
        in at least one chunk.

    Raises:
        ChunkingError: For non-text input or out-of-range arguments.
    """
    if not isinstance(text, str):
        raise ChunkingError(f"text must be a str, got {type(text).__name__}")
    max_chars = _require_int("max_chars", max_chars, 1)
    if overlap is None:
        overlap = min(DEFAULT_OVERLAP, max_chars // 4)
    overlap = _require_int("overlap", overlap, 0)
    min_chars = _require_int("min_chars", min_chars, 0)
    if overlap >= max_chars:
        raise ChunkingError(
            f"overlap must be smaller than max_chars, got overlap={overlap} "
            f"and max_chars={max_chars}"
        )
    if min_chars > max_chars:
        raise ChunkingError(
            f"min_chars must be <= max_chars, got min_chars={min_chars} "
            f"and max_chars={max_chars}"
        )
    if not isinstance(respect_fences, bool):
        raise ChunkingError(
            f"respect_fences must be a bool, got {type(respect_fences).__name__}"
        )

    if not text.strip():
        return []

    fences = _fenced_spans(text) if respect_fences else []
    spans = _split_span(text, 0, len(text), "paragraph", max_chars, fences)
    if not spans:
        return []
    spans = _widen_fences(text, spans, fences, max_chars)

    chunks = _pack(text, spans, max_chars, overlap)
    return _balance_tail(text, chunks, min_chars, max_chars)


def iter_chunks(
    text: str,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    overlap: int | None = None,
    min_chars: int = 0,
    respect_fences: bool = True,
) -> Iterator[Chunk]:
    """Yield the chunks :func:`chunk_text` would return, one at a time.

    Convenience for streaming them into an embedding call or a queue. The whole
    document is still split up front — this saves nothing in memory — but it
    reads better at a call site that only consumes the sequence once.
    """
    yield from chunk_text(
        text,
        max_chars=max_chars,
        overlap=overlap,
        min_chars=min_chars,
        respect_fences=respect_fences,
    )
