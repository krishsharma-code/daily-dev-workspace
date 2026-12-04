"""The examples in the module docstrings must be true, so run them as tests."""

import doctest

import ulid_kit


def test_module_docstrings():
    failures, attempted = doctest.testmod(ulid_kit, verbose=False)
    assert attempted > 0
    assert failures == 0
