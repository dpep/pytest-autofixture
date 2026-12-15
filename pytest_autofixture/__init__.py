"""Let tests reference fixtures by bare name.

Any name in a test that would otherwise raise NameError is looked up as a
fixture, lazily, via `request.getfixturevalue`. pytest owns setup, caching,
scope, overrides and teardown.
"""

__version__ = "0.3.3"

import builtins
import contextlib
import copy
import dis
import functools
import inspect
import sys
import threading
import types
import unittest
import weakref
from typing import Any

import pytest
from _pytest.fixtures import FixtureFunctionDefinition

_LET_PREFIX = "_let_"


class _FixtureRef:
    """Stands in for a fixture at module level; using it anywhere else fails."""

    _message = "a fixture_ref() has a value only in a test or fixture"

    def __init__(self, replaceable):
        # names of fixtures defined above, which assigning this could replace
        self._replaceable = replaceable

    def __repr__(self):
        return "<fixture_ref>"

    def __str__(self):
        raise NameError(self._message)

    def __bool__(self):
        raise NameError(self._message)

    # AttributeError, so hasattr and pytest's collection can still inspect it
    def __getattr__(self, name):
        raise AttributeError(f"no attribute {name!r}: {self._message}")

    # so `let.user = User(role)`, missing its lambda, fails at the let
    def __deepcopy__(self, memo):
        raise TypeError(self._message)


def fixture_ref() -> Any:
    """Declare a fixture's name and type for linters, type checkers and editors.

    `office: Office = fixture_ref()` at module level. Tests and fixtures that
    read `office` still get the fixture.
    """
    above = sys._getframe(1).f_locals
    return _FixtureRef({k for k, v in above.items() if isinstance(v, FixtureFunctionDefinition)})


# module globals that stand for a fixture, whose value should win
_FIXTURE_GLOBALS = (FixtureFunctionDefinition, _FixtureRef)


class _Let:
    """`let.role = "member"` defines a fixture named `role` where it's written.

    A lambda is called on first use, at most once per test; any other value is
    deep-copied for each test.
    """

    def __setattr__(self, name, value):
        frame = sys._getframe(1)
        # a function's locals are gone once it returns, and pytest never sees them
        if frame.f_code.co_flags & inspect.CO_OPTIMIZED:
            raise TypeError(f"let.{name} must be set at module or class level")
        # globals and builtins resolve before fixtures, so the let would never be seen
        if hasattr(builtins, name):
            raise TypeError(f"let.{name} would be hidden by the builtin {name!r}")
        if _hidden(name, frame.f_globals):
            raise TypeError(_hidden_message(name))

        if isinstance(value, types.LambdaType) and value.__name__ == "<lambda>":
            # parameters are requested as fixtures, like a fixture's own. pytest
            # skips a defaulted or positional-only one, and passes fixtures by
            # keyword, so only plain names can be filled
            for param in inspect.signature(value).parameters.values():
                if param.default is not param.empty or param.kind not in (
                    param.POSITIONAL_OR_KEYWORD,
                    param.KEYWORD_ONLY,
                ):
                    raise TypeError(
                        f"let.{name} lambda parameters are fixtures, so they can't have "
                        "defaults, *, ** or /"
                    )
            factory = value
        else:
            # deepcopy returns immutables (str, int, classes, functions) as-is,
            # so only mutable state is copied. Try once now, so an uncopyable
            # value fails here rather than in every test.
            try:
                copy.deepcopy(value)
            except Exception as e:
                raise TypeError(
                    f"let.{name} can't be copied for each test ({e}); use a lambda"
                ) from None
            factory = lambda: copy.deepcopy(value)  # noqa: E731

        # stored under another name so `role` stays undefined at import: a
        # forgotten lambda or a helper reading it raises NameError instead of
        # getting the fixture object. But a fixture already defined here is
        # replaced, as a redefinition would. staticmethod so a let in a test
        # class isn't bound to the instance.
        key = f"{_LET_PREFIX}{name}"
        if isinstance(frame.f_locals.get(name), FixtureFunctionDefinition):
            key = name
        frame.f_locals[key] = pytest.fixture(staticmethod(factory), name=name)


let = _Let()


