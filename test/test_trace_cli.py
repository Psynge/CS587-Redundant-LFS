import os
import shutil
import subprocess
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
WRAPPER = os.path.join(REPO_ROOT, "manualRedundant_LFS")
IMAGE = "lfstest_trace_cli.log"
FOLDER = IMAGE + ".modules"
CURRENT_FILE = os.path.join(REPO_ROOT, ".lfs_trace_current")


def _cleanup():
    for path in (os.path.join(REPO_ROOT, IMAGE), CURRENT_FILE):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
    shutil.rmtree(os.path.join(REPO_ROOT, FOLDER), ignore_errors=True)


def _run(*args):
    result = subprocess.run(
        [WRAPPER] + list(args),
        cwd=REPO_ROOT, capture_output=True, text=True)
    assert result.returncode == 0, "command {0} failed: {1}".format(
        args, result.stderr)
    return result.stdout


def test_trace_cli_sequence_produces_trace_and_stats():
    _cleanup()
    try:
        out = _run("-i", IMAGE)
        assert "--- stats ---" in out
        assert "log end offset:" in out

        out = _run("-c", "/notes.txt")
        assert "creat:" in out
        assert "result: created" in out
        assert "--- stats ---" in out

        out = _run("-w", "/notes.txt", "0", "hello world")
        assert "write: inode" in out
        assert "result: wrote 11 bytes" in out

        out = _run("-r", "/notes.txt", "0", "11")
        assert "read: inode" in out
        assert "result: bytes=b'hello world'" in out

        # Find a module actually holding the file's data so a later read
        # is guaranteed to touch the induced failure.
        pairs_before = os.listdir(os.path.join(REPO_ROOT, FOLDER))
        candidates = [
            int(name.split(".")[0]) for name in pairs_before
            if name.endswith(".log") and not name.endswith(".twin.log")
            and name.split(".")[0] != "0"
        ]
        victim = max(candidates)

        out = _run("-m", str(victim), "primary")
        assert "result: injected failure on module {0}".format(victim) in out
        assert "missing primary" in out

        out = _run("--repair", "eager", "-r", "/notes.txt", "0", "11")
        assert "result: bytes=b'hello world'" in out
        assert "repairs done:     1" in out or "twin fallbacks:   1" in out

        out = _run("-d")
        assert "cleared" in out
    finally:
        _cleanup()


def test_trace_cli_mkdir():
    _cleanup()
    try:
        _run("-i", IMAGE)

        out = _run("-k", "/sub")
        assert "creat:" in out
        assert "result: created" in out
        assert "--- stats ---" in out

        out = _run("-s", "/sub")
        assert "stat:" in out
        assert "result: type=dir" in out

        out = _run("-c", "/sub/inner.txt")
        assert "result: created" in out

        out = _run("-l", "/sub/inner.txt")
        assert "lookup:" in out
        assert "result: inum=" in out

        out = _run("-d")
        assert "cleared" in out
    finally:
        _cleanup()
