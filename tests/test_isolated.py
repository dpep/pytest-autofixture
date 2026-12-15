# behavior that needs its own pytest session: state across tests,
# expected failures, and hooks that would affect the whole suite
import sys

import pytest

CONFTEST = """
        import itertools
        import pytest

        LOG = []
        _count = itertools.count(1)

        @pytest.fixture
        def counter():
            return next(_count)

        @pytest.fixture
        def name():
            return "conftest"
"""


@pytest.fixture
def run(pytester):
    def run(source, conftest=""):
        pytester.makeconftest(CONFTEST + conftest)
        pytester.makepyfile(source)
        return pytester.runpytest()

    return run


def test_fresh_value_per_test(run):
    result = run("""
        def test_1():
            assert counter == 1

        def test_2():
            assert counter == 2

        def test_explicit_param_is_not_stale(counter):
            assert counter == 3

        def test_memoized_within_a_test():
            assert counter == counter
    """)
    result.assert_outcomes(passed=4)


def test_lazy_setup_and_teardown(run):
    result = run("""
        import pytest
        from conftest import LOG

        @pytest.fixture
        def resource():
            LOG.append("setup")
            yield "r"
            LOG.append("teardown")

        def test_untaken_branch_skips_setup():
            if False:
                resource
            assert LOG == []

        def test_uses_it():
            assert resource == "r"

        def test_torn_down():
            assert LOG == ["setup", "teardown"]
    """)
    result.assert_outcomes(passed=3)


def test_respects_scope(run):
    result = run("""
        import itertools
        import pytest

        _count = itertools.count()

        @pytest.fixture(scope="session")
        def session_value():
            return next(_count)

        def test_1():
            assert session_value == 0

        def test_2():
            assert session_value == 0
    """)
    result.assert_outcomes(passed=2)


def test_missing_dependency_reports_the_dependency(run):
    result = run("""
        import pytest

        @pytest.fixture
        def broken(not_a_fixture):
            return 1

        def test_broken():
            broken
    """)
    result.assert_outcomes(errors=0, failed=1)
    result.stdout.fnmatch_lines(["*fixture 'not_a_fixture' not found*"])


def test_key_error_in_fixture_is_reported(run):
    result = run("""
        import pytest

        @pytest.fixture
        def config():
            return {}["db"]

        @pytest.fixture
        def client():
            return config

        def test_direct():
            config

        def test_through_fixture():
            client
    """)
    result.assert_outcomes(failed=2)
    result.stdout.fnmatch_lines(["*KeyError: 'db'*"])
    result.stdout.no_fnmatch_line("E *NameError*")


def test_fixture_body_teardown(run):
    result = run("""
        import pytest
        from conftest import LOG

        @pytest.fixture
        def resource():
            yield name
            LOG.append(f"teardown {name}")

        def test_uses_it():
            assert resource == "conftest"

        def test_torn_down():
            assert LOG == ["teardown conftest"]
    """)
    result.assert_outcomes(passed=2)


def test_first_lookup_during_teardown_reports_pytests_error(run):
    result = run("""
        import pytest

        SETUPS = []

        @pytest.fixture
        def late():
            SETUPS.append("late")

        @pytest.fixture
        def resource():
            yield
            late

        def test_uses_it():
            resource

        def test_refused_fixture_never_ran():
            assert SETUPS == []
    """)
    result.assert_outcomes(passed=2, errors=1)
    result.stdout.fnmatch_lines(["*not available during teardown*"])
    result.stdout.no_fnmatch_line("*AssertionError*")


def test_fixture_bodies_respect_scope(run):
    result = run("""
        import pytest

        @pytest.fixture(scope="session")
        def wide():
            return counter

        def test_scope_mismatch():
            wide
    """)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*ScopeMismatch*"])


def test_fixture_bodies_under_other_wrappers(run):
    # mirrors pytest-asyncio, which wraps fixturedef.func and loads after us
    result = run(
        """
        import pytest

        @pytest.fixture
        def greeting():
            return f"hi {name}"

        def test_it():
            assert greeting == "hi conftest"
        """,
        conftest="""
        @pytest.hookimpl(wrapper=True)
        def pytest_fixture_setup(fixturedef, request):
            inner = fixturedef.func
            fixturedef.func = lambda *args, **kwargs: inner(*args, **kwargs)
            try:
                return (yield)
            finally:
                fixturedef.func = inner
        """,
    )
    result.assert_outcomes(passed=1)