def _hidden(name, module):
    """Whether a module global would hide a let: globals resolve before fixtures."""
    try:
        # [] rather than `in`, so a test's live globals are read too
        _module_value(module, name)
    except KeyError:
        return False
    return True


def _hidden_message(name):
    return f"let.{name} would be hidden by the module global {name!r}"


# pytest registers a class's fixtures alphabetically by attribute, so an inherited
# `role` would beat this class's `_let_role`. Now that the class body has run,
# give the let its real name so it shadows the inherited one. Bases too, since
# a mixin reached only through its module is never collected itself.
# Also check again for a global assigned after the let, now that the module has run.
@pytest.hookimpl(tryfirst=True)
def pytest_pycollect_makeitem(collector, name, obj):
    if name.startswith(_LET_PREFIX) and isinstance(obj, FixtureFunctionDefinition):
        _check_unhidden(name.removeprefix(_LET_PREFIX), collector.module)
    if isinstance(obj, _FixtureRef) and name in obj._replaceable:
        raise pytest.Collector.CollectError(
            f"{name!r} = fixture_ref() replaces the fixture {name!r} defined above it: name the "
            f"function something else and use @pytest.fixture(name={name!r})"
        )
    if not isinstance(obj, type):
        return
    for cls in obj.__mro__:
        for attr, value in list(vars(cls).items()):
            if attr.startswith(_LET_PREFIX) and isinstance(value, FixtureFunctionDefinition):
                name = attr.removeprefix(_LET_PREFIX)
                if module := sys.modules.get(cls.__module__):
                    _check_unhidden(name, module)
                delattr(cls, attr)
                setattr(cls, name, value)


def _check_unhidden(name, module):
    if _hidden(name, vars(module)):
        raise pytest.Collector.CollectError(_hidden_message(name))


def _module_value(module, name):
    """A module global, unless it stands for a fixture."""
    value = module[name]
    if isinstance(value, _FIXTURE_GLOBALS):
        raise KeyError(name)
    return value


class _FixtureBuiltins(dict):
    """Builtins for one test call: real builtins first, then fixtures."""

    def __init__(self, request, module):
        super().__init__(vars(builtins))
        # a declared fixture beats a builtin of the same name
        for name in module.keys() & _BUILTINS.keys():
            if isinstance(module[name], _FixtureRef):
                del self[name]
        self._request = request
        self._module = module

    def __missing__(self, name):
        # LOAD_NAME (class bodies, exec) reads globals without __getitem__, so
        # module globals can land here; read them live, without caching
        try:
            return _module_value(self._module, name)
        except KeyError:
            pass

        value = _fixture_value(self._request, name)
        self[name] = value
        return value


# pytest isn't thread-safe, and threads in a test can race to set up the same
# fixture. One lock per name, so a thread started during one fixture's setup can
# still look up another; reentrant, since a fixture can look up its own name.
_lookup_locks = {}


def _fixture_value(request, name):
    lock = _lookup_locks.setdefault(name, threading.RLock())
    try:
        with lock:
            return request.getfixturevalue(name)
    except AssertionError as e:
        # pytest < 9.1 then fails to schedule the refused fixture's teardown
        if isinstance(e.__context__, _TeardownLookupError):
            raise e.__context__ from None
        raise
    except KeyError as e:
        # CPython treats a KeyError from a name lookup as "not found" and
        # replaces it with NameError, hiding the fixture's real error
        raise LookupError(f"fixture {name!r} raised KeyError: {e}") from e
    except pytest.FixtureLookupError as e:
        # a missing dependency of a real fixture, or pytest refusing the lookup
        # (e.g. first request during teardown) carries its own message
        if e.argname != name or e.msg is not None:
            raise
        # still a NameError, so `try: x except NameError` can probe for an outer x
        if request._fixturemanager.getfixturedefs(name, request._pyfuncitem):
            raise NameError(
                f"name {name!r} is not defined: fixture {name!r} depends on itself, "
                f"with no outer {name!r} to build on"
            ) from None
        raise NameError(f"name {name!r} is not defined (and no fixture by that name)") from None


_MISSING = object()
_BUILTINS = vars(builtins)

_MODULE_DUNDERS = (
    "__name__",
    "__qualname__",
    "__doc__",
    "__package__",
    "__loader__",
    "__spec__",
    "__file__",
    "__cached__",
    "__path__",
)


