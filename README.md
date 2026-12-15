pytest-autofixture
======
Use pytest fixtures by bare name. Tests and fixtures can reference any fixture without declaring it as a function parameter.


### Install
```
pip install pytest-autofixture
```

Requires Python 3.11+ and pytest 8.4+. The plugin is active once installed; turn it off for a run with `-p no:autofixture`.


### Usage
Any name in a test or fixture body that would otherwise raise `NameError` is looked up as a fixture. Lookup is lazy, so a fixture is set up only if the code reaches it, and scope, overrides and teardown work as they do for declared fixtures. Declared parameters still work and mix freely with bare names.

Fixtures resolve their dependencies from where the test is, so an inner class can override one value and outer fixtures pick it up, like a nested `let` in RSpec:
```python
@pytest.fixture
def role():
    return "member"


@pytest.fixture
def user():
    return User(role=role)


def test_member():
    assert not user.can_delete()


class TestAdmin:
    @pytest.fixture
    def role(self):
        return "admin"

    def test_admin(self):
        assert user.can_delete()
```

`parametrize` needs no declaration either:
```python
@pytest.mark.parametrize("role", ["admin", "owner"])
def test_can_delete():
    assert user.can_delete()
```

A parametrized name belongs to the test, like an argument, so in the test body it beats a builtin or module global of the same name: `parametrize("input", ...)` is fine. Fixture bodies keep the real builtin or global.


### `let`
`let` defines a one-line fixture where it's written, at module level or in a test class, like RSpec's `let(:role) { "member" }`:
```python
from pytest_autofixture import let

let.role = "member"
let.user = lambda: User(role=role)


class TestAdmin:
    let.role = "admin"

    def test_admin(self):
        assert user.can_delete()
```

What you assign decides how it behaves:
- A `lambda` is called on first use, at most once per test, and can use other fixtures by bare name.
- A lambda's parameters are requested as fixtures, like a fixture's own. That covers fixtures wanted only for their side effects: `let.office = lambda db: OfficeFactory()`.
- Anything else is deep-copied for each test, so `let.items = []` or `let.user = User()` starts fresh every time. Strings, numbers, classes and functions pass through as-is (`let.model = User` is the class itself). If a value can't be copied, or must stay one shared object, use a lambda.

A `let` in a class overrides a fixture of the same name from outside it or from a base class. It can build on a value from outside the class, like RSpec's `super()`: `let.role = lambda: role.upper()` gets the outer `role`. A base class's `let` or fixture of that name is hidden, as any overridden attribute is, so building on it skips to the value outside.

`let` raises `TypeError` on the spot for a lambda parameter with a default, `*`/`**` or `/`, a value that can't be copied, or a name already taken by a builtin or module global, such as `let.id` or `let.json` after `import json` (the other name would always win). A global assigned after the `let` line fails at collection.

Use a regular fixture when you need more than one expression, a scope, params or teardown. There's no special `subject`: `let.subject = lambda: Order(items=items)` is just a fixture named `subject`.


### Linters and type checkers
Linters and type checkers see a bare fixture name as undefined. Declare it with its type at module level, and ruff, ty, pyright, mypy and editors treat it as that type, with completion and checks on its attributes (mypy checks unannotated tests only with `--check-untyped-defs`):
```python
from pytest_autofixture import fixture_ref

office: Office = fixture_ref()


def test_name():
    assert office.name == "HQ"
```

It still resolves as a fixture, with the same laziness and overrides. An explicit declaration also beats a builtin of the same name.

A fixture defined in the same module needs a function name of its own, since whichever came second would replace the other:
```python
client: Client = fixture_ref()


@pytest.fixture(name="client")
def client_fixture():
    return Client()
```
A `let` needs no such change: `role: str = fixture_ref()` goes with `let.role = "member"`.

For a fixture wanted only for its side effect, use `@pytest.mark.usefixtures("db")`: ruff's `B018` flags a bare `db` line, declared or not.

To skip declarations, silence those rules for test files instead:
```toml
[tool.ruff.lint.per-file-ignores]
"tests/**" = ["F821", "B018"]
```


### Coming from RSpec
| RSpec | pytest-autofixture |
|---|---|
| `let(:user) { User.new(role:) }` | `let.user = lambda: User(role=role)` |
| `let!` / `before` | `@pytest.fixture(autouse=True)` (not `setup_method`, which can't see bare names) |
| `after` | a `yield` fixture |
| `subject` | `let.subject = lambda: ...` |
| `describe` / `context` | a nested class, named `Test...` so pytest collects it |
| `shared_examples` | a base test class |
| same examples with a different `let` | `@pytest.mark.parametrize("role", [...])` |


### Limitations
Declare the fixture as a parameter instead when:
- the test or fixture is wrapped by a decorator that doesn't keep it in a closure and expose it as `__wrapped__`, or that calls it after setup returns, such as a factory, or by a plugin. With `__wrapped__`, or under hypothesis's `@given`, it then fails with an error saying so; otherwise a bare name can silently get a module's fixture object. Decorators built on `functools.wraps`, like `@mock.patch`, Django's `@override_settings` and `@contextlib.contextmanager`, and `wrapt`'s decorators work, but during the call they hold a copy of the function, so one that sets attributes on it or looks it up by identity won't see the original.
- the fixture, or one it depends on, is parametrized
- an async test uses an async fixture
- a yield fixture first uses the name after its `yield` (pytest refuses fixture lookups during teardown)

Only test and fixture bodies see bare names. A module-level helper raises `NameError`, or gets the fixture function itself if the fixture is defined in the same module, or a placeholder that fails on most uses, though not `==`, if the name is declared with `fixture_ref()`, so pass the value in. In a test, or a fixture that uses bare names, `globals()` isn't the module's dict (use `sys.modules[__name__]`), a `global` write reaches the module only when it returns, and `del` of a global fails. A fixture or decorator that uses none runs as written.

----
[![installs](https://img.shields.io/pypi/dm/pytest-autofixture?label=installs)](https://pypi.org/project/pytest-autofixture)
