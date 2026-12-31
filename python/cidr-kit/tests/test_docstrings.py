"""The examples in the module docstrings must be true, so run them as tests."""

import doctest

import cidr_kit


def test_module_docstrings():
    failures, attempted = doctest.testmod(cidr_kit, verbose=False)
    assert attempted > 0
    assert failures == 0