class _LiveGlobals(dict):
    """A function's module globals, read live, with fixture objects hidden.

    Reads go through __getitem__ (globals that aren't an exact dict take the slow
    path), so rebinds by helpers or monkeypatch are seen. A name that isn't a
    global or builtin (or is a hidden fixture object) raises KeyError, which
    falls through to the builtins' __missing__ and then to the fixture.
    STORE_GLOBAL bypasses __setitem__, so `global` writes land here until
    write_back copies them to the module.
    """

    def __init__(self, module, request, params):
        # C code reads these directly, without __getitem__ (e.g. __name__ for
        # the __module__ of functions and classes made in the test)
        super().__init__({k: module[k] for k in _MODULE_DUNDERS if k in module})
        # functions take builtins from their globals when created (3.10+), so
        # lambdas, nested defs and genexprs inside the test inherit the fallback
        self["__builtins__"] = self._fixtures = _FixtureBuiltins(request, module)
        self._module = module
        self._request = request
        # like arguments, a test's parametrized names beat globals and builtins
        # in its own body, and stay out of fixture bodies
        self._params = params

    def __getitem__(self, name):
        # runs for every global and builtin the test reads, so dict.get with a
        # sentinel rather than raising: it skips __getitem__ and __missing__
        value = self.get(name, _MISSING)
        if value is not _MISSING:
            return value
        if name in self._params:
            return _fixture_value(self._request, name)
        value = self._module.get(name, _MISSING)
        if value is not _MISSING and not isinstance(value, _FIXTURE_GLOBALS):
            return value
        if isinstance(value, _FixtureRef):
            return self._fixtures[name]  # before builtins, which it beats
        # answering here saves CPython's own builtins lookup; live builtins so a
        # monkeypatched one is seen, then fixtures this test already looked up
        value = _BUILTINS.get(name, _MISSING)
        if value is _MISSING:
            value = self._fixtures.get(name, _MISSING)
        if value is _MISSING:
            raise KeyError(name)  # on to the builtins' __missing__, and the fixture
        return value

    def write_back(self):
        # popped, so a later write_back can't replay a stale value
        for name in [n for n in self if n != "__builtins__" and n not in _MODULE_DUNDERS]:
            self._module[name] = self.pop(name)


def _rebind(func, namespace):
    """A copy of func that reads its globals through a _LiveGlobals."""
    rebound = types.FunctionType(
        func.__code__, namespace, func.__name__, func.__defaults__, func.__closure__
    )
    rebound.__kwdefaults__ = func.__kwdefaults__
    rebound.__dict__.update(func.__dict__)
    _copy_annotations(func, rebound)
    return rebound


def _copy_annotations(src, dst):
    # 3.14 evaluates annotations lazily; copying __annotate__ keeps them lazy.
    # It's None before 3.14, or once annotations are assigned, which
    # functools.update_wrapper then loses.
    annotate = getattr(src, "__annotate__", None)
    if annotate is not None:
        dst.__annotate__ = annotate
    else:
        dst.__annotations__ = src.__annotations__


def _cell_contents(cell):
    try:
        return cell.cell_contents
    except ValueError:  # an empty cell
        return _MISSING


_UNWRAPPED = (types.MethodType, staticmethod, classmethod)

# what a swap put in a holder -> what was there, so a nested swap of the same
# holder (one function behind two fixtures) starts from the original
_originals = weakref.WeakKeyDictionary()


def _original(obj):
    try:
        return _originals.get(obj, obj)
    except TypeError:  # not weakly referenceable, so never swapped in
        return obj


def _is_proxy(func):
    # like wrapt's: claims to be a function, and calls its __wrapped__
    return type(func) is not types.FunctionType and isinstance(
        func, (types.FunctionType, types.MethodType)
    )


