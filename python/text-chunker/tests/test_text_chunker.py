"""Tests for text_chunker."""

import ast
import os
import random
import sys

import pytest

import text_chunker
from text_chunker import (
    ABBREVIATIONS,
    DEFAULT_CHARS_PER_TOKEN,
    DEFAULT_MAX_CHARS,
    DEFAULT_OVERLAP,
    Chunk,
    ChunkingError,
    chunk_text,
    estimate_tokens,
    iter_chunks,
    split_sentences,
)

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def spans(chunks):
    return [(chunk.start, chunk.end) for chunk in chunks]


def texts(chunks):
    return [chunk.text for chunk in chunks]


def non_space_positions(text):
    return {index for index, char in enumerate(text) if not char.isspace()}


def covered_positions(chunks):
    positions = set()
    for chunk in chunks:
        positions.update(range(chunk.start, chunk.end))
    return positions


def assert_invariants(source, chunks, max_chars):
    """Every rule chunk_text promises, checked against one result."""
    for chunk in chunks:
        assert source[chunk.start:chunk.end] == chunk.text
        assert chunk.text == chunk.text.strip()
        assert 0 <= chunk.char_count <= max_chars
        assert chunk.overlap >= 0
        assert chunk.index == chunks.index(chunk)
    for index in range(1, len(chunks)):
        previous, current = chunks[index - 1], chunks[index]
        assert current.start > previous.start
        assert current.end > previous.end
        # Anything skipped between two chunks is whitespace only.
        assert source[previous.end:current.start].strip() == ""
    assert non_space_positions(source) <= covered_positions(chunks)


PARAGRAPHS = (
    "The first paragraph explains the problem in one sentence. "
    "It then adds a second sentence that carries the detail.\n"
    "\n"
    "The second paragraph is separate and must not be glued onto the first. "
    "It has its own two sentences to work with.\n"
)

CODE_FENCE = (
    "```python\n"
    "def total(rows):\n"
    "    return sum(row.amount for row in rows)\n"
    "```\n"
)


# --------------------------------------------------------------------------
# Argument validation
# --------------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, 42, b"bytes", ["a"], {"a": 1}])
def test_rejects_non_text_input(value):
    with pytest.raises(ChunkingError, match="must be a str"):
        chunk_text(value)


@pytest.mark.parametrize("value", [True, False])
def test_rejects_boolean_max_chars(value):
    with pytest.raises(ChunkingError, match="max_chars must be an int"):
        chunk_text("hello", max_chars=value)


@pytest.mark.parametrize("value", [1.5, "10", None])
def test_rejects_non_integer_max_chars(value):
    with pytest.raises(ChunkingError, match="max_chars must be an int"):
        chunk_text("hello", max_chars=value)


@pytest.mark.parametrize("value", [0, -1, -500])
def test_rejects_non_positive_max_chars(value):
    with pytest.raises(ChunkingError, match="max_chars must be >= 1"):
        chunk_text("hello", max_chars=value)


def test_rejects_negative_overlap():
    with pytest.raises(ChunkingError, match="overlap must be >= 0"):
        chunk_text("hello", max_chars=10, overlap=-1)


def test_rejects_boolean_overlap():
    with pytest.raises(ChunkingError, match="overlap must be an int"):
        chunk_text("hello", max_chars=10, overlap=True)


@pytest.mark.parametrize("max_chars,overlap", [(10, 10), (10, 11), (1, 1), (4, 99)])
def test_rejects_overlap_at_or_above_max_chars(max_chars, overlap):
    with pytest.raises(ChunkingError, match="overlap must be smaller than max_chars"):
        chunk_text("hello world", max_chars=max_chars, overlap=overlap)


def test_allows_overlap_one_below_max_chars():
    chunks = chunk_text("hello world", max_chars=10, overlap=9)
    assert len(chunks) >= 1


def test_rejects_negative_min_chars():
    with pytest.raises(ChunkingError, match="min_chars must be >= 0"):
        chunk_text("hello", max_chars=10, min_chars=-1)


