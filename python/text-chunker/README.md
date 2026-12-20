# text-chunker

Split long text into overlapping chunks that respect the way people write:
paragraphs first, then lines, then sentences, then words — never mid-word,
never inside a fenced code block, and never longer than the size you asked for.
Standard library only.

```python
from text_chunker import chunk_text

chunks = chunk_text(document, max_chars=1200, overlap=150)
for chunk in chunks:
    embed(chunk.text)          # one embedding per chunk
    chunk.token_estimate       # rough token count, for budgeting
    chunk.start, chunk.end     # where it came from in the source
```

A fixed-width slice (`text[i:i+1200]`) is one line of code and a poor chunk. It
cuts "Dr." from "Rao", cuts a rupee figure from its unit, and cuts a code block
in half, so the embedding of each chunk describes a fragment of an idea. This
module is the twenty lines that fix that: pick the largest boundary that fits,
repeat a little text at the join so a sentence split across two chunks is still
whole in one of them, and hand back offsets so a chunk can be cited back to the
exact place in the document it came from.

## API

| Name | Purpose |
| --- | --- |
| `chunk_text(text, *, max_chars=1200, overlap=None, min_chars=0, respect_fences=True)` | The document as a list of `Chunk`. |
| `iter_chunks(...)` | Same arguments, yields the chunks one at a time. |
| `split_sentences(text)` | Just the sentence splitter: abbreviation-aware, decimal-safe. |
| `estimate_tokens(text, chars_per_token=4)` | `ceil(len(text) / chars_per_token)`; a sizing heuristic, not a tokeniser. |
| `Chunk` | Frozen record: `text`, `index`, `start`, `end`, `overlap`, plus `char_count`, `token_estimate`, `is_continuation`, `as_dict()`, `len(chunk)`. |
| `ChunkingError` | `ValueError` subclass for bad arguments and non-text input. |
| `DEFAULT_MAX_CHARS`, `DEFAULT_OVERLAP`, `DEFAULT_CHARS_PER_TOKEN`, `ABBREVIATIONS` | The constants behind the rules below. |

## Rules the module enforces

**Boundary order.** A chunk is cut at the coarsest boundary that fits: a blank
line, then a newline, then a sentence end, then a space, and only as a last
resort inside a word. A 900-character paragraph followed by a 40-character one
gives two chunks, not a 940-character run cut down the middle.

**Size.** Every chunk is at most `max_chars` characters after trimming. If a
single unbreakable token is longer than that — a base64 blob, a long URL — it is
sliced into `max_chars` pieces, which is the only case where a chunk starts or
ends mid-word. The module is honest about it rather than silently dropping text.

**Offsets.** `text[chunk.start:chunk.end] == chunk.text` for every chunk, with
no leading or trailing whitespace in the slice. The chunks are not a rewritten
copy of the document: they are views of it, so a retrieval hit can be shown with
the original formatting, highlighted in place, or linked to a page.

**Coverage.** Every non-whitespace character of the input appears in at least
one chunk. Nothing between two consecutive chunks is skipped except whitespace.
Both properties are checked against randomly generated documents in the test
suite, not just against hand-written examples.

**Overlap.** `overlap` characters of the end of one chunk are repeated at the
start of the next, so a fact sitting on a boundary is intact in one of them.
The repeat is snapped forward to the next word start, so it is often a little
shorter than requested and `chunk.overlap` reports what actually happened.
`chunk.is_continuation` is the same thing as a boolean.

**No content-free chunks.** A chunk that would contain only text the previous
chunk already served is never emitted; it would cost an embedding call and add
nothing to the index. When there is not enough room for both the overlap and
new content, the overlap is dropped and the chunk starts on new text.

