# Check that model results do not depend on Python's string hash randomisation
# (PYTHONHASHSEED), which changes the iteration order of sets of names

import os
import pickle
import subprocess
import sys

import numpy as np
import pytest

SCRIPT = """
import pickle, sys
import atomica as at
at.logger.setLevel("ERROR")
res = at.demo(sys.argv[1], do_run=True, addprogs=False).results[-1]
out = {}
for pop in res.model.pops:
    for v in pop.comps + pop.characs + pop.pars:
        out[(pop.name, v.name)] = v.vals
with open(sys.argv[2], "wb") as f:
    pickle.dump(out, f)
"""


def run_with_hashseed(demo: str, seed: int, tmp_path) -> dict:
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = str(seed)
    fname = tmp_path / f"{demo}_{seed}.pkl"
    subprocess.run([sys.executable, "-c", SCRIPT, demo, str(fname)], env=env, capture_output=True, check=True)
    with open(fname, "rb") as f:
        return pickle.load(f)


@pytest.mark.parametrize("demo", ["cervicalcancer"])
def test_hashseed_reproducibility(demo, tmp_path):
    a = run_with_hashseed(demo, 1, tmp_path)
    b = run_with_hashseed(demo, 2, tmp_path)
    assert a.keys() == b.keys()
    for key in a:
        assert np.array_equal(a[key], b[key], equal_nan=True), f"{key} differs between hash seeds"
