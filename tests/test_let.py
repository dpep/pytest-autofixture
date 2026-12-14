import threading
import types

import pytest

from pytest_autofixture import let

# `name` comes from tests/conftest.py

let.greeting = lambda: f"hi {name}"
let.shout = lambda: greeting.upper()
let.answer = 42
let.model = dict


def test_let():
    assert greeting == "hi conftest"
    assert shout == "HI CONFTEST"


def test_let_constants():
    assert answer == 42
    assert model is dict


def test_let_as_parameter(greeting):
    assert greeting == "hi conftest"


events = []


@pytest.fixture
def recorded():
    events.append("recorded")


let.tagged = lambda name: f"{name} {role}"
let.after_recorded = lambda recorded: list(events)


def test_let_lambda_parameters_are_fixtures():
    assert tagged == "conftest guest"


def test_let_lambda_parameter_runs_first():
    events.clear()
    assert after_recorded == ["recorded"]


@pytest.mark.parametrize(
    "factory", [lambda x=1: x, lambda *args: args, lambda **kwargs: kwargs, lambda x, /: x]
)
def test_let_lambda_parameters_must_name_fixtures(factory):
    with pytest.raises(TypeError, match="parameters are fixtures"):

        class _:
            let.bad = factory


def test_let_outside_module_or_class():
    with pytest.raises(TypeError, match="module or class"):
        let.bad = 1


class TestLet:
    let.name = "let"

    def test_override_reaches_outer_let(self):
        assert shout == "HI LET"


class SharedRole:
    @pytest.fixture
    def role(self):
        return "member"

    def test_role(self):
        assert role == self.expected


class TestLetOverridesInherited(SharedRole):
    expected = "admin"
    let.role = "admin"


def helper():
    return answer


def test_helpers_do_not_see_lets():
    assert answer  # resolved for the test itself
    with pytest.raises(NameError):
        helper()


class TestLetCopies:
    let.items = [[]]
    let.box = types.SimpleNamespace(tags=[])

    # each test mutates, so a shared value would fail whichever runs second
    def test_first(self):
        items[0].append(1)
        box.tags.append(1)
        assert items == [[1]]
        assert box.tags == [1]

    def test_second(self):
        items[0].append(1)
        box.tags.append(1)
        assert items == [[1]]
        assert box.tags == [1]


def test_let_uncopyable():
    with pytest.raises(TypeError, match="use a lambda"):

        class _:
            let.lock = threading.Lock()


def test_let_module_global_name():
    with pytest.raises(TypeError, match="module global"):

        class _:
            let.threading = 5


def test_let_builtin_name():
    with pytest.raises(TypeError, match="builtin"):

        class _:
            let.id = 5


class TestLetBuildsOnOuter:
    let.name = lambda: name.upper()

    def test_wraps_outer_value(self):
        assert name == "CONFTEST"