**Fenced code blocks.** A ```` ``` ```` or `~~~` block shorter than `max_chars`
is kept whole: if it does not fit in the space left in the current chunk, it
starts the next one instead of being cut. A block that is itself longer than
`max_chars` is split at line boundaries only, never mid-line and never between
two lines that belong together. `respect_fences=False` turns this off, which is
what you want for text that is not markdown.

**A stubby tail.** With `min_chars` set, a final chunk shorter than that is
fixed by moving the last split earlier to a word start that leaves both chunks
within `max_chars`. It cannot be fixed by gluing the last two chunks together —
greedy packing filled the previous one — so the boundary moves instead. If no
word start satisfies both limits, the tail is left alone, because an over-long
chunk is worse than a short one.

**Arguments.** `max_chars` must be a real `int` (booleans and floats are
rejected, because `True` is not a chunk size) and at least 1. `overlap` must be
`>= 0` and smaller than `max_chars`; `min_chars` must be between 0 and
`max_chars`. Passing `overlap=None` (the default) means
`min(DEFAULT_OVERLAP, max_chars // 4)`, so `chunk_text(text, max_chars=40)` works
without also thinking about the overlap. Errors name the offending argument and
its value.

## Sentence splitting

`split_sentences` is exposed on its own because it is the interesting half, and
because the chunker's sentence boundaries are exactly its output.

- A break is only taken where the terminator is followed by whitespace, so
  `3.14`, `example.com` and `v1.2.3` stay in one sentence.
- Common abbreviations (`Dr.`, `Mr.`, `etc.`, `e.g.`, `i.e.`, `vs.`, months,
  `U.S.`) do not end a sentence, nor does a single-letter initial, so
  `J. K. Rowling` survives.
- Closing quotes and brackets stay with the sentence they close:
  `He said "Go."` is one sentence.
- `!`, `?` and `…` end a sentence like `.` does.

This is a heuristic tuned for prose and markdown, not a parser. It will get
unusual input wrong; it is designed to fail in the direction of a slightly
longer chunk rather than a mangled one.

## Design notes

- **Characters, not tokens.** Chunk size is measured in characters because
  that needs no tokeniser, no network call and no model-specific dependency,
  and because the boundary logic is the same either way. `token_estimate` is
  there to sanity-check a budget, not to replace `tiktoken`. For code or Indic
  scripts, where a token covers fewer characters, pass a smaller
  `chars_per_token`.
- **Overlap is a repair, not a substitute for good boundaries.** It costs
  storage and embedding calls, and it makes deduplication harder. 10-15% of
  `max_chars` is enough to stop a sentence being lost; the default is 150
  characters against a 1200-character chunk.
- **No chunker state, no I/O, no configuration file.** Given the same text and
  arguments the output is identical, which is what makes the tests meaningful.
- **`iter_chunks` splits the whole document up front.** It saves nothing in
  memory; it is there so a call site that consumes the sequence once reads as a
  stream.

## Wiring it to an embedding pipeline

```python
from text_chunker import chunk_text

def index_document(doc_id, text):
    for chunk in chunk_text(text, max_chars=1000, overlap=120, min_chars=200):
        store.upsert(
            id=f"{doc_id}:{chunk.index}",
            vector=embed(chunk.text),
            metadata={
                "doc_id": doc_id,
                "chunk_index": chunk.index,
                "start": chunk.start,
                "end": chunk.end,
                "tokens": chunk.token_estimate,
            },
        )
```

Store `start`/`end` alongside the vector. When a chunk is retrieved you can show
it with the surrounding text, or highlight the exact span in the source, instead
of presenting a fragment with no context.

## Run the demo

```bash
cd python/text-chunker
python example.py
```

It chunks a short markdown document, shows the decoded overlap between two
chunks, proves the offsets point back into the source, shows a code fence
surviving whole, drops to sentence and word boundaries at a small `max_chars`,
demonstrates the abbreviation-aware sentence splitter, shows the default overlap
shrinking with `max_chars`, and prints the error messages for two bad calls.

## Run the tests

```bash
cd python/text-chunker
python -m pytest
```

129 tests: every argument-validation path (non-text input, boolean and float
sizes, zero and negative limits, overlap at and above `max_chars`, inverted
`min_chars`), empty and whitespace-only input, exact-size boundaries, the
paragraph → line → sentence → word fallback order, hard splits of unbreakable
tokens, exact offsets, full coverage of non-whitespace, overlap snapping and
`is_continuation`, the no-content-free-chunk rule, `min_chars` rebalancing and
the cases where it must decline, fence detection for backticks and tildes,
unterminated fences, fences kept whole, long fences split at lines only,
`respect_fences=False`, CRLF and CR line endings, tabs, Devanagari, emoji and
rupee amounts, determinism, sequential indexes, `Chunk` behaviour,
`iter_chunks`, `estimate_tokens` rounding, `split_sentences` against
abbreviations, decimals, domains, initials, quotes and ellipses, a randomised
invariant check over 150 generated documents, and an AST check that the module
imports nothing outside the standard library. `pytest` is needed only to run the
suite.
