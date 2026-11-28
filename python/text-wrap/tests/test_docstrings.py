"""The examples in the module docstrings must be true, so run them as tests."""

import doctest

import text_wrap


def test_module_docstrings():
    failures, attempted = doctest.testmod(text_wrap, verbose=False)
    assert attempted > 0
    assert failures == 0