def test_rejects_min_chars_above_max_chars():
    with pytest.raises(ChunkingError, match="min_chars must be <= max_chars"):
        chunk_text("hello world", max_chars=10, min_chars=11)


def test_rejects_non_boolean_respect_fences():
    with pytest.raises(ChunkingError, match="respect_fences must be a bool"):
        chunk_text("hello", respect_fences="yes")


# --------------------------------------------------------------------------
# Degenerate input
# --------------------------------------------------------------------------


def test_empty_text_yields_no_chunks():
    assert chunk_text("") == []


@pytest.mark.parametrize("text", [" ", "\n", "\n\n\n", "  \t\r\n  ", "\r\n\r\n"])
def test_whitespace_only_text_yields_no_chunks(text):
    assert chunk_text(text) == []


def test_single_short_text_is_one_chunk():
    chunks = chunk_text("hello world", max_chars=100)
    assert len(chunks) == 1
    assert chunks[0].text == "hello world"
    assert (chunks[0].start, chunks[0].end) == (0, 11)
    assert chunks[0].overlap == 0
    assert chunks[0].index == 0


def test_leading_and_trailing_whitespace_is_trimmed_from_chunks():
    source = "\n\n  hello world  \n\n"
    (chunk,) = chunk_text(source)
    assert chunk.text == "hello world"
    assert source[chunk.start:chunk.end] == "hello world"


def test_text_exactly_max_chars_is_one_chunk():
    source = "a" * 40
    chunks = chunk_text(source, max_chars=40)
    assert len(chunks) == 1
    assert chunks[0].text == source


def test_text_one_over_max_chars_is_split():
    source = "a" * 41
    chunks = chunk_text(source, max_chars=40)
    assert len(chunks) == 2
    assert [chunk.char_count for chunk in chunks] == [40, 1]


# --------------------------------------------------------------------------
# Size guarantees
# --------------------------------------------------------------------------


@pytest.mark.parametrize("max_chars", [1, 2, 5, 17, 40, 120, 1200])
def test_no_chunk_exceeds_max_chars(max_chars):
    chunks = chunk_text(PARAGRAPHS, max_chars=max_chars, overlap=0)
    assert chunks
    for chunk in chunks:
        assert chunk.char_count <= max_chars


@pytest.mark.parametrize("max_chars,overlap", [(40, 10), (120, 50), (60, 59)])
def test_invariants_hold_on_prose(max_chars, overlap):
    chunks = chunk_text(PARAGRAPHS, max_chars=max_chars, overlap=overlap)
    assert_invariants(PARAGRAPHS, chunks, max_chars)


def test_offsets_are_exact_slices():
    chunks = chunk_text(PARAGRAPHS, max_chars=60, overlap=20)
    for chunk in chunks:
        assert PARAGRAPHS[chunk.start:chunk.end] == chunk.text


def test_every_word_appears_in_some_chunk():
    chunks = chunk_text(PARAGRAPHS, max_chars=45, overlap=0)
    joined = " ".join(chunk.text for chunk in chunks)
    for word in PARAGRAPHS.split():
        assert word in joined


# --------------------------------------------------------------------------
# Boundary preference
# --------------------------------------------------------------------------


def test_paragraph_boundary_preferred_over_sentence():
    first = "Alpha paragraph sentence one. Alpha paragraph sentence two."
    second = "Beta paragraph sentence one. Beta paragraph sentence two."
    source = f"{first}\n\n{second}"
    chunks = chunk_text(source, max_chars=60, overlap=0)
    assert texts(chunks) == [first, second]


def test_sentence_boundary_preferred_over_word():
    source = "First sentence is here. Second sentence is here. Third one too."
    chunks = chunk_text(source, max_chars=45, overlap=0)
    assert texts(chunks)[0] == "First sentence is here."
    assert all(chunk.text.endswith(".") for chunk in chunks)


