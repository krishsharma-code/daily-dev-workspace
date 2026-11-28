"""Runnable demo for text_wrap: columns, wrapping and truncation.

    python example.py

Prints nothing that depends on your terminal width — every frame is 40 columns
wide, so the output reads the same wherever you run it.
"""

from text_wrap import display_width, fill, truncate, wrap

RULE = "=" * 40


def section(title):
    print(title)
    print("-" * len(title))


def frame(lines, width=40):
    """Draw lines inside a box, so a wrong column count is obvious."""
    print("+" + "-" * width + "+")
    for line in lines:
        pad = width - display_width(line)
        print("|" + line + " " * max(pad, 0) + "|")
    print("+" + "-" * width + "+")


def main():
    print(RULE)
    print("text-wrap: measuring and cutting text in terminal columns")
    print(RULE)

    section("1. len() is not the width a terminal draws")
    samples = [
        ("plain ascii", "hello"),
        ("cjk", "日本語"),
        ("combining accent", "cafe\u0301"),
        ("emoji", "👍"),
        ("ansi colour", "\x1b[31mred\x1b[0m"),
    ]
    for label, text in samples:
        print(f"  {label:<18} len={len(text):<3} columns={display_width(text)}")

    section("2. Wrapping to a column budget")
    paragraph = (
        "A terminal counts columns, not characters. Wrap on len() and a line "
        "of Japanese text runs off the edge, while a line of colour escapes "
        "looks short but is not."
    )
    frame(wrap(paragraph, 40))

    section("3. Indented wrapping, for quotes and list items")
    frame(wrap(paragraph, 40, initial_indent="- ", subsequent_indent="  "))

    section("4. A word wider than the line")
    print("  break_long_words=True (default):")
    for line in wrap("https://example.com/a/very/long/path", 20):
        print(f"    {line!r}")
    print("  break_long_words=False (copyable):")
    for line in wrap("https://example.com/a/very/long/path", 20, break_long_words=False):
        print(f"    {line!r}")

    section("5. Truncation, three ways")
    long_title = "Refactor the payment reconciliation pipeline"
    for position in ("end", "start", "middle"):
        print(f"  {position:<7} {truncate(long_title, 30, position=position)!r}")
    print()
    print("  middle is what file paths want:")
    path = "/home/krish/projects/daily-dev-workspace/python/text-wrap/text_wrap.py"
    print(f"    {truncate(path, 40, position='middle')}")

    section("6. Wide characters are never cut in half")
    print(f"  {'日本語テキスト':<12} -> {truncate('日本語テキスト', 4)!r}"
          f"  ({display_width(truncate('日本語テキスト', 4))} columns)")

    section("7. Colour survives a line break")
    styled = "\x1b[31m" + "red red red red" + "\x1b[0m"
    for line in wrap(styled, 8):
        print("  " + line.replace("\x1b", "\\e") + "   <- escape codes shown")
    print()
    print("  Every line re-opens the colour and closes it again, so the")
    print("  style cannot bleed into whatever you print next.")

    section("8. fill() for the common case")
    print(fill("Print it and forget it: fill() is wrap() joined with newlines.", 34))

    section("9. Bad input is rejected loudly")
    for label, call in [
        ("width=0", lambda: wrap("abc", 0)),
        ("width=True", lambda: wrap("abc", True)),
        ("indent >= width", lambda: wrap("abc", 4, initial_indent="    ")),
        ("position='left'", lambda: truncate("abc", 2, position="left")),
    ]:
        try:
            call()
        except (ValueError, TypeError) as error:
            print(f"  {label:<17} {type(error).__name__}: {error}")


if __name__ == "__main__":
    main()