def test_decorated_tests(run):
    result = run("""
        import functools
        import types
        import unittest
        from unittest import mock

        import pytest

        @pytest.fixture
        def local():
            return 1

        def override(test):
            # the shape of Django's override_settings
            @functools.wraps(test)
            def inner(*args, **kwargs):
                return test(*args, **kwargs)

            return inner

        @mock.patch("os.getcwd")
        def test_local_fixture(getcwd):
            assert local == 1

        @override
        @mock.patch("os.getcwd", return_value="/patched")
        @mock.patch("os.getpid", return_value=0)
        def test_stacked(getpid, getcwd):
            import os

            assert (os.getcwd(), os.getpid()) == ("/patched", 0)
            assert name == "conftest"

        @pytest.mark.parametrize("value", [1, 2])
        @mock.patch("os.getcwd")
        def test_parametrized(getcwd):
            assert value in (1, 2)

        class TestMethods:
            @mock.patch("os.getcwd")
            def test_method(self, getcwd):
                assert local == 1

        test_aliased = test_local_fixture

        @mock.patch("os.getcwd")
        def test_explicit_params(getcwd, local):
            assert local == 1

        @mock.patch("os.getcwd")
        def test_fails(getcwd):
            assert name == "other"

        def annotated(test):
            @functools.wraps(test)
            def inner(*args, **kwargs):
                assert test.__annotations__ == {"return": None}
                return test(*args, **kwargs)

            return inner

        @annotated
        def test_annotations() -> None:
            assert local == 1

        def returns_int(test):
            @functools.wraps(test)
            def inner(*args, **kwargs):
                assert test.__annotations__ == {"return": int}
                return test(*args, **kwargs)

            return inner

        def assign_annotations(test):
            test.__annotations__ = {"return": int}
            return test

        @returns_int
        @assign_annotations
        def test_assigned_annotations():
            assert local == 1

        def skip_on_ci(test):
            @functools.wraps(test)
            def inner(*args, **kwargs):
                pytest.skip("not on ci")
                return test(*args, **kwargs)

            return inner

        @skip_on_ci
        def test_skipped_by_decorator():
            assert local == 1

        @unittest.skip("not yet")
        def test_unittest_skip():
            assert local == 1

        @mock.patch("os.getcwd")
        def test_reads_no_globals(getcwd):
            if getcwd is None:
                return local

        @mock.patch("os.no_such_function")
        def test_patch_error(no_such_function):
            assert local == 1

        def given(test):
            # mimics hypothesis: a generated wrapper named like the test, in its
            # own namespace, with no __wrapped__
            namespace = {"test": test}
            exec(f"def {test.__name__}(*args):\\n    return test(*args)", namespace)
            wrapper = namespace[test.__name__]
            wrapper.hypothesis = types.SimpleNamespace(inner_test=test)
            return wrapper

        @mock.patch("os.getcwd")
        @given
        def test_patch_over_given(getcwd):
            assert local == 1

        def local_given(test):
            # the same, but defined in the test's module
            def wrapper(*args):
                return test(*args)

            wrapper.hypothesis = types.SimpleNamespace(inner_test=test)
            return wrapper

        @mock.patch("os.getcwd")
        @local_given
        def test_patch_over_local_given(getcwd):
            assert local == 1

        class TestAsyncUnittest(unittest.IsolatedAsyncioTestCase):
            async def test_async(self):
                assert name == "conftest"

            @mock.patch("os.getcwd")
            async def test_async_patched(self, getcwd):
                assert name == "conftest"

        class Proxy:
            # like wrapt's proxies, claims to be a function
            def __init__(self, func):
                self.__wrapped__ = func

            @property
            def __class__(self):
                return types.FunctionType

            def __getattr__(self, attr):
                return getattr(self.__wrapped__, attr)

            def __call__(self, *args, **kwargs):
                return self.__wrapped__(*args, **kwargs)

        @mock.patch("os.getcwd")
        @Proxy
        def test_patch_over_proxy(getcwd):
            assert local == 1

        def test_restored_after_failure():
            original = test_fails.__wrapped__
            assert any(c.cell_contents is original for c in test_fails.__closure__)
    """)
    result.assert_outcomes(passed=14, failed=4, skipped=2)
    result.stdout.fnmatch_lines(
        [
            "*test_patch_over_given is wrapped by a decorator*declare 'local' as a parameter*",
            "*test_patch_over_local_given is wrapped*declare 'local' as a parameter*",
            "*test_patch_error - AttributeError*",
        ]
    )


