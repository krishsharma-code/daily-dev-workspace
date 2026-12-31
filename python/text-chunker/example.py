"""Runnable demo for text_chunker.

    python example.py
"""

from text_chunker import (
    ChunkingError,
    chunk_text,
    estimate_tokens,
    split_sentences,
)

DOCUMENT = """\
# Payment retries

A failed payment should not lose the order. The retry schedule decides how
often a customer is charged again, and how long the order stays open.

Retries run at 1 hour, 6 hours, 1 day and 3 days. After the fourth failure the
order is marked abandoned and the customer is emailed once. Do not retry a
card that the issuer has blocked; ask for a new payment method instead.

```python
def next_retry(attempt: int) -> int:
    schedule = [1, 6, 24, 72]
    return schedule[min(attempt, len(schedule) - 1)]
```

The scheduler reads the attempt count from the order, not from the clock, so a
replayed job cannot skip a step. Every attempt is written to the audit log
with its outcome and the issuer's response code.
"""


def show(title):
    print(f"\n{title}\n{'-' * len(title)}")


def main():
    show("Chunks of 200 characters with a 40 character overlap")
    chunks = chunk_text(DOCUMENT, max_chars=200, overlap=40)
    print(f"{len(chunks)} chunks, "
          f"{estimate_tokens(DOCUMENT)} estimated tokens in total\n")
    for chunk in chunks:
        print(f"  #{chunk.index}  chars={chunk.char_count:3d}  "
              f"tokens={chunk.token_estimate:2d}  overlap={chunk.overlap:2d}  "
              f"source[{chunk.start}:{chunk.end}]")

    show("The overlap repeats the tail of the previous chunk")
    second = chunks[1]
    carried = chunks[0].text[chunks[0].char_count - second.overlap:]
    print(f"  chunk 0 ends with : {carried!r}")
    print(f"  chunk 1 starts with: {second.text[:second.overlap]!r}")
    print(f"  identical: {second.text.startswith(carried)}")

    show("Offsets point back into the source")
    for chunk in chunks[:3]:
        assert DOCUMENT[chunk.start:chunk.end] == chunk.text
        print(f"  chunk {chunk.index}: DOCUMENT[{chunk.start}:{chunk.end}] "
              f"-> {chunk.text[:32]!r}")

    show("A fenced code block is kept whole when it fits")
    fence_chunks = [c for c in chunks if "def next_retry" in c.text]
    print(f"  the fence lands in {len(fence_chunks)} of the {len(chunks)} "
          f"chunks, and is not cut:")
    for line in fence_chunks[0].text.splitlines():
        if line.lstrip().startswith(("```", "def ", "schedule", "return")):
            print(f"    {line}")

    show("Small chunks fall back to sentence and word boundaries")
    small = chunk_text(DOCUMENT, max_chars=70, overlap=0)
    for chunk in small[:4]:
        print(f"  chars={chunk.char_count:2d}  {chunk.text!r}")

    show("split_sentences keeps abbreviations together")
    for sentence in split_sentences(
        "Dr. Rao paid Rs 3.14 lakh on 12.11.2026. He used UPI, e.g. GPay. Done."
    ):
        print(f"  {sentence!r}")

    show("A tiny max_chars adapts the default overlap instead of failing")
    tiny = chunk_text("alpha beta gamma delta epsilon zeta", max_chars=20)
    print("  max_chars=20 -> default overlap of 5, not the usual 150:")
    for chunk in tiny:
        print(f"    {chunk.text!r}  overlap={chunk.overlap}")

    show("Bad arguments are rejected with a specific message")
    for kwargs in ({"max_chars": 0}, {"max_chars": 10, "overlap": 10}):
        try:
            chunk_text("hello", **kwargs)
        except ChunkingError as error:
            print(f"  {kwargs} -> {error}")


if __name__ == "__main__":
    main()