def test_word_boundary_preferred_over_character():
    source = "alpha beta gamma delta epsilon zeta eta theta"
    chunks = chunk_text(source, max_chars=18, overlap=0)
    for chunk in chunks:
        assert not chunk.text.endswith(" ")
        assert chunk.text.split() == chunk.text.split(" ")
    for chunk in chunks:
        assert chunk.text in source


def test_long_single_word_is_hard_split():
    source = "x" * 25
    chunks = chunk_text(source, max_chars=10, overlap=0)
    assert texts(chunks) == ["x" * 10, "x" * 10, "x" * 5]
    assert spans(chunks) == [(0, 10), (10, 20), (20, 25)]


def test_hard_split_of_a_token_keeps_offsets_exact():
    source = "start " + "y" * 23 + " end"
    chunks = chunk_text(source, max_chars=10, overlap=0)
    assert_invariants(source, chunks, 10)


def test_line_boundary_used_inside_a_tall_block():
    source = "\n".join(f"row {index}" for index in range(8))
    chunks = chunk_text(source, max_chars=20, overlap=0)
    for chunk in chunks:
        for line in chunk.text.split("\n"):
            assert line.startswith("row ") and line[4:].isdigit()


# --------------------------------------------------------------------------
# Overlap
# --------------------------------------------------------------------------


def test_overlap_repeats_the_previous_tail():
    source = "one two three four five six seven eight"
    chunks = chunk_text(source, max_chars=20, overlap=8)
    for previous, current in zip(chunks, chunks[1:]):
        assert current.overlap > 0
        shared = previous.text[previous.char_count - current.overlap:]
        assert current.text.startswith(shared)


def test_overlap_is_snapped_to_a_word_start():
    source = "alpha beta gamma delta epsilon"
    chunks = chunk_text(source, max_chars=18, overlap=10)
    for chunk in chunks[1:]:
        assert chunk.text[0].isalnum()
        assert not chunk.text.startswith(" ")


def test_zero_overlap_leaves_no_shared_text():
    source = "alpha beta gamma delta epsilon zeta"
    chunks = chunk_text(source, max_chars=12, overlap=0)
    assert all(chunk.overlap == 0 for chunk in chunks)
    for previous, current in zip(chunks, chunks[1:]):
        assert not current.text.startswith(previous.text[-3:])


def test_no_chunk_is_entirely_overlap():
    source = " ".join(f"word{index}" for index in range(60))
    chunks = chunk_text(source, max_chars=30, overlap=25)
    for previous, current in zip(chunks, chunks[1:]):
        assert current.end > previous.end


def test_overlap_can_be_dropped_when_there_is_no_room():
    source = "aaa bbb ccc ddd eee fff ggg hhh"
    chunks = chunk_text(source, max_chars=12, overlap=11)
    assert chunks
    assert all(chunk.overlap <= 11 for chunk in chunks)


def test_first_chunk_never_reports_overlap():
    chunks = chunk_text(PARAGRAPHS, max_chars=50, overlap=20)
    assert chunks[0].overlap == 0
    assert chunks[0].is_continuation is False


def test_is_continuation_tracks_overlap():
    chunks = chunk_text("alpha beta gamma delta epsilon zeta eta", max_chars=16, overlap=6)
    for chunk in chunks[1:]:
        assert chunk.is_continuation == (chunk.overlap > 0)


# --------------------------------------------------------------------------
# min_chars
# --------------------------------------------------------------------------


def test_min_chars_balances_a_short_tail():
    source = "aaa bbb ccc ddd"
    chunks = chunk_text(source, max_chars=12, overlap=0, min_chars=6)
    assert texts(chunks) == ["aaa bbb", "ccc ddd"]
    assert all(chunk.char_count >= 6 for chunk in chunks)


def test_min_chars_zero_leaves_the_tail_alone():
    source = "aaa bbb ccc ddd"
    chunks = chunk_text(source, max_chars=12, overlap=0, min_chars=0)
    assert texts(chunks) == ["aaa bbb ccc", "ddd"]


