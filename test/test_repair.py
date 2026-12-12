from lfs import *
import os
import random
import pytest

PRIMARY = "lfstest_repair.log"
FOLDER = PRIMARY + ".modules"

MODES = ["none", "eager", "deferred"]


def _cleanup():
    try:
        os.remove(PRIMARY)
    except FileNotFoundError:
        pass
    import shutil
    shutil.rmtree(FOLDER, ignore_errors=True)


def _module_pairs():
    pairs = {}
    for name in os.listdir(FOLDER):
        base, dot, rest = name.partition(".")
        if not dot or not base.isdigit():
            continue
        n = int(base)
        pairs.setdefault(n, [None, None])
        if rest == "log":
            pairs[n][0] = os.path.join(FOLDER, name)
        elif rest == "twin.log":
            pairs[n][1] = os.path.join(FOLDER, name)
    return pairs


def _make_files(l, nfiles):
    fnums = []
    for i in range(nfiles):
        name = "f{0}.bin".format(i)
        l.creat(0, LFS_REGULAR_FILE, name)
        fnum = l.lookup(0, name)
        l.write(fnum, bytes([i & 0xff]) * 4096, 0)
        fnums.append(fnum)
    return fnums


def _read_all(l, fnums):
    for fnum in fnums:
        l.read(fnum, 0)


def _victim_module(l, fnums):
    # A module actually holding a file's block 0 data, so a later read is
    # guaranteed to touch it (unlike a stale, superseded module nothing
    # still references).
    fnum = random.choice(fnums)
    inode = l._resolve_inode(fnum)
    return inode.blockaddr[0] // 4096


def test_repair_modes_on_random_module_failure(subtests):
    for mode in MODES:
        with subtests.test(mode=mode):
            _cleanup()
            l = LFS_Log(PRIMARY, module_files=True, repair=mode)
            fnums = _make_files(l, 10)
            victim = _victim_module(l, fnums)
            l = None

            pairs = _module_pairs()
            primary, twin = pairs[victim]
            which = random.choice(["primary", "twin"])
            target = primary if which == "primary" else twin
            os.remove(target)

            l2 = LFS_Log(PRIMARY, module_files=True, repair=mode)
            _read_all(l2, fnums)
            l2 = None

            if mode == "none":
                assert not os.path.exists(target)
            else:
                assert os.path.exists(target)
                with open(primary, "rb") as f:
                    pdata = f.read()
                with open(twin, "rb") as f:
                    tdata = f.read()
                assert pdata == tdata


def test_repair_modes_on_twin_missing(subtests):
    for mode in MODES:
        with subtests.test(mode=mode):
            _cleanup()
            l = LFS_Log(PRIMARY, module_files=True, repair=mode)
            fnums = _make_files(l, 10)
            victim = _victim_module(l, fnums)
            l = None

            pairs = _module_pairs()
            primary, twin = pairs[victim]
            os.remove(twin)

            l2 = LFS_Log(PRIMARY, module_files=True, repair=mode)
            _read_all(l2, fnums)
            l2 = None

            if mode == "none":
                assert not os.path.exists(twin)
            else:
                assert os.path.exists(twin)
                with open(primary, "rb") as f:
                    pdata = f.read()
                with open(twin, "rb") as f:
                    tdata = f.read()
                assert pdata == tdata


def test_env_var_sets_default_repair_mode(monkeypatch):
    _cleanup()
    monkeypatch.setenv("LFS_REPAIR", "eager")
    l = LFS_Log(PRIMARY, module_files=True)
    assert l.repair == "eager"
    l = None


def test_invalid_repair_mode_raises():
    _cleanup()
    with pytest.raises(LFSError):
        LFS_Log(PRIMARY, module_files=True, repair="bogus")


def test_repairs_done_counter_increases():
    _cleanup()
    l = LFS_Log(PRIMARY, module_files=True, repair="eager")
    fnums = _make_files(l, 5)
    victim = _victim_module(l, fnums)
    l = None

    pairs = _module_pairs()
    primary, twin = pairs[victim]
    os.remove(primary)

    l2 = LFS_Log(PRIMARY, module_files=True, repair="eager")
    assert l2.repairs_done == 0
    _read_all(l2, fnums)
    assert l2.repairs_done == 1
    l2 = None