def test_decorated_test_exits(run):
    result = run("""
        import functools

        import pytest

        @pytest.fixture
        def local():
            return 1

        def stop(test):
            @functools.wraps(test)
            def inner(*args, **kwargs):
                pytest.exit("stopping")
                return test(*args, **kwargs)

            return inner

        @stop
        def test_stops():
            assert local == 1

        def test_never_runs():
            pass
    """)
    result.assert_outcomes()
    result.stdout.fnmatch_lines(["*Exit: stopping*"])


def test_decorated_tests_from_another_module(run, pytester):
    pytester.makepyfile(
        shared="""
        import functools

        def override(test):
            @functools.wraps(test)
            def inner(*args, **kwargs):
                return test(*args, **kwargs)

            return inner

        class Mixin:
            @override
            def test_mixin(self):
                assert name == "conftest"
        """
    )
    result = run("""
        from shared import Mixin

        class TestIt(Mixin):
            pass
    """)
    result.assert_outcomes(passed=1)


def test_decorated_fixtures(run, pytester):
    pytester.makepyfile(
        layers="""
        import functools

        def deco(func):
            @functools.wraps(func)
            def wrapper(*args, **kwargs):
                return func(*args, **kwargs)

            return wrapper

        @deco
        def layer():
            try:
                base = level
            except NameError:
                base = ""
            return base + "+"
        """
    )
    result = run(
        """
        import contextlib
        import functools
        import types

        import pytest
        from layers import deco, layer

        @pytest.fixture
        def local():
            return 1

        @pytest.fixture
        @deco
        def wrapped():
            return (local, name)

        def generator_deco(func):
            @functools.wraps(func)
            def wrapper(*args, **kwargs):
                yield from func(*args, **kwargs)

            return wrapper

        @pytest.fixture
        @generator_deco
        def wrapped_generator():
            global STATE
            yield local
            STATE = "torn down"

        @pytest.fixture(name="managed")
        @contextlib.contextmanager
        def _managed():
            yield local

        def make_user():
            return "user"

        def factory_fixture(func):
            # the wrapper is the fixture's body; wraps only copies metadata
            @functools.wraps(func)
            def fixture():
                return (local, func())

            return pytest.fixture(fixture)

        user = factory_fixture(make_user)

        # the same decorated function, building on the conftest's
        level = pytest.fixture(name="level")(layer)

        CALLS = []

        class Proxy:
            # like wrapt's proxies, claims to be a function
            def __init__(self, func):
                self.__wrapped__ = func

            @property
            def __class__(self):
                return types.FunctionType

            def __getattr__(self, attr):
                return getattr(self.__wrapped__, attr)

            def __call__(self, *args, **kwargs):
                CALLS.append(1)
                return self.__wrapped__(*args, **kwargs)

        @pytest.fixture
        @Proxy
        def via_proxy():
            return (local, name)

        def test_fixtures(wrapped, wrapped_generator, managed, user, via_proxy):
            assert wrapped == (1, "conftest")
            assert wrapped_generator == 1
            with managed as value:
                assert value == 1
            assert user == (1, "user")
            assert level == "++"
            assert via_proxy == (1, "conftest")
            assert CALLS == [1]

        def test_generator_teardown_wrote():
            assert STATE == "torn down"

        @Proxy
        def test_proxied():
            assert (local, name) == (1, "conftest")

        @pytest.fixture(scope="module")
        @deco
        def wide():
            return tmp_path

        def test_scope(wide):
            pass
        """,
        conftest="""
        from layers import layer

        level = pytest.fixture(name="level")(layer)
        """,
    )
    result.assert_outcomes(passed=3, errors=1)
    result.stdout.fnmatch_lines(["*ScopeMismatch*"])


