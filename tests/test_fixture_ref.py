import pytest

from pytest_autofixture import fixture_ref, let


class Office:
    def __init__(self, name):
        self.name = name


# `name` comes from tests/conftest.py
name: str = fixture_ref()
office: Office = fixture_ref()
client: Office = fixture_ref()
license: str = fixture_ref()
greeting: str = fixture_ref()
role: str = fixture_ref()
missing: str = fixture_ref()

let.office = lambda: Office(name)


@pytest.fixture(name="client")
def client_fixture():
    return Office(f"{office.name} client")


@pytest.fixture(name="license")
def license_fixture():
    return "MIT"


@pytest.fixture
def greets_license():
    return f"hi {license}"


let.greeting = lambda: f"hi {name}"


def test_resolves_in_tests_fixtures_and_lets():
    assert name == "conftest"
    assert office.name == "conftest"
    assert client.name == "conftest client"
    assert greeting == "hi conftest"


def test_beats_a_builtin_of_the_same_name(greets_license):
    assert license == "MIT"
    assert greets_license == "hi MIT"


def test_beats_a_builtin_when_read_dynamically():
    class Package:
        terms = license

    assert Package.terms == "MIT"
    assert eval("license") == "MIT"


class TestOverride:
    let.name = "class"

    def test_override_reaches_outer_fixture(self):
        assert client.name == "class client"


@pytest.mark.parametrize("role", ["admin", "owner"])
def test_parametrized():
    assert role in ("admin", "owner")


def test_monkeypatched_global_wins(monkeypatch):
    monkeypatch.setitem(globals_of_module(), "role", "patched")
    assert role == "patched"


def globals_of_module():
    return globals()


def test_no_such_fixture():
    with pytest.raises(NameError, match="no fixture by that name"):
        missing  # noqa: B018


def test_let_forgotten_lambda():
    with pytest.raises(TypeError, match="use a lambda"):

        class _:
            let.user = [globals_of_module()["role"]]


def helper(read):
    return read(role)


@pytest.mark.parametrize("read", [bool, str, "{}".format, lambda value: value.upper()])
def test_helpers_fail_rather_than_use_the_placeholder(read):
    with pytest.raises((NameError, AttributeError), match="only in a test or fixture"):
        helper(read)