def test_min_chars_does_nothing_when_the_tail_is_already_long_enough():
    source = "aaa bbb ccc ddd"
    plain = chunk_text(source, max_chars=12, overlap=0, min_chars=0)
    balanced = chunk_text(source, max_chars=12, overlap=0, min_chars=3)
    assert texts(plain) == texts(balanced)


def test_min_chars_respects_max_chars_when_rebalancing():
    source = "alpha beta gamma delta epsilon zeta"
    chunks = chunk_text(source, max_chars=14, overlap=0, min_chars=10)
    assert all(chunk.char_count <= 14 for chunk in chunks)
    assert chunks[-1].char_count >= 10


def test_min_chars_never_invents_or_loses_text():
    source = "alpha beta gamma delta epsilon zeta eta theta"
    chunks = chunk_text(source, max_chars=16, overlap=0, min_chars=8)
    assert_invariants(source, chunks, 16)


def test_balanced_tail_keeps_exact_offsets():
    source = "aaa bbb ccc ddd"
    chunks = chunk_text(source, max_chars=12, overlap=0, min_chars=6)
    for chunk in chunks:
        assert source[chunk.start:chunk.end] == chunk.text
    assert [chunk.index for chunk in chunks] == [0, 1]


# --------------------------------------------------------------------------
# Fenced code blocks
# --------------------------------------------------------------------------


def test_fence_that_fits_starts_a_new_chunk_instead_of_being_cut():
    source = "x" * 60 + "\n\n" + CODE_FENCE
    chunks = chunk_text(source, max_chars=80, overlap=0)
    assert texts(chunks) == ["x" * 60, CODE_FENCE.strip()]


def test_fence_widening_never_overflows_max_chars():
    source = "y" * 30 + "\n\n" + CODE_FENCE
    chunks = chunk_text(source, max_chars=40, overlap=0)
    for chunk in chunks:
        assert chunk.char_count <= 40
    assert_invariants(source, chunks, 40)


def test_short_fence_stays_in_one_chunk():
    source = "Intro text before the block.\n\n" + CODE_FENCE
    chunks = chunk_text(source, max_chars=200, overlap=0)
    assert any(CODE_FENCE.strip() in chunk.text for chunk in chunks)


def test_long_fence_is_split_at_lines_only():
    body = "".join(f"value_{index} = compute({index})\n" for index in range(10))
    source = "```python\n" + body + "```"
    chunks = chunk_text(source, max_chars=40, overlap=0)
    assert len(chunks) > 1
    whole_lines = {"```python", "```"} | {
        f"value_{index} = compute({index})" for index in range(10)
    }
    for chunk in chunks:
        for line in chunk.text.split("\n"):
            assert line in whole_lines


def test_sentences_inside_a_fence_are_not_split_mid_line():
    source = "```\nfirst. second. third.\n```"
    chunks = chunk_text(source, max_chars=22, overlap=0)
    assert "first. second. third." in texts(chunks)


def test_blank_lines_inside_a_fence_do_not_split_it():
    source = "```\nline one\n\nline three\n```"
    chunks = chunk_text(source, max_chars=200, overlap=0)
    assert len(chunks) == 1


def test_respect_fences_false_allows_sentence_splitting():
    source = "```\nfirst sentence here. second sentence here. third here.\n```"
    respected = chunk_text(source, max_chars=30, overlap=0, respect_fences=True)
    ignored = chunk_text(source, max_chars=30, overlap=0, respect_fences=False)
    assert all(chunk.text.endswith(".") for chunk in ignored[:-1])
    assert any(not chunk.text.endswith(".") for chunk in respected[:-1])


def test_tilde_fence_is_recognised():
    source = "~~~\na. b. c.\n~~~"
    chunks = chunk_text(source, max_chars=200, overlap=0)
    assert len(chunks) == 1


def test_unterminated_fence_runs_to_the_end():
    source = "```\nalpha\n\nbeta\n\ngamma"
    chunks = chunk_text(source, max_chars=200, overlap=0)
    assert len(chunks) == 1


