"""
Implements the parameter function parser

Parameter functions are entered as strings in the Framework file.
This module implements the function parser that converts the string into
an executable Python representation.

"""

import ast
import builtins
import numpy as np
from functools import reduce, lru_cache

__all__ = ["parse_function"]


def sdiv(numerator, denominator):
    """
    Safe division by zero (return 0)

    This helper function returns division where ``0/0=0`` rather than ``np.nan``.

    :param numerator: The numerator of the operation (float, array)
    :param denominator: The denominator of the operation (float, array)
    :return: Array
    """

    if np.isscalar(numerator):
        if np.isscalar(denominator):
            # If both arguments are scalars, avoid creating any numpy arrays
            if numerator == 0:
                return 0.0
            elif denominator == 0:
                # If the denominator is 0, going via np.divide will return np.inf *and* display the expected RuntimeWarning
                return np.divide(numerator, denominator)
            else:
                return numerator / denominator
        else:
            # Return the output using np.divide, sized by the denominator
            return np.divide(numerator, denominator, out=np.zeros_like(denominator, dtype=float), where=numerator != 0)
    else:
        # Return the output using np.divide, sized by the numerator
        return np.divide(numerator, denominator, out=np.zeros_like(numerator, dtype=float), where=numerator != 0)


def vector_min(*args):
    """
    Repeated elementwise minimum

    Repeatedly call `np.minimum` so that both scalars and arrays are supported
    as well as >2 items.

    All arrays provided (if any) must be the same size

    Example:

        >>> vector_min([1,2],0,[-1,1])
        array([-1,  0])

    :param args: Scalars or arrays to take minimum over
    :return: Result of calling `np.minimum` repeatedly
        - Scalar if all inputs are scalar
        - np.array if any input is an array
    """
    return reduce(np.minimum, args)


def vector_max(*args):
    """
    Repeated elementwise maximum

    Repeatedly call `np.maximum` so that both scalars and arrays are supported
    as well as >2 items.

    All arrays provided (if any) must be the same size

    Example:

        >>> vector_max([1,2],5,[10,1])
        array([10,  5])

    :param args: Scalars or arrays to take maximum over
    :return: Result of calling `np.maximum` repeatedly
        - Scalar if all inputs are scalar
        - np.array if any input is an array
    """
    return reduce(np.maximum, args)


# Only calls to functions in the dict below will be permitted
supported_functions = {"max": vector_max, "min": vector_min, "exp": np.exp, "floor": np.floor, "SRC_POP_AVG": None, "TGT_POP_AVG": None, "SRC_POP_SUM": None, "TGT_POP_SUM": None, "STITCH_AVG": None, "STITCH_SUM": None, "pi": np.pi, "cos": np.cos, "sin": np.sin, "sqrt": np.sqrt, "ln": np.log, "rand": np.random.rand, "randn": np.random.randn, "sdiv": sdiv}

# Only these AST node types may appear in a parsed function. Anything else - attribute access, subscripts,
# comprehensions, lambdas, assignment expressions, keyword or starred arguments, bitwise operators, etc. - is
# rejected. The operator nodes and the Load context are listed because the visitor descends into them.
_ALLOWED_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.IfExp,
    ast.Constant,
    ast.Name,
    ast.Call,
    ast.Load,
    # Operators. Division is not listed because _DivTransformer has already replaced it with calls to sdiv
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Pow,
    ast.UAdd,
    ast.USub,
    ast.Not,
    ast.And,
    ast.Or,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
)

# The number of positional arguments that supported functions accept, as (minimum, maximum), where a maximum of None
# means there is no limit. The population aggregations (SRC_POP_AVG etc.) are not listed because model.py handles them
# separately, and they are never called as functions
_ARGUMENT_COUNTS = {
    "rand": (0, 0),  # Arguments to rand and randn are array dimensions, which would allow arbitrarily large allocations
    "randn": (0, 0),
    # The functions below are numpy ufuncs, for which a second positional argument is an output array that is written
    # to in place, so they must have exactly one argument
    "exp": (1, 1),
    "floor": (1, 1),
    "cos": (1, 1),
    "sin": (1, 1),
    "sqrt": (1, 1),
    "ln": (1, 1),
    "sdiv": (2, 2),
    "max": (1, None),
    "min": (1, None),
}

