import pytest


@pytest.fixture
def stub(pytester):
    """Generate the stub and return its lines, without the header."""

    def stub(*args):
        result = pytester.runpytest("--autofixture-stub", *args)
        assert result.ret == 0, result.stdout.str()
        return (pytester.path / "__builtins__.pyi").read_text().splitlines()[2:]

    return stub


def test_types_come_from_return_annotations(pytester, stub):
    pytester.makeconftest("""
        from __future__ import annotations

        import contextlib
        from collections.abc import Iterator
        from typing import TYPE_CHECKING, Literal

        import pytest

        if TYPE_CHECKING:
            from decimal import Decimal

        class Office:
            pass

        @pytest.fixture
        def office() -> Office: ...

        @pytest.fixture
        def quoted() -> "list[Office]": ...

        @pytest.fixture
        def literal() -> Literal["Office"]: ...

        @pytest.fixture
        def type_checking_only() -> Decimal | None: ...

        @pytest.fixture
        def yielded() -> Iterator[dict[str, Office]]:
            yield {}

        @pytest.fixture
        def returned_iterator() -> Iterator[str]: ...

        @pytest.fixture
        @contextlib.contextmanager
        def context() -> Iterator[Office]:
            yield

        @pytest.fixture(name="renamed")
        def some_function() -> int: ...

        @pytest.fixture
        def unannotated(): ...
    """)
    assert stub() == [
        "from typing import Any",
        "",
        "import conftest as _conftest",
        "",
        "context: Any",
        "literal: _conftest.Literal['Office']",
        "office: _conftest.Office",
        "quoted: list[_conftest.Office]",
        "renamed: int",
        "returned_iterator: _conftest.Iterator[str]",
        "type_checking_only: _conftest.Decimal | None",
        "unannotated: Any",
        "yielded: dict[str, _conftest.Office]",
    ]


def test_overrides_must_agree(pytester, stub):
    pytester.makepyfile(
        models="""
        class User: ...
        """,
        test_it="""
        import pytest
        from models import User

        @pytest.fixture
        def user() -> User: ...

        @pytest.fixture
        def role() -> str: ...

        class TestIt:
            class Local: ...

            @pytest.fixture
            def user(self) -> User: ...

            @pytest.fixture
            def role(self) -> None: ...

            @pytest.fixture
            def local(self) -> Local: ...

            def test_it(self): ...
        """,
        test_other="""
        import pytest
        from models import User

        @pytest.fixture
        def user() -> User: ...
        """,
    )
    assert stub()[-3:] == ["local: Any", "role: Any", "user: _test_it.User"]


def test_lets(pytester, stub):
    pytester.makepyfile("""
        import pytest
        from pytest_autofixture import let

        class User: ...

        let.role = "member"
        let.items = []
        let.user = User()
        let.model = User
        let.computed = lambda: role.upper()
        let.unset = None

        @pytest.fixture
        def overridden() -> str: ...

        class TestIt:
            let.overridden = "let"

            def test_it(self): ...
    """)
    assert stub()[-7:] == [
        "computed: Any",
        "items: list",
        "model: Any",
        "overridden: str",
        "role: str",
        "unset: Any",
        "user: _test_lets.User",
    ]


def test_names(pytester, stub):
    """Plugins' fixtures and parametrized names are listed only if read bare."""
    pytester.makepyfile("""
        import pytest

        @pytest.fixture
        def unused() -> int: ...

        @pytest.fixture
        def license() -> str: ...

        @pytest.fixture(name="not-a-name")
        def unreadable() -> str: ...

        @pytest.fixture
        def home() -> str:
            return str(tmp_path)

        @pytest.mark.parametrize("n, declared", [(1, 2)])
        def test_it(declared, capsys):
            assert n
            assert request.node
            typo
    """)
    names = [line.split(":")[0] for line in stub()[-5:]]
    assert names == ["home", "n", "request", "tmp_path", "unused"]


def test_module_paths(pytester, stub):
    """Modules are named by path from the root, where type checkers look."""
    source = """
        import pytest

        class Office: ...

        @pytest.fixture
        def {}() -> Office: ...
    """
    for path, name in [("tests/unit", "office"), ("tests/not-importable", "hidden")]:
        directory = pytester.path / path
        directory.mkdir(parents=True)
        pytester.makepyfile(conftest=source.format(name)).rename(directory / "conftest.py")
        (directory / f"test_{name}.py").write_text("def test_it(): ...")
    assert stub()[2:] == [
        "import tests.unit.conftest as _tests_unit_conftest",
        "",
        "hidden: Any",
        "office: _tests_unit_conftest.Office",
    ]


def test_runs_nothing_and_reports_for_ruff(pytester):
    pytester.makepyfile("""
        import pytest

        @pytest.fixture
        def office(): ...

        def test_it():
            raise SystemError("ran")

        @pytest.mark.skip
        def test_deselected():
            tmp_path
    """)
    result = pytester.runpytest("--autofixture-stub", "-k", "test_it")
    assert result.ret == 0
    result.stdout.fnmatch_lines(
        ["wrote __builtins__.pyi (2 names)", 'for ruff: builtins = [[]"office", "tmp_path"]']
    )


def test_keeps_the_stub_when_the_suite_is_incomplete(pytester):
    stub = pytester.path / "__builtins__.pyi"
    pytester.makepyfile(test_ok="def test_it(): ...", test_broken="import nope")

    result = pytester.runpytest("--autofixture-stub")
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    assert not stub.exists()

    result = pytester.runpytest("--autofixture-stub", "test_ok.py")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*run it on directories*"])
    assert not stub.exists()


def test_testpaths_can_name_files(pytester, stub):
    pytester.makeini("""
        [pytest]
        testpaths = test_it.py
    """)
    pytester.makepyfile(
        test_it="""
        import pytest

        @pytest.fixture
        def office() -> int: ...

        def test_it(): ...
        """
    )
    assert stub()[-1] == "office: int"


def test_keeps_a_handwritten_stub(pytester):
    stub = pytester.path / "__builtins__.pyi"
    stub.write_text("mine: int\n")
    pytester.makepyfile("def test_it(): ...")
    result = pytester.runpytest("--autofixture-stub")
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    assert stub.read_text() == "mine: int\n"