@contextlib.contextmanager
def _swapped(obj, attr, request, params=frozenset(), calls=None, test=False):
    """Point obj.<attr> at a copy of its function that resolves bare names.

    Follows a decorator to the function it wraps: into the closure cell a
    functools.wraps wrapper keeps it in, or a proxy's __wrapped__. Each
    decorator or fixture is rebound only if it reads a name only a fixture can
    answer, so the rest keep their globals, writes and identity; a test always
    is, for eval and debuggers. `calls` notes whether the innermost function
    was reached, and called.
    """
    current = getattr(obj, attr, None)
    original = _original(current)
    # a let is a staticmethod: unwrapped, a plain function is never bound to a
    # test instance. type, not isinstance: proxies like wrapt's claim to be
    # functions and methods, and calling them must go through the wrapper.
    func = original.__func__ if type(original) in _UNWRAPPED else original
    with contextlib.ExitStack() as stack:
        if _is_proxy(func):
            stack.enter_context(_swapped(func, "__wrapped__", request, params, calls, test))
        if type(func) is not types.FunctionType:
            yield
            return

        inner = getattr(func, "__wrapped__", None)
        innermost = inner is None and _hypothesis_inner(func) is None
        if inner is not None:
            cells = [c for c in func.__closure__ or () if _original(_cell_contents(c)) is inner]
            if len(cells) == 1:
                stack.enter_context(
                    _swapped(cells[0], "cell_contents", request, params, calls, test)
                )
            elif _is_proxy(inner):
                stack.enter_context(_swapped(inner, "__wrapped__", request, params, calls, test))
        if innermost and calls is not None:
            calls.reached = True

        # parametrized names apply to the test itself, not its decorators
        own_params = params if innermost else frozenset()
        if (test and innermost) or _reads_fixtures(func, own_params):
            namespace = _LiveGlobals(func.__globals__, request, own_params)
            stack.callback(namespace.write_back)
            # a generator fixture's teardown runs after setup returns, and can write too
            if inspect.isgeneratorfunction(func) or inspect.isasyncgenfunction(func):
                request.addfinalizer(namespace.write_back)
            rebound = _rebind(func, namespace)
            if innermost and calls is not None:
                rebound = _noting_calls(rebound, calls)
        elif type(original) is staticmethod:
            # pytest binds a staticmethod fixture to a test class's instance
            rebound = func
        else:
            yield
            return

        if type(original) is types.MethodType:
            rebound = types.MethodType(rebound, original.__self__)
        _originals[rebound] = original
        setattr(obj, attr, rebound)
        stack.callback(setattr, obj, attr, current)
        yield


_LOAD_GLOBAL = dis.opmap["LOAD_GLOBAL"]
_LOAD_NAME = dis.opmap["LOAD_NAME"]
# class bodies' annotations and type params, 3.12+
_LOAD_FROM_DICT_OR_GLOBALS = dis.opmap.get("LOAD_FROM_DICT_OR_GLOBALS")
_EXTENDED_ARG = dis.opmap["EXTENDED_ARG"]


@functools.cache
def _read_names(code):
    """Global names code reads, in its nested functions and classes too.

    Scans the bytecode itself: dis is too slow to run on every test.
    """
    names = set()
    raw = code.co_code
    extended = 0
    for i in range(0, len(raw), 2):
        op, arg = raw[i], raw[i + 1] | extended
        extended = arg << 8 if op == _EXTENDED_ARG else 0
        if op == _LOAD_GLOBAL:
            names.add(code.co_names[arg >> 1])  # the low bit flags a NULL push
        elif op == _LOAD_NAME or op == _LOAD_FROM_DICT_OR_GLOBALS:
            names.add(code.co_names[arg])
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            names |= _read_names(const)
    return frozenset(names)


def _reads_fixtures(func, params):
    """Whether func reads a name only a fixture can answer."""
    module = func.__globals__
    for name in _read_names(func.__code__):
        value = module.get(name, _MISSING)
        if (
            name in params
            or isinstance(value, _FIXTURE_GLOBALS)
            or (value is _MISSING and name not in _BUILTINS)
        ):
            return True
    return False


def _hypothesis_inner(func):
    # hypothesis's @given doesn't set __wrapped__, but exposes the test this way
    return getattr(getattr(func, "hypothesis", None), "inner_test", None)


def _fixture_objects_problem(label, inner):
    """Why the function, run with its real globals, would get fixture objects."""
    names = sorted(
        {
            name
            for name in _read_names(inner.__code__)
            if isinstance(inner.__globals__.get(name), _FIXTURE_GLOBALS)
        }
    )
    if names:
        listed = ", ".join(repr(name) for name in names)
        plural = "a parameter" if len(names) == 1 else "parameters"
        return f"{_decorated_message(label)}: declare {listed} as {plural}"


