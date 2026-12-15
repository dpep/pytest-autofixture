# pytester restores sys.modules after each in-process run, and a re-imported
# unittest.mock breaks pytest's detection of mock.patch arguments
import unittest.mock  # noqa: F401

import pytest

pytest_plugins = ["pytester"]


@pytest.fixture
def name():
    return "conftest"


@pytest.fixture
def role():
    return "guest"