def test_unresolvable_decorated_tests(run):
    result = run("""
        import functools
        import types

        import pytest

        from pytest_autofixture import fixture_ref

        @pytest.fixture
        def local():
            return 1

        class Wrapper:
            # calls the test through an attribute, not a closure cell
            def __init__(self, test):
                self.test = test
                functools.update_wrapper(self, test)

            def __call__(self, *args, **kwargs):
                return self.test(*args, **kwargs)

        @Wrapper
        def test_class_wrapper():
            assert local == 1

        @Wrapper
        def test_class_wrapper_would_pass():
            assert local

        def caller(test):
            def call(*args, **kwargs):
                return test(*args, **kwargs)

            return call

        def call_through_another_closure(test):
            call = caller(test)

            @functools.wraps(test)
            def wrapper(*args, **kwargs):
                assert test
                return call(*args, **kwargs)

            return wrapper

        @call_through_another_closure
        def test_other_closure_module_fixture():
            assert local == 1

        @call_through_another_closure
        def test_other_closure_conftest_fixture():
            assert name == "conftest"


        def given(test):
            # mimics hypothesis, which exposes the original but sets no __wrapped__
            def wrapper():
                return test()

            wrapper.hypothesis = types.SimpleNamespace(inner_test=test)
            return wrapper

        @given
        def test_hypothesis_style():
            assert name == "conftest"

        counter: int = fixture_ref()

        @Wrapper
        def test_fixture_ref():
            assert counter
    """)
    result.assert_outcomes(failed=6)
    result.stdout.fnmatch_lines(
        [
            "*test_class_wrapper is wrapped by a decorator*declare 'local' as a parameter*",
            "*test_class_wrapper_would_pass is wrapped*declare 'local' as a parameter*",
            "*test_other_closure_module_fixture is wrapped*declare 'local' as a parameter*",
            "*NameError*",
            "*test_other_closure_conftest_fixture is wrapped by a decorator*",
            "*test_hypothesis_style is wrapped by a decorator*",
            "*test_fixture_ref is wrapped*declare 'counter' as a parameter*",
        ]
    )


def test_recursive_fixture(run):
    result = run("""
        import pytest

        from pytest_autofixture import let

        let.a = lambda b: b
        let.b = lambda a: a

        def test_it():
            assert a

        @pytest.fixture
        def headers():
            # probing for an outer fixture to build on
            try:
                base = headers
            except NameError:
                base = {}
            return {**base, "x": 1}

        def test_probe():
            assert headers == {"x": 1}
    """)
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["*fixture 'a' depends on itself*"])
    result.stdout.no_fnmatch_line("*no fixture by that name*")


def test_non_function_items(run, pytester):
    pytester.makefile(".yaml", spec="")
    result = run(
        """
        def test_it():
            assert name == "conftest"
        """,
        conftest="""
        class YamlItem(pytest.Item):
            def runtest(self):
                pass

        class YamlFile(pytest.File):
            def collect(self):
                yield YamlItem.from_parent(self, name="yaml_item")

        def pytest_collect_file(parent, file_path):
            if file_path.suffix == ".yaml":
                return YamlFile.from_parent(parent, path=file_path)
        """,
    )
    result.assert_outcomes(passed=2)


def test_module_globals_stay_live(run):
    result = run("""
        import sys

        import pytest

        COUNT = 0
        TIMEOUT = 30
        _state = None
        _conn = None

        def set_state():
            global _state
            _state = 1

        @pytest.fixture
        def conn():
            global _conn
            _conn = "open"
            return _conn

        def test_global_write():
            global COUNT
            COUNT += 1

        def test_global_write_persists():
            assert COUNT == 1

        def test_helper_rebinds_a_global():
            set_state()
            assert _state == 1

        def test_fixture_rebinds_a_global(conn):
            assert _conn == "open"

        def test_class_body_in_a_test():
            class Config:
                timeout = TIMEOUT
                who = name

            assert (Config.timeout, Config.who) == (30, "conftest")

        def test_monkeypatch_own_module(monkeypatch):
            monkeypatch.setattr(sys.modules[__name__], "TIMEOUT", 0)
            assert TIMEOUT == 0
            assert name == "conftest"

        @pytest.fixture
        def server():
            global _conn
            yield
            _conn = "closed"

        def test_teardown_writes_a_global(server):
            pass

        def test_teardown_write_persists():
            assert _conn == "closed"

        def test_private_global_write():
            global __private
            __private = 1

        def test_private_global_write_persists():
            assert __private == 1
    """)
    result.assert_outcomes(passed=10)