# The builtins available to parsed functions. Function expressions cannot refer to builtins - _FunctionVisitor only
# lets them refer to their own arguments and to supported_functions - so this is used only by the interpreter itself.
# When a function triggers a warning (e.g., numpy's 'invalid value encountered in multiply' for 0*inf), displaying the
# warning imports modules using the builtins of the frame that raised it, which is the parsed function (#587). An empty
# dict makes that import fail with KeyError: '__import__', so only '__import__' is provided. This is not a security
# boundary: the AST allow-list is (#572)
_FUNCTION_BUILTINS = {"__import__": builtins.__import__}


class _DivTransformer(ast.NodeTransformer):
    """
    Helper class to use sdiv everywhere

    This is a NodeTransformer that converts Div nodes into
    function nodes that call the sdiv function

    Modified from https://stackoverflow.com/a/51918098 by Aran-Fey

    """

    def visit_BinOp(self, node):
        lhs = self.visit(node.left)
        rhs = self.visit(node.right)

        if not isinstance(node.op, ast.Div):
            node.left = lhs
            node.right = rhs
            return node

        name = ast.Name("sdiv", ast.Load())
        args = [lhs, rhs]
        kwargs = []
        return ast.Call(name, args, kwargs)


class _FunctionVisitor(ast.NodeVisitor):
    """
    Validates a function AST against an allow-list and collects deduplicated dependency names

    Parameter functions come from framework files, so this allow-list is what stops a framework
    from running arbitrary code. It checks the parsed tree, in which identifiers have already been
    normalised, so it cannot be bypassed by alternative spellings of a name (e.g. fullwidth
    characters that NFKC-normalise to ``_``). Failures raise ``ValueError`` rather than using
    ``assert``, so the checks remain in place when Python runs with ``-O``.

    The visitor also converts numeric constants in the tree to floats (see ``visit_Constant``).
    """

    def __init__(self, fcn_str):
        self.fcn_str = fcn_str
        self.dep_list = []
        self.seen = set()

    def _reject(self, node, reason):
        try:
            source = ast.unparse(node)
        except Exception:
            source = type(node).__name__
        raise ValueError(f"{reason} ('{source}') is not supported in functions (function was '{self.fcn_str}')")

    def generic_visit(self, node):
        # Every node without a dedicated visit_ method comes through here
        if not isinstance(node, _ALLOWED_NODES):
            self._reject(node, type(node).__name__)
        super().generic_visit(node)

    def visit_Constant(self, node):
        # Only numbers are allowed, and they are converted to floats. Unlike Python integers, floats cannot grow without
        # bound, so a function such as '9**9**9' overflows immediately rather than hanging while it computes a huge integer
        if type(node.value) not in (int, float):
            self._reject(node, f"A constant of type '{type(node.value).__name__}'")
        try:
            node.value = float(node.value)
        except OverflowError:
            self._reject(node, "A number too large to represent")

    def visit_Name(self, node):
        if not isinstance(node.ctx, ast.Load):
            self._reject(node, "Assigning to a name")
        if node.id not in supported_functions and node.id not in self.seen:
            self.seen.add(node.id)
            self.dep_list.append(node.id)

    def visit_Call(self, node):
        if not (isinstance(node.func, ast.Name) and node.func.id in supported_functions):
            self._reject(node.func, "Calling something other than a supported function")
        if node.func.id in _ARGUMENT_COUNTS:
            n_min, n_max = _ARGUMENT_COUNTS[node.func.id]
            n = len(node.args)
            if n < n_min or (n_max is not None and n > n_max):
                self._reject(node, f"Calling '{node.func.id}' with {n} argument{'' if n == 1 else 's'}")
        self.generic_visit(node)  # Keyword and starred arguments are rejected by generic_visit