def _noting_calls(func, calls):
    """func, noting it was called; async if func is, for decorators that check."""
    if inspect.iscoroutinefunction(func):

        async def call(*args, **kwargs):
            calls.called = True
            return await func(*args, **kwargs)

    else:

        def call(*args, **kwargs):
            calls.called = True
            return func(*args, **kwargs)

    functools.update_wrapper(call, func)
    _copy_annotations(func, call)
    return call


def _decorated_message(label):
    return (
        f"{label} is wrapped by a decorator or plugin, so autofixture can't resolve its bare names"
    )


@contextlib.contextmanager
def _resolving(label, obj, attr, request, params=frozenset(), test=False):
    """_swapped, and for a decorated function, fail rather than let it read a
    module's fixture objects through its real globals."""
    func = getattr(obj, attr)
    func = func.__func__ if type(func) in (staticmethod, classmethod) else func
    inner = _hypothesis_inner(func) or inspect.unwrap(func)
    decorated = inner is not func and hasattr(inner, "__code__")
    calls = types.SimpleNamespace(reached=False, called=False) if decorated else None
    try:
        with _swapped(obj, attr, request, params, calls, test):
            # the decorator keeps it where it can't be swapped, so it will run
            # with its real globals: fail now rather than run it against fixture
            # objects. Unless unittest.skip, which won't run it at all.
            if decorated and not calls.reached and not getattr(func, "__unittest_skip__", 0):
                if problem := _fixture_objects_problem(label, inner):
                    pytest.fail(problem, pytrace=False)
            yield
    except Exception as e:  # not skips, exits or Ctrl-C, which are BaseExceptions
        if decorated and not calls.called:
            note = _fixture_objects_problem(label, inner)
            if note is None and type(e) is NameError:
                note = f"{_decorated_message(label)}: declare the fixtures it uses as parameters"
            if note is not None:
                e.add_note(note)
        raise
    # reached but not called: the decorator ran the real one some other way, or
    # will later, as a factory does
    if decorated and not calls.called and (problem := _fixture_objects_problem(label, inner)):
        pytest.fail(problem, pytrace=False)


# runtest_call, not pyfunc_call: plugins like pytest-asyncio wrap item.obj
# inside runtest(), so the swap has to happen first
@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    # e.g. pytest-mypy or yaml-collected items: no Python function to rebind
    if not isinstance(item, pytest.Function):
        return (yield)

    params = _parametrized_names(item)
    with _resolving(item.name, item, "obj", item._request, params, test=True):
        # unittest runs async tests from the TestCase, not item.obj
        if isinstance(item.instance, unittest.TestCase):
            setattr(item.instance, item.name, item.obj)
        result = yield
    return result


# pytest < 9.1 runs a fixture first requested during teardown, then fails to
# schedule its teardown; pytest 9.1+ refuses before setup, as this does
_OLD_TEARDOWN = pytest.version_tuple < (9, 1)


class _TeardownLookupError(pytest.FixtureLookupError):
    pass


# the request here is the fixture's own SubRequest, so lookups get pytest's
# scope checks and resolve overrides from the requesting test's position.
# tryfirst: rebind the user's function before plugins like pytest-asyncio wrap it.
@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_fixture_setup(fixturedef, request):
    if _OLD_TEARDOWN and request.node not in request.session._setupstate.stack:
        raise _TeardownLookupError(
            fixturedef.argname,
            request,
            f"fixture {fixturedef.argname!r} is not available during teardown, because it "
            "wasn't requested before; request it before the fixture yields",
        )
    with _resolving(f"fixture {fixturedef.argname!r}", fixturedef, "func", request):
        result = yield
    return result


# pytest rejects parametrizing a name the test doesn't declare, so add the
# parametrized names to the fixtures it requests before pytest's own hook runs
@pytest.hookimpl(tryfirst=True)
def pytest_generate_tests(metafunc):
    for name in _parametrized_names(metafunc.definition):
        if name not in metafunc.fixturenames:
            metafunc.fixturenames.append(name)


def _parametrized_names(item):
    names = set()
    for marker in item.iter_markers("parametrize"):
        argnames = marker.args[0] if marker.args else marker.kwargs.get("argnames", ())
        if isinstance(argnames, str):
            argnames = [name.strip() for name in argnames.split(",") if name.strip()]
        names.update(argnames)
    return names
