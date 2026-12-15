# Changelog

## Unreleased
- `pytest --autofixture-stub` writes `__builtins__.pyi`, which declares the suite's fixtures so ty, pyright and editors understand bare names, and prints the matching `builtins` list for ruff. Rerun it when fixtures change.
- `from pytest_autofixture import fixture` is `pytest.fixture`, typed so a bare name in the module that defines the fixture has its value's type.
- The package ships a `py.typed` marker.

## 0.3.3 (2026-12-14)
- Fixtures wrapped by decorators built on `functools.wraps`, like `@contextlib.contextmanager` and `@mock.patch`, can use bare fixture names.
- A decorated fixture that autofixture can't resolve bare names in fails saying which fixtures to declare, as a decorated test does, instead of silently getting a module's fixture object.
- A test decorated with `@unittest.skip` is skipped, instead of failing for using bare names.
- Async tests in a `unittest.IsolatedAsyncioTestCase` can use bare fixture names.
- A fixture that uses no bare names runs as written: its `global` writes reach the module at once, and `globals()` is the module's dict.
- A yield fixture's teardown no longer rewrites globals the fixture set during setup, undoing a test's later change.
- A module global assigned after a `let` of the same name, which would hide it, fails at collection. Before, the global silently won.
- On pytest before 9.1, a fixture first requested during teardown fails with an error saying so, as on pytest 9.1, instead of running and then failing with pytest's internal `AssertionError`.
- The source distribution includes the whole test suite, so its tests run.

## 0.3.2 (2026-12-14)
- A `let` lambda can take parameters, requested as fixtures: `let.office = lambda db: OfficeFactory()`. Useful for fixtures wanted only for their side effects, like pytest-django's `db`.
- Tests wrapped by decorators built on `functools.wraps`, like `@mock.patch` and Django's `@override_settings`, and tests and fixtures wrapped by `wrapt`'s decorators, can use bare fixture names. Before, a `wrapt`-decorated test or fixture skipped its wrapper.
- A bare-name fixture that depends on itself says so in its `NameError`. Before, it was reported as having no fixture by that name.

## 0.3.1 (2026-10-26)
- Breaking: `let` deep-copies every non-lambda value for each test, not just lists, dicts and sets, so `let.user = User()` no longer leaks state between tests. If you relied on one object shared by every test, write `let.name = lambda: OBJ`. A value that can't be copied now raises `TypeError` at the `let` line.
- Breaking: a `let` named like an existing module global, such as an import, now raises `TypeError`, since the global would hide it. Rename the let or the global.
- In a test body, a parametrized name beats a builtin or module global of the same name. Before, `parametrize("input", ...)` silently gave the test the builtin `input`.
- A `let` overrides a fixture of the same name inherited from a base class, or imported into the same module. Before, the other fixture silently won.
- Threads that first use the same bare-name fixture at once share one setup. Before, it was set up once per thread, or pytest 9.1 crashed.
- `global` writes in a yield fixture's teardown, and to names like `__private`, now reach the module.
- A builtin monkeypatched during a test is seen by the test itself, and reading globals and builtins is faster.
- A `KeyError` raised inside a bare-name fixture is reported as itself, not as a misleading `NameError` for the fixture.

## 0.3.0 (2026-10-21)
- `@pytest.mark.parametrize` can target a name the test only uses by bare name.
- Decorated tests (`@mock.patch`, `@given`) that use bare fixture names now fail with an error saying to declare them as parameters, instead of silently getting the fixture object.
- `let.name = value` defines a one-line fixture, at module level or in a test class. A `lambda` value is called lazily, once per test; a list, dict or set is deep-copied for each test.
- Fixture bodies can reference other fixtures by bare name too.
- Fixtures now resolve lazily through pytest, so scope, overrides, teardown and caching behave like declared fixtures. This fixes stale values between tests and the wrong override winning.
- Requires pytest >= 8.4 and Python >= 3.11.

## 0.2.1 (2024-08-01)
- fix build

## 0.2.0 (2024-08-01)
- rename and readme

## 0.1.0 (2024-07-23)