def test_let_hidden_by_a_later_global(pytester):
    pytester.makepyfile(
        test_module="""
        from pytest_autofixture import let

        let.role = "member"

        def test_it():
            pass

        role = "global"
        """,
        test_class="""
        from pytest_autofixture import let

        class TestIt:
            let.kind = "admin"

            def test_it(self):
                pass

        kind = "global"
        """,
    )
    result = pytester.runpytest()
    result.assert_outcomes(errors=2)
    result.stdout.fnmatch_lines(
        [
            "*let.kind would be hidden by the module global 'kind'",
            "*let.role would be hidden by the module global 'role'",
        ]
    )


def test_let_forgotten_lambda_fails_at_import(run):
    result = run("""
        from pytest_autofixture import let

        let.role = "member"
        let.label = f"role={role}"

        def test_it():
            pass
    """)
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*NameError: name 'role' is not defined*"])


def test_fixture_ref_replacing_a_fixture(run):
    result = run("""
        import pytest
        from pytest_autofixture import fixture_ref

        @pytest.fixture
        def name():
            return "module"

        name: str = fixture_ref()

        def test_it():
            assert name == "module"
    """)
    result.assert_outcomes(errors=1)
    result.stdout.fnmatch_lines(["*'name' = fixture_ref() replaces the fixture*"])


def test_fixture_ref_before_its_fixture(run):
    result = run("""
        import pytest
        from pytest_autofixture import fixture_ref

        name: str = fixture_ref()

        @pytest.fixture
        def name():
            return "module"

        def test_it():
            assert name == "module"
    """)
    result.assert_outcomes(passed=1)


def test_threads_share_one_setup(run):
    result = run("""
        import time
        from concurrent.futures import ThreadPoolExecutor

        import pytest

        @pytest.fixture
        def slow():
            time.sleep(0.05)
            return object()

        def test_threads():
            with ThreadPoolExecutor(4) as pool:
                values = list(pool.map(lambda _: slow, range(4)))
            assert len({id(v) for v in values}) == 1
    """)
    result.assert_outcomes(passed=1)


def test_let_overrides(run, pytester):
    pytester.makepyfile(
        shared="""
        import pytest
        from pytest_autofixture import let

        @pytest.fixture
        def role():
            return "member"

        class Base:
            @pytest.fixture
            def level(self):
                return "member"

        class AdminMixin(Base):
            let.level = "admin"
        """
    )
    result = run("""
        import shared
        from shared import role
        from pytest_autofixture import let

        let.role = "admin"

        # the mixin is reached only through the module, so it's never collected
        class TestMixin(shared.AdminMixin):
            def test_mixin_let_beats_inherited_fixture(self):
                assert level == "admin"

        def test_let_redefines_imported_fixture():
            assert role == "admin"

        class TestDoor:
            def _let_in(self):
                return "welcome"

            def test_other_attributes_left_alone(self):
                assert self._let_in() == "welcome"
    """)
    result.assert_outcomes(passed=3)


def test_thread_in_fixture_setup_can_look_up(run):
    result = run("""
        import threading

        import pytest

        @pytest.fixture
        def port():
            return 8000

        @pytest.fixture
        def server():
            seen = []
            thread = threading.Thread(target=lambda: seen.append(port))
            thread.start()
            thread.join(timeout=2)
            return seen

        def test_server():
            assert server == [8000]
    """)
    result.assert_outcomes(passed=1)


@pytest.mark.skipif(sys.version_info < (3, 15), reason="lazy imports are new in 3.15")
def test_lazy_imports(run):
    result = run("""
        lazy import json

        import pytest

        @pytest.fixture
        def payload():
            return json.dumps({})

        def test_lazy_import():
            assert json.dumps([]) == "[]"
            assert payload == "{}"
    """)
    result.assert_outcomes(passed=1)


def test_mock_patch_in_a_later_run(run):
    result = run("""
        from unittest import mock

        @mock.patch("os.getcwd")
        def test_patched(getcwd):
            assert name == "conftest"
    """)
    result.assert_outcomes(passed=1)


