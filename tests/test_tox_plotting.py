import subprocess
import sys

import pytest
import atomica as at
import matplotlib.pyplot as plt
from atomica.utils import evaluate_plot_string


def test_evaluate_plot_string():
    assert evaluate_plot_string("inf:flow") == "inf:flow"
    assert evaluate_plot_string("[{'Cases': ['inf', 'rec']}]") == [{"Cases": ["inf", "rec"]}]
    assert evaluate_plot_string("{'Cases': {'Active': ['inf'], 'Recovered': ['rec']}}") == {"Cases": {"Active": ["inf"], "Recovered": ["rec"]}}
    assert evaluate_plot_string("[1, None]") == [1, None]


@pytest.mark.parametrize("spec", ["{**{'Cases': ['inf']}}", "[x]", "[max(1, 2)]", "[('inf', 'rec')]", "[{'inf'}]", "[-1]", "['a__b']", "['" + "x" * 1796 + "']"])
def test_invalid_plot_string(spec):
    with pytest.raises(ValueError):
        evaluate_plot_string(spec)


def test_invalid_plot_string_messages():
    # Errors name the plot string, so the offending row on the Plots sheet can be found
    with pytest.raises(ValueError, match=r"Call \('print\('x'\)'\).*plot was '\['inf', print\('x'\)\]'"):
        evaluate_plot_string("['inf', print('x')]")
    with pytest.raises(ValueError, match=r"Dictionary unpacking"):
        evaluate_plot_string("{**{'Cases': ['inf']}}")


def test_plot_string_code_is_not_run_with_optimizations():
    # Plot strings used to be checked with asserts and then passed to eval(), so with python -O they could run arbitrary
    # code from a framework file. The payload is harmless, and must be rejected without running under -O
    code = """
import builtins
from atomica.utils import evaluate_plot_string

try:
    evaluate_plot_string("[exec('import builtins; builtins._atomica_plot_string = True')]")
except ValueError:
    print('rejected')
assert not hasattr(builtins, '_atomica_plot_string'), 'The plot string was executed'
"""
    result = subprocess.run([sys.executable, "-O", "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "rejected"


@pytest.mark.parametrize("n_cols", [0, 1, 2])
@pytest.mark.parametrize("axis", ["outputs", "results", "pops"])
@pytest.mark.parametrize("legend_mode", ["together", "separate", ""])
def test_plot(n_cols, legend_mode, axis):

    P = at.demo("sir")
    d = at.PlotData(P.results[0], project=P)
    figs = at.plot_series(d, axis=axis, legend_mode=legend_mode, n_cols=n_cols)

    for fig in figs:
        plt.close(fig)