def test_fence_split_keeps_offsets_exact():
    body = "".join(f"row_{index} = {index} * 2\n" for index in range(12))
    source = "```\n" + body + "```"
    chunks = chunk_text(source, max_chars=35, overlap=5)
    assert_invariants(source, chunks, 35)


# --------------------------------------------------------------------------
# Line endings and unusual whitespace
# --------------------------------------------------------------------------


def test_crlf_line_endings_are_handled():
    source = "First paragraph here.\r\n\r\nSecond paragraph here."
    chunks = chunk_text(source, max_chars=30, overlap=0)
    assert texts(chunks) == ["First paragraph here.", "Second paragraph here."]


def test_cr_only_line_endings_are_handled():
    source = "alpha beta\rgamma delta"
    chunks = chunk_text(source, max_chars=11, overlap=0)
    assert_invariants(source, chunks, 11)


def test_tabs_count_as_whitespace():
    source = "alpha\t\tbeta\t\tgamma"
    chunks = chunk_text(source, max_chars=8, overlap=0)
    assert_invariants(source, chunks, 8)


def test_unicode_and_emoji_offsets():
    source = "नमस्ते दुनिया। यह एक वाक्य है। 🙂🙂 दूसरा वाक्य।"
    chunks = chunk_text(source, max_chars=20, overlap=5)
    assert_invariants(source, chunks, 20)


def test_india_style_prose_is_not_mangled():
    source = (
        "The invoice totals ₹1,24,500. GST at 18% adds ₹22,410. "
        "The balance due is ₹1,46,910 by 15/12/2026."
    )
    chunks = chunk_text(source, max_chars=60, overlap=0)
    assert all(chunk.text in source for chunk in chunks)
    assert "₹1,24,500." in chunks[0].text


# --------------------------------------------------------------------------
# Determinism and ordering
# --------------------------------------------------------------------------


def test_chunking_is_deterministic():
    first = chunk_text(PARAGRAPHS, max_chars=55, overlap=15)
    second = chunk_text(PARAGRAPHS, max_chars=55, overlap=15)
    assert first == second


def test_indexes_are_sequential():
    chunks = chunk_text(PARAGRAPHS, max_chars=40, overlap=10)
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))


def test_chunks_are_in_document_order():
    chunks = chunk_text(PARAGRAPHS, max_chars=40, overlap=10)
    starts = [chunk.start for chunk in chunks]
    assert starts == sorted(starts)


def test_input_is_not_mutated():
    source = PARAGRAPHS
    before = str(source)
    chunk_text(source, max_chars=40, overlap=10)
    assert source == before


# --------------------------------------------------------------------------
# Randomised invariants
# --------------------------------------------------------------------------


FUZZ_WORDS = [
    "alpha", "beta.", "gamma!", "delta?", "Dr.", "3.14", "e.g.", "x" * 30,
    "```py", "code()", "```", "-", "item", "ñ", "🙂", "U.S.", "1234567890",
]


def _random_document(rng, length):
    parts = []
    for _ in range(length):
        roll = rng.random()
        if roll < 0.10:
            parts.append("\n\n")
        elif roll < 0.20:
            parts.append("\n")
        elif roll < 0.25:
            parts.append("  \t ")
        else:
            parts.append(rng.choice(FUZZ_WORDS) + " ")
    return "".join(parts)


def test_random_documents_keep_every_invariant():
    rng = random.Random(20261112)
    for _ in range(150):
        source = _random_document(rng, rng.randint(1, 120))
        max_chars = rng.randint(1, 100)
        overlap = rng.randint(0, max_chars - 1)
        min_chars = rng.randint(0, max_chars)
        chunks = chunk_text(
            source, max_chars=max_chars, overlap=overlap, min_chars=min_chars
        )
        assert_invariants(source, chunks, max_chars)


