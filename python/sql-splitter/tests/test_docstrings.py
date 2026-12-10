"""The examples in the module docstrings must be true, so run them as tests."""

import doctest

import sql_splitter


def test_module_docstrings():
    failures, attempted = doctest.testmod(sql_splitter, verbose=False)
    assert attempted > 0
    assert failures == 0