def test_decorators_keep_their_globals_and_identity(run):
    # a function that reads no name only a fixture can answer runs as written
    result = run("""
        import contextlib
        import functools

        import pytest

        MODE = "off"

        def mode():
            return MODE

        def activating(func):
            @functools.wraps(func)
            def wrapper(*args, **kwargs):
                global MODE
                MODE = "on"
                try:
                    return func(*args, **kwargs)
                finally:
                    MODE = "off"

            return wrapper

        @activating
        def test_decorator_write_is_live():
            assert mode() == "on"
            assert name == "conftest"

        @pytest.fixture
        @contextlib.contextmanager
        def maintenance():
            global MODE
            MODE = "maintenance"
            yield
            MODE = "off"

        def test_context_manager_fixture_write_is_live(maintenance):
            with maintenance:
                assert mode() == "maintenance"

        BUILDS = []
        _memo = {}

        def memo(func):
            @functools.wraps(func)
            def wrapper():
                if func not in _memo:
                    _memo[func] = func()
                return _memo[func]

            return wrapper

        @memo
        def expensive():
            BUILDS.append(1)
            return "db"

        db_a = pytest.fixture(name="db_a")(expensive)
        db_b = pytest.fixture(name="db_b")(expensive)

        def test_memoized_once(db_a, db_b):
            assert BUILDS == [1]
    """)
    result.assert_outcomes(passed=3)


def test_decorators_that_call_the_test_again(run):
    result = run("""
        import functools

        import pytest

        @pytest.fixture
        def local():
            return "local"

        SEEN = []

        def retry(test):
            @functools.wraps(test)
            def wrapper(*args, _left=1, **kwargs):
                try:
                    return test(*args, **kwargs)
                except AssertionError:
                    if not _left:
                        raise
                    return wrapper(*args, _left=_left - 1, **kwargs)

            return wrapper

        @retry
        def test_retried():
            SEEN.append((local, name))
            assert len(SEEN) > 1

        def test_retry_saw_values():
            assert SEEN == [("local", "conftest")] * 2

        def sibling(test):
            def call(*args, **kwargs):
                return test(*args, **kwargs)

            @functools.wraps(test)
            def wrapper(*args, **kwargs):
                # shares the cell call reads the test from
                assert test.__name__.startswith("test")
                return call(*args, **kwargs)

            return wrapper

        @sibling
        def test_through_a_sibling_closure():
            assert local == "local"
    """)
    result.assert_outcomes(passed=3)


def test_unreachable_decorated_test_never_runs(run):
    result = run("""
        import types

        import pytest

        @pytest.fixture
        def local():
            return []

        RAN = []

        def given(test):
            # mimics hypothesis, which exposes the original but sets no __wrapped__
            def wrapper():
                return test()

            wrapper.hypothesis = types.SimpleNamespace(inner_test=test)
            return wrapper

        @given
        def test_reads_fixture_object():
            RAN.append(1)
            local.append(1)

        def test_body_never_ran():
            assert RAN == []
    """)
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(["*declare 'local' as a parameter*"])


def test_fixture_errors_are_their_own(run):
    result = run("""
        import pytest

        @pytest.fixture
        def guarded(request):
            try:
                return request.getfixturevalue("missing")
            except pytest.FixtureLookupError:
                assert False, "configure missing"

        def test_it():
            guarded
    """)
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(["*configure missing*"])


def test_teardown_doesnt_replay_setup_writes(run):
    result = run("""
        import pytest

        STATE = "init"

        @pytest.fixture
        def setup_writes():
            global STATE
            STATE = name
            yield

        def test_changes_it(setup_writes):
            global STATE
            STATE = "changed"

        def test_change_stands():
            assert STATE == "changed"
    """)
    result.assert_outcomes(passed=2)


def test_names_read_dynamically(run):
    result = run("""
        from unittest import mock

        import pytest

        @pytest.fixture
        def local():
            return "local"

        def test_eval():
            assert eval("name") == "conftest"
            assert eval("local") == "local"

        @mock.patch("os.getcwd")
        def test_unbound_local_is_its_own(getcwd):
            if False:
                value = 1
            value
    """)
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.no_fnmatch_line("*wrapped by a decorator*")