def test_random_documents_reassemble_without_losing_content():
    rng = random.Random(7)
    for _ in range(50):
        source = _random_document(rng, rng.randint(5, 60))
        max_chars = rng.randint(8, 60)
        chunks = chunk_text(source, max_chars=max_chars, overlap=0)
        rebuilt = " ".join(chunk.text for chunk in chunks)
        for word in source.split():
            if len(word) <= max_chars:  # longer tokens are hard-split by design
                assert word in rebuilt


# --------------------------------------------------------------------------
# split_sentences
# --------------------------------------------------------------------------


def test_split_sentences_basic():
    assert split_sentences("One. Two! Three?") == ["One.", "Two!", "Three?"]


def test_split_sentences_single_sentence():
    assert split_sentences("Just one sentence") == ["Just one sentence"]


def test_split_sentences_empty():
    assert split_sentences("") == []


def test_split_sentences_whitespace_only():
    assert split_sentences("   \n\t ") == []


@pytest.mark.parametrize("text", ["Mr. Smith", "Mrs. Rao", "Dr. Verma", "Prof. Iyer"])
def test_split_sentences_keeps_titles(text):
    assert split_sentences(f"{text} arrived. Then left.") == [
        f"{text} arrived.",
        "Then left.",
    ]


def test_split_sentences_keeps_latin_abbreviations():
    assert split_sentences("Use e.g. this one. Or i.e. that.") == [
        "Use e.g. this one.",
        "Or i.e. that.",
    ]


def test_split_sentences_keeps_etc():
    assert split_sentences("Fruit, nuts, etc. are sold here. Cheaply.") == [
        "Fruit, nuts, etc. are sold here.",
        "Cheaply.",
    ]


def test_split_sentences_keeps_country_initials():
    assert split_sentences("The U.S. market grew. India too.") == [
        "The U.S. market grew.",
        "India too.",
    ]


def test_split_sentences_keeps_person_initials():
    assert split_sentences("J. K. Rowling wrote it. I read it.") == [
        "J. K. Rowling wrote it.",
        "I read it.",
    ]


def test_split_sentences_keeps_decimals():
    assert split_sentences("It cost 3.14 rupees. Then more.") == [
        "It cost 3.14 rupees.",
        "Then more.",
    ]


def test_split_sentences_keeps_domains_and_versions():
    assert split_sentences("Visit example.com today. Use v1.2.3 only.") == [
        "Visit example.com today.",
        "Use v1.2.3 only.",
    ]


def test_split_sentences_handles_closing_quotes():
    assert split_sentences('He said "Go." Then left.') == ['He said "Go."', "Then left."]


def test_split_sentences_handles_ellipsis():
    assert split_sentences("Wait... then go. Fine.") == ["Wait...", "then go.", "Fine."]


def test_split_sentences_keeps_ellipsis_without_trailing_space():
    assert split_sentences("Wait...then go.") == ["Wait...then go."]


def test_split_sentences_handles_question_and_exclamation():
    assert split_sentences("Really? Yes! Done.") == ["Really?", "Yes!", "Done."]


def test_split_sentences_strips_whitespace():
    assert split_sentences("  One.   Two.  ") == ["One.", "Two."]


def test_split_sentences_across_newlines():
    assert split_sentences("One.\nTwo.\n\nThree.") == ["One.", "Two.", "Three."]


def test_split_sentences_rejects_non_text():
    with pytest.raises(ChunkingError):
        split_sentences(42)


def test_abbreviations_set_is_lowercase():
    assert all(word == word.lower() for word in ABBREVIATIONS)
    assert "dr" in ABBREVIATIONS


# --------------------------------------------------------------------------
# estimate_tokens
# --------------------------------------------------------------------------


def test_estimate_tokens_empty():
    assert estimate_tokens("") == 0


def test_estimate_tokens_exact_multiple():
    assert estimate_tokens("a" * 40) == 10


def test_estimate_tokens_rounds_up():
    assert estimate_tokens("a" * 41) == 11


def test_estimate_tokens_custom_ratio():
    assert estimate_tokens("a" * 40, chars_per_token=2) == 20


