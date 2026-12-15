# Test quiet context

import subprocess
import sys
import textwrap

import pytest

import atomica as at

testdir = at.parent_dir()
tmpdir = testdir / "temp"


def test_file_logging():
    fname = tmpdir / "log.txt"

    at.start_logging(fname)
    at.logger.info("test")

    # Check that after logging is stopped, output is not added to the file
    at.stop_logging()
    at.logger.info("test2")
    assert open(fname).readlines()[-1].strip().split()[-1] == "test"

    at.start_logging(fname)
    at.logger.info("test3")
    at.start_logging(fname)
    at.logger.info("test4")
    at.start_logging(fname, reset=True)
    at.logger.info("test5")
    at.stop_logging()


def test_quiet():
    # Nothing should be printed out by this test
    logger_level = at.logger.getEffectiveLevel()

    with at.Quiet():
        at.demo("sir")

    with at.Quiet(False):
        at.demo("sir")

    assert at.logger.getEffectiveLevel() == logger_level, "Logger level has been permanently changed"


def test_logging_does_not_patch_exc_info(tmp_path):
    # start_logging() previously replaced sys.exc_info, so calling it, or handling an exception that
    # was inspected with it, wrote spurious "UNCAUGHT EXCEPTION" entries to the log (#583)
    fname = tmp_path / "log.txt"
    original_exc_info = sys.exc_info
    at.stop_logging()  # Make sure a new log file is started
    try:
        at.start_logging(fname)
        assert sys.exc_info is original_exc_info
        sys.exc_info()
        try:
            1 / 0
        except ZeroDivisionError:
            sys.exc_info()
            at.logger.debug("handled")
    finally:
        at.stop_logging()
    assert "UNCAUGHT EXCEPTION" not in fname.read_text()


def test_excepthook_logs_and_is_restored(tmp_path):
    # The excepthook should log the exception, call the previous hook, not stack up when logging is
    # started again, and be restored when logging is stopped
    fname = tmp_path / "log.txt"
    calls = []

    def previous_hook(*args):
        calls.append(args)

    at.stop_logging()  # Make sure a new log file is started
    original_hook = sys.excepthook
    sys.excepthook = previous_hook
    try:
        at.start_logging(fname)
        at.stop_logging()
        assert sys.excepthook is previous_hook

        at.start_logging(fname)
        at.start_logging(fname)
        at.start_logging(fname, reset=True)
        assert sys.excepthook is not previous_hook

        try:
            raise ValueError("test exception")
        except ValueError:
            sys.excepthook(*sys.exc_info())

        at.stop_logging()
        assert sys.excepthook is previous_hook
    finally:
        at.stop_logging()
        sys.excepthook = original_hook

    assert len(calls) == 1 and calls[0][0] is ValueError
    log = fname.read_text()
    assert log.count("UNCAUGHT EXCEPTION") == 1
    assert "ValueError: test exception" in log


def test_uncaught_exception_logged_in_subprocess(tmp_path):
    # An exception that is not caught is written to the log file and still printed as normal
    fname = tmp_path / "log.txt"
    code = f"""
import atomica as at
at.start_logging({str(fname)!r})
raise ValueError("test exception")
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300)
    assert result.returncode != 0
    assert "ValueError: test exception" in result.stderr
    assert result.stderr.count("UNCAUGHT EXCEPTION") == 0  # Only written to the file, not printed to the console
    log = fname.read_text()
    assert log.count("UNCAUGHT EXCEPTION") == 1
    assert "ValueError: test exception" in log


def test_uncaught_exception_logged_in_ipython(tmp_path):
    # IPython does not use sys.excepthook for exceptions in cells, so a custom exception handler is used
    pytest.importorskip("IPython")
    fname = tmp_path / "log.txt"
    code = textwrap.dedent(
        f"""
        from IPython.core.interactiveshell import InteractiveShell
        import atomica as at
        shell = InteractiveShell.instance()
        at.start_logging({str(fname)!r})
        result = shell.run_cell("raise ValueError('test exception')")
        assert isinstance(result.error_in_exec, ValueError)
        at.stop_logging()
        assert shell.custom_exceptions == ()
        print("DONE")
        """
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300)
    assert "DONE" in result.stdout, result.stdout + result.stderr
    assert "ValueError" in result.stdout + result.stderr  # The traceback is still shown by IPython
    log = fname.read_text()
    assert log.count("UNCAUGHT EXCEPTION") == 1
    assert "ValueError: test exception" in log


if __name__ == "__main__":
    test_quiet()
    test_file_logging()