def _build_positional_function(dep_list, body):
    """
    Wrap an expression AST in ``def _fcn(<deps>): return <body>``
    """

    args = ast.arguments(
        posonlyargs=[],
        args=[ast.arg(arg=name) for name in dep_list],
        vararg=None,
        kwonlyargs=[],
        kw_defaults=[],
        kwarg=None,
        defaults=[],
    )
    return ast.FunctionDef(name="_fcn", args=args, body=[ast.Return(value=body)], decorator_list=[])


# The cache is bounded so that long-running processes that parse functions from many frameworks (e.g., web
# applications) do not accumulate parsed functions indefinitely. Individual frameworks typically have at most a few
# hundred distinct functions
@lru_cache(maxsize=8192)
def parse_function(fcn_str: str) -> tuple:
    """
    Parses a string into a positional-call optimized Python function

    This function takes in the string representation of a function e.g. ``'x+y'`` and returns
    a Python function object together with the deduplicated names of the quantities the function
    depends on. The returned function is intended to be called positionally in that order:

    >>> fcn, deps = atomica.parse_function("x+y")
    >>> deps
    ("x", "y")
    >>> fcn(2, 3)
    5

    Note that for security, functions may only contain arithmetic (``+ - * / **``), comparisons,
    ``and``/``or``/``not``, conditional expressions (``a if b else c``), numbers, variable names, and
    calls to a subset of functions. These are mainly mathematical operations such as ``max`` or ``exp``.
    A full listing can be found in ``function_parser.py``. Anything else, such as attribute access
    (``x.y``), indexing (``x[0]``), strings, or comprehensions, raises a ``ValueError``. Numbers in the
    function are treated as floats.

    A common usage pattern is to assemble a positional argument vector using the tuple of
    dependencies returned by ``parse_function``. For example:

    >>> args = [2, 2]
    >>> fcn(*args)
    4

    The generated function uses ordinary Python positional-or-keyword parameters, so keyword calls
    still work, but note that positional argument are faster (and this is what ``model.py`` uses).

    :param fcn_str: A string containing a single Python expression
    :return: A tuple containing a function, and a deduplicated tuple of dependencies required by the function
    :raises ValueError: If the function contains anything other than the supported syntax and functions
    """

    if len(fcn_str) >= 1800:
        raise ValueError(f"Functions must be less than 1800 characters long (function was {len(fcn_str)} characters)")

    # Variable names cannot contain "__" in functions because ':' (e.g., in 'par:flow') is encoded as '___' below, so
    # 'a___b' written directly would otherwise be read as 'a:b'. This is a naming rule, not a security check - the
    # AST allow-list in _FunctionVisitor is what restricts what a function can do
    if "__" in fcn_str:
        raise ValueError(f"Cannot use double underscores in functions (function was '{fcn_str}')")

    original_fcn_str = fcn_str
    fcn_str = fcn_str.replace(":", "___")
    fcn_ast = ast.parse(fcn_str, mode="eval")
    fcn_ast = _DivTransformer().visit(fcn_ast)
    fcn_ast = ast.fix_missing_locations(fcn_ast)

    # Validate the same tree that gets compiled below, after the Div transformation
    visitor = _FunctionVisitor(original_fcn_str)
    visitor.visit(fcn_ast)
    dep_list = tuple(visitor.dep_list)

    func_def = _build_positional_function(dep_list, fcn_ast.body)
    module = ast.fix_missing_locations(ast.Module(body=[func_def], type_ignores=[]))
    compiled_code = compile(module, filename="<ast>", mode="exec")
    namespace = {"__builtins__": _FUNCTION_BUILTINS, **supported_functions}
    exec(compiled_code, namespace)

    return namespace["_fcn"], dep_list


# Example usage below - This can be moved to documentation later.
if __name__ == "__main__":
    f_string = "exp(x)+y**2"
    fcn, dep_list = parse_function(f_string)
    print(dep_list)
    print(fcn(1, 2))
    print(fcn(x=1, y=3))  # Keyword calls still work, but the model hot path uses positional calls
