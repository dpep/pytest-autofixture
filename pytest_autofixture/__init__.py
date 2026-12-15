"""Let tests reference fixtures by bare name.

Any name in a test that would otherwise raise NameError is looked up as a
fixture, lazily, via `request.getfixturevalue`. pytest owns setup, caching,
scope, overrides and teardown.
"""

__version__ = "0.3.2"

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

import pytest
from _pytest.fixtures import FixtureFunctionDefinition

_LET_PREFIX = "_let_"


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
        try:
            # [] rather than `in`, so a test's live globals are read too
            _module_value(frame.f_globals, name)
        except KeyError:
            pass
        else:
            raise TypeError(f"let.{name} would be hidden by the module global {name!r}")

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


# pytest registers a class's fixtures alphabetically by attribute, so an inherited
# `role` would beat this class's `_let_role`. Now that the class body has run,
# give the let its real name so it shadows the inherited one. Bases too, since
# a mixin reached only through its module is never collected itself.
@pytest.hookimpl(tryfirst=True)
def pytest_pycollect_makeitem(collector, name, obj):
    if not isinstance(obj, type):
        return
    for cls in obj.__mro__:
        for attr, value in list(vars(cls).items()):
            if attr.startswith(_LET_PREFIX) and isinstance(value, FixtureFunctionDefinition):
                delattr(cls, attr)
                setattr(cls, attr.removeprefix(_LET_PREFIX), value)


def _module_value(module, name):
    """A module global, unless it's a fixture object, whose value should win."""
    value = module[name]
    if isinstance(value, FixtureFunctionDefinition):
        raise KeyError(name)
    return value


class _FixtureBuiltins(dict):
    """Builtins for one test call: real builtins first, then fixtures."""

    def __init__(self, request, module):
        super().__init__(vars(builtins))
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
        if isinstance(e.__context__, pytest.FixtureLookupError):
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
        if value is not _MISSING and not isinstance(value, FixtureFunctionDefinition):
            return value
        # answering here saves CPython's own builtins lookup; live builtins so a
        # monkeypatched one is seen, then fixtures this test already looked up
        value = _BUILTINS.get(name, _MISSING)
        if value is _MISSING:
            value = self._fixtures.get(name, _MISSING)
        if value is _MISSING:
            raise KeyError(name)  # on to the builtins' __missing__, and the fixture
        return value

    def write_back(self):
        for name, value in self.items():
            if name != "__builtins__" and name not in _MODULE_DUNDERS:
                self._module[name] = value


def _rebind(func, request, params, closure):
    """A copy of func that reads its globals through a _LiveGlobals."""
    namespace = _LiveGlobals(func.__globals__, request, params)
    rebound = types.FunctionType(
        func.__code__, namespace, func.__name__, func.__defaults__, closure
    )
    rebound.__kwdefaults__ = func.__kwdefaults__
    rebound.__dict__.update(func.__dict__)
    _copy_annotations(func, rebound)
    # a generator fixture's teardown runs after setup returns, and can write too
    if inspect.isgeneratorfunction(func) or inspect.isasyncgenfunction(func):
        request.addfinalizer(namespace.write_back)
    return rebound, namespace


def _copy_annotations(src, dst):
    # 3.14 evaluates annotations lazily; copying __annotate__ keeps them lazy.
    # It's None before 3.14, or once annotations are assigned, which
    # functools.update_wrapper then loses.
    annotate = getattr(src, "__annotate__", None)
    if annotate is not None:
        dst.__annotate__ = annotate
    else:
        dst.__annotations__ = src.__annotations__


def _rebind_chain(func, request, params, on_call, stack):
    """func rebound; if it's a functools.wraps wrapper keeping the function it
    wraps in a closure cell, the copy keeps a rebound copy of that instead.

    Copies rather than writing to the cell, which other fixtures and tests
    built from the same function share. on_call runs when the innermost
    function is called; params apply only there.
    """
    closure = func.__closure__
    inner = getattr(func, "__wrapped__", None)
    # hypothesis's @given poses as the test, without __wrapped__
    if inner is None and _hypothesis_inner(func) is None:
        rebound, namespace = _rebind(func, request, params, closure)
        stack.callback(namespace.write_back)
        return rebound if on_call is None else _noting_calls(rebound, on_call)

    inner_func = inner.__func__ if type(inner) is types.MethodType else inner
    if type(inner_func) is types.FunctionType:
        cells = [i for i, cell in enumerate(closure or ()) if _cell_contents(cell) is inner]
        if len(cells) == 1:
            copy = _rebind_chain(inner_func, request, params, on_call, stack)
            if type(inner) is types.MethodType:
                copy = types.MethodType(copy, inner.__self__)
            i = cells[0]
            closure = (*closure[:i], types.CellType(copy), *closure[i + 1 :])
    elif _is_proxy(inner_func):
        stack.enter_context(_swapped(inner_func, "__wrapped__", request, params, on_call))
    rebound, namespace = _rebind(func, request, frozenset(), closure)
    stack.callback(namespace.write_back)
    return rebound