def test_estimate_tokens_default_ratio_constant():
    assert DEFAULT_CHARS_PER_TOKEN == 4


def test_estimate_tokens_rejects_bad_ratio():
    with pytest.raises(ChunkingError, match="chars_per_token"):
        estimate_tokens("abc", chars_per_token=0)


def test_estimate_tokens_rejects_boolean_ratio():
    with pytest.raises(ChunkingError, match="chars_per_token"):
        estimate_tokens("abc", chars_per_token=True)


def test_estimate_tokens_rejects_non_text():
    with pytest.raises(ChunkingError, match="must be a str"):
        estimate_tokens(None)


# --------------------------------------------------------------------------
# Chunk
# --------------------------------------------------------------------------


def test_chunk_properties():
    chunk = Chunk(text="hello", index=0, start=2, end=7, overlap=1)
    assert chunk.char_count == 5
    assert len(chunk) == 5
    assert chunk.token_estimate == 2
    assert chunk.is_continuation is True


def test_chunk_as_dict_round_trips_fields():
    chunk = Chunk(text="hello", index=3, start=2, end=7, overlap=1)
    payload = chunk.as_dict()
    assert payload["index"] == 3
    assert payload["start"] == 2
    assert payload["end"] == 7
    assert payload["overlap"] == 1
    assert payload["char_count"] == 5
    assert payload["token_estimate"] == 2
    assert payload["text"] == "hello"


def test_chunk_is_frozen():
    chunk = Chunk(text="hello", index=0, start=0, end=5)
    with pytest.raises(Exception):
        chunk.text = "bye"


def test_chunk_repr_is_short():
    chunk = Chunk(text="x" * 100, index=0, start=0, end=100)
    rendered = repr(chunk)
    assert "index=0" in rendered
    assert len(rendered) < 120


def test_chunk_defaults_to_zero_overlap():
    assert Chunk(text="hi", index=0, start=0, end=2).overlap == 0


# --------------------------------------------------------------------------
# iter_chunks
# --------------------------------------------------------------------------


def test_iter_chunks_matches_chunk_text():
    eager = chunk_text(PARAGRAPHS, max_chars=50, overlap=10)
    lazy = list(iter_chunks(PARAGRAPHS, max_chars=50, overlap=10))
    assert lazy == eager


def test_iter_chunks_is_a_generator():
    result = iter_chunks("hello world")
    assert hasattr(result, "__next__")
    assert list(result)[0].text == "hello world"


def test_iter_chunks_on_empty_text():
    assert list(iter_chunks("")) == []


# --------------------------------------------------------------------------
# Defaults and packaging
# --------------------------------------------------------------------------


def test_default_constants():
    assert DEFAULT_MAX_CHARS == 1200
    assert DEFAULT_OVERLAP == 150
    assert DEFAULT_OVERLAP < DEFAULT_MAX_CHARS


def test_default_overlap_shrinks_with_max_chars():
    source = "alpha beta gamma delta epsilon zeta eta theta iota"
    chunks = chunk_text(source, max_chars=12)
    assert chunks
    assert all(chunk.char_count <= 12 for chunk in chunks)
    assert any(chunk.overlap > 0 for chunk in chunks)


def test_default_overlap_is_capped_at_the_constant():
    chunks = chunk_text("alpha beta gamma", max_chars=DEFAULT_MAX_CHARS)
    assert chunks[0].overlap == 0


def test_defaults_are_used_when_arguments_are_omitted():
    source = "word " * 600
    chunks = chunk_text(source)
    assert len(chunks) > 1
    assert all(chunk.char_count <= DEFAULT_MAX_CHARS for chunk in chunks)


def test_all_public_names_are_exported():
    for name in text_chunker.__all__:
        assert hasattr(text_chunker, name)


def test_module_imports_only_the_standard_library():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "text_chunker.py")
    with open(os.path.normpath(path), encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    assert roots <= set(sys.stdlib_module_names)
