import builtins
import types

import pytest

# `name` comes from tests/conftest.py, which also defines a `role` this module overrides


@pytest.fixture
def role():
    return "member"


@pytest.fixture
def user():
    return f"{name}:{role}"


@pytest.fixture
def resource():
    yield user


def test_conftest_fixture():
    assert name == "conftest"


def test_module_overrides_conftest():
    assert role == "member"


def test_fixture_bodies():
    assert user == "conftest:member"
    assert resource == "conftest:member"


class TestOverride:
    @pytest.fixture
    def name(self):
        return "class"

    @pytest.fixture
    def role(self):
        return "admin"

    @pytest.fixture
    def badge(self):
        return f"{type(self).__name__}:{user}"

    def test_class_overrides_conftest(self):
        assert name == "class"

    def test_inner_override_reaches_outer_fixture(self):
        assert user == "class:admin"

    def test_method_fixture(self):
        assert badge == "TestOverride:class:admin"


@pytest.mark.parametrize("role", ["admin", "owner"])
def test_parametrize_a_bare_name():
    assert user == f"conftest:{role}"


# edge cases


@pytest.fixture
def one():
    return 1


@pytest.fixture
def two():
    return 2


@pytest.fixture
def three(one, two):
    return one + two


@pytest.fixture
def zero():
    return 0


def helper():
    return name


def test_explicit(one):
    assert one == 1


def test_implicit():
    assert one == 1
    assert three == 3


def test_unknown_name_is_still_a_name_error():
    with pytest.raises(NameError, match="no_such_thing"):
        no_such_thing


def test_falsy_values():
    assert zero == 0


def test_nested_scopes():
    assert (lambda: one)() == 1
    assert list(one for _ in range(1)) == [1]


def test_helpers_do_not_see_fixtures():
    assert name  # resolved for the test itself
    with pytest.raises(NameError):
        helper()


def test_attribute_named_like_a_fixture():
    obj = types.SimpleNamespace(one="attr")
    assert obj.one == "attr"


def test_patched_builtin(monkeypatch):
    monkeypatch.setattr(builtins, "input", lambda: "typed")
    assert input() == "typed"


def test_builtin_fixtures():
    tmp_path.joinpath("x").write_text("hi")


@pytest.mark.parametrize("x, y", [(1, 2)])
def test_parametrize_several_bare_names():
    assert (x, y) == (1, 2)


@pytest.fixture
def rounded():
    return format(1.5, ".0f")


# parametrized names belong to the test, like arguments: they beat builtins and
# module globals in the test body, and fixture bodies keep the real ones
@pytest.mark.parametrize("format", ["admin"])
def test_parametrize_shadows_builtins():
    assert format == "admin"
    assert rounded == "2"


@pytest.mark.parametrize("types", ["admin"])
def test_parametrize_shadows_module_globals():
    assert types == "admin"


def test_bytecode_scan_matches_dis():
    import dis
    import types

    import pytest_autofixture

    def expected(code):
        names = {
            i.argval
            for i in dis.get_instructions(code)
            if i.opname in ("LOAD_GLOBAL", "LOAD_NAME", "LOAD_FROM_DICT_OR_GLOBALS")
        }
        for const in code.co_consts:
            if isinstance(const, types.CodeType):
                names |= expected(const)
        return names

    source = "\n".join(f"v{i} = 1" for i in range(300)) + (
        "\ndef f():\n    class C:\n        x: v299\n    return v298, len\n"
    )
    module = compile(source, "<scan>", "exec")
    for code in [
        module,
        *(
            c.__code__
            for c in vars(pytest_autofixture).values()
            if isinstance(c, types.FunctionType)
        ),
    ]:
        assert pytest_autofixture._read_names(code) == expected(code)
