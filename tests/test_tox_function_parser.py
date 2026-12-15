# Tests for the parameter function parser, including the restrictions on what a function may contain
# (see https://github.com/atomicateam/atomica/issues/572)

import subprocess
import sys

import numpy as np
import pytest

import atomica as at
from atomica.function_parser import parse_function

FULLWIDTH_LOW_LINE = chr(0xFF3F)  # NFKC-normalises to "_" when Python parses an identifier


@pytest.mark.parametrize(
    "fcn_str, args, expected_deps, expected",
    [
        ("x+y", (2, 3), ("x", "y"), 5),
        ("exp(x)+y**2", (0, 3), ("x", "y"), 10),
        ("max(a,b,c)", (1, 5, 2), ("a", "b", "c"), 5),
        ("max(x)", (4,), ("x",), 4),
        ("min(x, 0.5)", (2,), ("x",), 0.5),
        ("x/y", (0, 0), ("x", "y"), 0),  # Division uses sdiv, so 0/0 = 0
        ("a*b - c + d/e", (2, 3, 1, 4, 2), ("a", "b", "c", "d", "e"), 7),
        ("-x + 1.5e-1", (1,), ("x",), -0.85),
        ("floor(x) + sqrt(y) + ln(z)", (2.7, 4, 1), ("x", "y", "z"), 4),
        ("cos(pi*t)", (1,), ("t",), -1),
        ("x if y > 0 else z", (1, 1, 2), ("y", "x", "z"), 1),
        ("x if y > 0 and z < 1 else 0", (1, 1, 2), ("y", "z", "x"), 0),
        ("x + x*x", (3,), ("x",), 12),  # Dependencies are deduplicated
        ("par:flow * 2", (3,), ("par___flow",), 6),  # Flow rates are encoded as '___'
        ("sus:inf + 1", (3,), ("sus___inf",), 4),
    ],
)
def test_supported_functions(fcn_str, args, expected_deps, expected):
    fcn, deps = parse_function(fcn_str)
    assert deps == expected_deps
    assert np.isclose(fcn(*args), expected)


@pytest.mark.parametrize(
    "fcn_str",
    [
        "x.y",  # Attribute access
        "x.y + 1",
        "sdiv.x",
        "x[0]",  # Subscript
        "[x for x in y]",  # Comprehensions
        "(x for x in y)",
        "{x for x in y}",
        "[x, y]",  # Containers
        "(x, y)",
        "foo(x)",  # Calls to anything other than a supported function
        "x(1)",
        "max(x)(y)",
        "'a'.upper()",
        "max(x, key=y)",  # Keyword and starred arguments
        "max(*x)",
        "max(**x)",
        "lambda x: x",  # These contain ':' so become syntax errors after ':' is encoded as '___'
        "(y := 2)",
        "{x: 1}",
        "x[0:1]",
        "x__y",  # Double underscores are reserved for encoding ':'
        pytest.param("x" + "+x" * 1000, id="too_long"),
        "'a' * 10",  # Constants other than numbers (#574)
        "x + 'a'",
        "True",
        "None",
        "1j",
        pytest.param("1" + "0" * 400, id="too_large_number"),
        "x % 2",  # Operators other than arithmetic, comparisons and and/or/not (#574)
        "x // 2",
        "1 << 10",
        "x >> 1",
        "x & y",
        "x | y",
        "x ^ y",
        "~x",
        "x @ y",
        "x is y",
        "x in y",
        "rand(3)",  # Arguments to rand and randn are array dimensions (#575)
        "randn(3, 3)",
        "rand(x)",
        "exp(x, y)",  # A second argument to a numpy ufunc is an output array written to in place (#576)
        "floor(x, y)",
        "cos(x, y)",
        "sin(x, y)",
        "sqrt(x, y)",
        "ln(x, y)",
        "exp()",
        "sdiv(x)",
        "sdiv(x, y, z)",
        "max()",
        "min()",
    ],
)
def test_unsupported_functions(fcn_str):
    with pytest.raises((ValueError, SyntaxError)):
        parse_function(fcn_str)


def test_random_functions_without_arguments():
    for fcn_str in ["rand()", "-0.05*randn() + x"]:
        fcn, deps = parse_function(fcn_str)
        assert np.isscalar(fcn(*[1.0] * len(deps)))