def _cell_contents(cell):
    try:
        return cell.cell_contents
    except ValueError:  # an empty cell
        return


_UNWRAPPED = (types.MethodType, staticmethod, classmethod)


def _is_proxy(func):
    # like wrapt's: claims to be a function, and calls its __wrapped__
    return type(func) is not types.FunctionType and isinstance(
        func, (types.FunctionType, types.MethodType)
    )


@contextlib.contextmanager
def _swapped(obj, attr, request, params=frozenset(), on_call=None):
    """Replace obj.<attr> with a rebound copy, if it's a function."""
    original = getattr(obj, attr, None)
    # a let is a staticmethod: unwrapped, a plain function is never bound to a
    # test instance. type, not isinstance: proxies like wrapt's claim to be
    # functions and methods, and calling them must go through the wrapper.
    func = original.__func__ if type(original) in _UNWRAPPED else original
    with contextlib.ExitStack() as stack:
        if type(func) is types.FunctionType:
            rebound = _rebind_chain(func, request, params, on_call, stack)
            if type(original) is types.MethodType:
                rebound = types.MethodType(rebound, original.__self__)
            setattr(obj, attr, rebound)
            stack.callback(setattr, obj, attr, original)
        elif _is_proxy(func):
            stack.enter_context(_swapped(func, "__wrapped__", request, params, on_call))
        yield


def _loaded_globals(code):
    for instruction in dis.get_instructions(code):
        if instruction.opname == "LOAD_GLOBAL":
            yield instruction.argval
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from _loaded_globals(const)


def _hypothesis_inner(func):
    # hypothesis's @given doesn't set __wrapped__, but exposes the test this way
    return getattr(getattr(func, "hypothesis", None), "inner_test", None)


def _fixture_objects_problem(item, inner):
    """Why the test, run with its real globals, would get fixture objects."""
    names = sorted(
        {
            name
            for name in _loaded_globals(inner.__code__)
            if isinstance(inner.__globals__.get(name), FixtureFunctionDefinition)
        }
    )
    if names:
        listed = ", ".join(repr(name) for name in names)
        plural = "a parameter" if len(names) == 1 else "parameters"
        return f"{_decorated_message(item)}: declare {listed} as {plural}"


def _noting_calls(func, on_call):
    """func, calling on_call first; async if func is, for decorators that check."""
    if inspect.iscoroutinefunction(func):

        async def call(*args, **kwargs):
            on_call()
            return await func(*args, **kwargs)

    else:

        def call(*args, **kwargs):
            on_call()
            return func(*args, **kwargs)

    functools.update_wrapper(call, func)
    _copy_annotations(func, call)
    return call


def _decorated_message(item):
    return (
        f"{item.name} is wrapped by a decorator or plugin, "
        "so autofixture can't resolve its bare names"
    )


# runtest_call, not pyfunc_call: plugins like pytest-asyncio wrap item.obj
# inside runtest(), so the swap has to happen first
@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    # e.g. pytest-mypy or yaml-collected items: no Python function to rebind
    if not isinstance(item, pytest.Function):
        return (yield)

    # a decorator that calls the test some other way runs the real one, with its
    # real globals, so check after the fact: a skipping decorator never calls it
    inner = _hypothesis_inner(item.obj) or inspect.unwrap(item.obj)
    called = inner is item.obj or not hasattr(inner, "__code__")

    def on_call():
        nonlocal called
        called = True

    try:
        params = _parametrized_names(item)
        with _swapped(item, "obj", item._request, params, None if called else on_call):
            # unittest runs async tests from the TestCase, not item.obj
            if isinstance(item.instance, unittest.TestCase):
                setattr(item.instance, item.name, item.obj)
            result = yield
    except Exception as e:  # not skips, exits or Ctrl-C, which are BaseExceptions
        if not called:
            note = _fixture_objects_problem(item, inner)
            if note is None and isinstance(e, NameError):
                note = f"{_decorated_message(item)}: declare the fixtures it uses as parameters"
            if note is not None:
                e.add_note(note)
        raise
    if not called and (problem := _fixture_objects_problem(item, inner)):
        pytest.fail(problem, pytrace=False)
    return result


# the request here is the fixture's own SubRequest, so lookups get pytest's
# scope checks and resolve overrides from the requesting test's position.
# tryfirst: rebind the user's function before plugins like pytest-asyncio wrap it.
@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_fixture_setup(fixturedef, request):
    # first requested during teardown: pytest 9.1+ refuses before setup, as
    # here, but older versions run the fixture, then fail to schedule its teardown
    if request.node not in request.session._setupstate.stack:
        raise pytest.FixtureLookupError(
            fixturedef.argname,
            request,
            f"fixture {fixturedef.argname!r} is not available during teardown, because it "
            "wasn't requested before; request it before the fixture yields",
        )
    with _swapped(fixturedef, "func", request):
        return (yield)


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