# decorators, each tried on a test and on a fixture that read a same-module
# fixture and a conftest one by bare name
SHAPES = """
import contextlib
import functools
import types
from unittest import mock


def wraps(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


def patched(func):
    return mock.patch("os.sep", "/")(mock.patch("os.curdir", ".")(func))


class Proxy:
    # like wrapt's proxies, claims to be a function
    def __init__(self, func):
        self.__wrapped__ = func

    @property
    def __class__(self):
        return types.FunctionType

    def __getattr__(self, attr):
        return getattr(self.__wrapped__, attr)

    def __call__(self, *args, **kwargs):
        return self.__wrapped__(*args, **kwargs)


def retry(func):
    @functools.wraps(func)
    def wrapper(*args, _again=True, **kwargs):
        try:
            return func(*args, **kwargs)
        except ZeroDivisionError:
            return wrapper(*args, _again=False, **kwargs)

    return wrapper


def sibling(func):
    def call(*args, **kwargs):
        return func(*args, **kwargs)

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        assert func
        return call(*args, **kwargs)

    return wrapper


def other_closure(func):
    call = sibling(func).__closure__[0].cell_contents

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        assert func
        return call(*args, **kwargs)

    return wrapper


class Instance:
    # keeps the function in an attribute, not a closure
    def __init__(self, func):
        self.func = func
        functools.update_wrapper(self, func)

    def __call__(self, *args, **kwargs):
        return self.func(*args, **kwargs)


def given(func):
    # mimics hypothesis: exposes the function, but sets no __wrapped__
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    wrapper.__name__ = func.__name__
    wrapper.hypothesis = types.SimpleNamespace(inner_test=func)
    return wrapper


def deferred(func):
    # a fixture returning a factory that calls the function later
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return lambda: func(*args, **kwargs)

    return wrapper
"""


def _outcomes(reprec):
    outcomes = {}
    for report in reprec.getreports("pytest_runtest_logreport"):
        name = report.nodeid.split("::")[-1]
        if report.failed:
            text = report.longreprtext
            outcomes[name] = "declare" if "as a parameter" in text else "fails"
        elif report.when == "call":
            outcomes.setdefault(name, report.outcome)
    return outcomes


def test_decorator_shapes(pytester):
    pytester.makepyfile(shapes=SHAPES)
    pytester.makeconftest(CONFTEST)
    source = [
        "import pytest",
        "import shapes",
        "",
        "@pytest.fixture",
        "def local():",
        "    return 1",
    ]
    for shape in [
        "wraps",
        "patched",
        "Proxy",
        "retry",
        "sibling",
        "other_closure",
        "Instance",
        "given",
    ]:
        source += [
            f"@shapes.{shape}",
            f"def test_{shape}():",
            "    assert (local, name) == (1, 'conftest')",
            "@pytest.fixture",
            f"@shapes.{shape}",
            f"def fixture_{shape}():",
            "    return (local, name)",
            f"def test_fixture_{shape}(fixture_{shape}):",
            f"    assert fixture_{shape} == (1, 'conftest')",
        ]
    source += [
        "@pytest.fixture",
        "@shapes.deferred",
        "def fixture_deferred():",
        "    return (local, name)",
        "def test_fixture_deferred(fixture_deferred):",
        "    assert fixture_deferred() == (1, 'conftest')",
    ]
    pytester.makepyfile(test_shapes="\n".join(source))
    reprec = pytester.inline_run()
    # declare: fails saying to declare the fixture, rather than running against
    # the fixture object
    assert _outcomes(reprec) == {
        "test_wraps": "passed",
        "test_fixture_wraps": "passed",
        "test_patched": "passed",
        "test_fixture_patched": "passed",
        "test_Proxy": "passed",
        "test_fixture_Proxy": "passed",
        "test_retry": "passed",
        "test_fixture_retry": "passed",
        "test_sibling": "passed",
        "test_fixture_sibling": "passed",
        "test_other_closure": "declare",
        "test_fixture_other_closure": "declare",
        "test_Instance": "declare",
        "test_fixture_Instance": "declare",
        "test_given": "declare",
        "test_fixture_given": "declare",
        "test_fixture_deferred": "declare",
    }