def test_constants_are_floats():
    # Numbers are converted to floats, so integer arithmetic cannot grow without bound (#574)
    fcn, _ = parse_function("2 ** 3")
    assert type(fcn()) is float
    fcn, _ = parse_function("9**9**9")  # Would take a very long time to compute as an integer
    with pytest.raises(OverflowError):
        fcn()


def test_unicode_dunder_bypass():
    # Fullwidth low lines pass a raw-string check for "__" but become "__globals__" once parsed
    fcn_str = f"sdiv._{FULLWIDTH_LOW_LINE}globals_{FULLWIDTH_LOW_LINE}"
    assert "__" not in fcn_str
    with pytest.raises(ValueError):
        parse_function(fcn_str)


def test_issue_572_exploit_is_rejected(monkeypatch):
    # The proof of concept from issue #572, with a harmless payload. It must be rejected when it is
    # parsed - before anything runs - so the payload never executes
    import builtins

    monkeypatch.delattr(builtins, "_atomica_issue_572", raising=False)
    code = "import builtins; builtins._atomica_issue_572 = True"
    U = FULLWIDTH_LOW_LINE
    fcn_str = "[max(" + repr(code) + ", g) for g in [sdiv._" + U + "globals_" + U + "] " "for max in [g['_'+'_builtins_'+'_']['exec']]]"
    assert "__" not in fcn_str and ":" not in fcn_str  # It passes the raw-string checks

    with pytest.raises(ValueError):
        parse_function(fcn_str)
    assert not hasattr(builtins, "_atomica_issue_572")


def test_checks_run_with_optimizations():
    # The checks must not rely on 'assert', which is removed when Python runs with -O
    code = "from atomica.function_parser import parse_function\n" "try:\n" "    parse_function('x.y')\n" "except ValueError:\n" "    print('rejected')\n"
    result = subprocess.run([sys.executable, "-O", "-c", code], capture_output=True, text=True, check=True)
    assert result.stdout.strip().endswith("rejected")


def test_parse_cache_is_bounded():
    # Parsed functions are cached, but the cache must not grow without limit (#577)
    assert parse_function.cache_info().maxsize == 8192
    assert parse_function("x+1") is parse_function("x+1")


def test_code_names_cannot_contain_dots():
    F = at.ProjectFramework(at.LIBRARY_PATH / "sir_framework.xlsx")
    F._validate_names()  # Valid to begin with

    par_name = F.pars.index[0]
    F.pars = F.pars.rename(index={par_name: par_name + ".x"})
    with pytest.raises(at.InvalidFramework):
        F._validate_names()


def test_numpy_warnings_in_functions():
    # A numpy warning raised while a parsed function runs must be shown as a warning, not fail with
    # KeyError: '__import__' because displaying it imports modules using the function's empty builtins (#587).
    # It runs in a subprocess because pytest replaces the default warning display, which hides the failure
    code = (
        "import warnings\n"
        "import numpy as np\n"
        "from atomica.function_parser import parse_function\n"
        "warnings.simplefilter('always')\n"
        "fcn, _ = parse_function('a*b')\n"
        "print(fcn(np.array([np.inf]), np.array([0.0]))[0])\n"
        "fcn, _ = parse_function('ln(a)')\n"
        "print(fcn(0.0))\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert result.stdout.split() == ["nan", "-inf"]
    assert "RuntimeWarning: invalid value encountered in multiply" in result.stderr
    assert "RuntimeWarning: divide by zero encountered in log" in result.stderr


@pytest.mark.parametrize("name", ["import", "builtins", "build_class"])
def test_builtin_dunder_names_are_not_reachable(name):
    # Functions get a builtins dict containing '__import__' (#587). Names in a function, including ones that
    # NFKC-normalise to a dunder name, must still only refer to the function's own arguments, and calling them must be
    # rejected, so that nothing in the builtins can be reached (#572)
    U = FULLWIDTH_LOW_LINE
    dunder = f"_{U}{name}_{U}"
    fcn, deps = parse_function(dunder)
    assert deps == (f"__{name}__",)
    assert fcn("argument") == "argument"
    with pytest.raises(ValueError):
        parse_function(dunder + "('os')")
