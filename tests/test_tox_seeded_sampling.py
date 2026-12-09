# Tests for reproducible (seeded) sampling with Project.run_sampled_sims

import logging

import numpy as np
import pytest

import atomica as at

testdir = at.parent_dir()


@pytest.fixture(scope="module")
def project():
    # Quieten the logger for these tests, and restore it afterwards so that later tests run in the
    # same process (e.g. by the same pytest-xdist worker) see the original level
    original_level = at.logger.level
    at.logger.setLevel(logging.ERROR)
    P = at.Project(framework=testdir / "test_uncertainty_framework.xlsx", databook=testdir / "test_uncertainty_databook.xlsx", do_run=False)
    progset = at.ProgramSet.from_spreadsheet(testdir / "test_uncertainty_high_progbook.xlsx", project=P)
    instructions = at.ProgramInstructions(start_year=2018, alloc=progset)
    yield P, progset, instructions
    at.logger.setLevel(original_level)


def outputs(results) -> np.ndarray:
    """
    Return the values of one output for every sample and result, for comparing sets of samples

    """

    return np.array([[res.get_variable("all_tx")[0].vals for res in sample] for sample in results])


def run(project, use_programs, **kwargs):
    P, progset, instructions = project
    if use_programs:
        return P.run_sampled_sims("default", progset=progset, progset_instructions=instructions, **kwargs)
    else:
        return P.run_sampled_sims("default", **kwargs)


@pytest.mark.parametrize("use_programs", [False, True])
def test_same_seed_same_samples(project, use_programs):
    a = run(project, use_programs, n_samples=4, rand_seed=1)
    b = run(project, use_programs, n_samples=4, rand_seed=1)
    assert np.array_equal(outputs(a), outputs(b))

    # Each sample should differ from the others
    vals = outputs(a)
    assert all(not np.array_equal(vals[0], vals[i]) for i in range(1, len(vals)))


@pytest.mark.parametrize("use_programs", [False, True])
def test_different_seed_different_samples(project, use_programs):
    a = run(project, use_programs, n_samples=2, rand_seed=1)
    b = run(project, use_programs, n_samples=2, rand_seed=2)
    assert not np.array_equal(outputs(a), outputs(b))


@pytest.mark.parametrize("use_programs", [False, True])
def test_start_sample(project, use_programs):
    # Running in chunks, or one sample at a time, gives the same samples as a single call
    full = outputs(run(project, use_programs, n_samples=5, rand_seed=3))
    chunks = np.concatenate([outputs(run(project, use_programs, n_samples=2, rand_seed=3)), outputs(run(project, use_programs, n_samples=3, rand_seed=3, start_sample=2))])
    one_at_a_time = np.concatenate([outputs(run(project, use_programs, n_samples=1, rand_seed=3, start_sample=i)) for i in range(5)])
    assert np.array_equal(full, chunks)
    assert np.array_equal(full, one_at_a_time)


@pytest.mark.parametrize("use_programs", [False, True])
def test_parallel_matches_serial(project, use_programs):
    serial = run(project, use_programs, n_samples=4, rand_seed=4)
    parallel = run(project, use_programs, n_samples=4, rand_seed=4, parallel=True, num_workers=2)
    # The samples are identical, but simulations in worker processes can differ from the main process at the
    # level of floating point rounding (~1e-15 relative), so compare with a tight tolerance rather than exactly
    np.testing.assert_allclose(outputs(serial), outputs(parallel), rtol=1e-10, atol=0)
    # Different seeds would give differences many orders of magnitude larger than this tolerance
    assert not np.allclose(outputs(serial), outputs(run(project, use_programs, n_samples=4, rand_seed=5)), rtol=1e-10, atol=0)


def test_unseeded_uses_global_random_state(project):
    # Without rand_seed, sampling still uses numpy's global random state, as in previous versions
    np.random.seed(5)
    a = run(project, True, n_samples=2)
    np.random.seed(5)
    b = run(project, True, n_samples=2)
    assert np.array_equal(outputs(a), outputs(b))


def test_start_sample_requires_seed(project):
    with pytest.raises(ValueError):
        run(project, False, n_samples=1, start_sample=1)
    with pytest.raises(ValueError):
        run(project, False, n_samples=1, rand_seed=1, start_sample=-1)


def test_parset_sample_with_generator(project):
    P, progset, _ = project
    parset = P.parsets["default"]

    def sampled_values(rng):
        sampled = parset.sample(rng_sampler=rng)
        return [v for par in sampled.all_pars() for ts in par.ts.values() for v in ts.vals]

    assert sampled_values(np.random.default_rng(6)) == sampled_values(np.random.default_rng(6))
    assert sampled_values(np.random.default_rng(6)) != sampled_values(np.random.default_rng(7))
