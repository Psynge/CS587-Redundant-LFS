from lfs import *
import os
import random
import pytest

PRIMARY = "lfstest_modfiles.log"
FOLDER = PRIMARY + ".modules"

def _cleanup():
    try:
        os.remove(PRIMARY)
    except FileNotFoundError:
        pass
    import shutil
    shutil.rmtree(FOLDER, ignore_errors=True)

def _module_pairs():
    # Every module number present, as (primary_path, twin_path_or_None).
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

def _do_mixed_ops(l):
    l.creat(0, LFS_REGULAR_FILE, "a.bin")
    fnum_a = l.lookup(0, "a.bin")
    l.write(fnum_a, bytes([0xaa]) * 4096, 0)
    l.write(fnum_a, bytes([0xbb]) * 4096, 2)

    l.creat(0, LFS_DIRECTORY, "d")
    dnum = l.lookup(0, "d")
    l.creat(dnum, LFS_REGULAR_FILE, "b.bin")
    l.unlink(dnum, "b.bin")
    return fnum_a, dnum

def test_opening_fresh_image_creates_module_folder_and_marker():
    _cleanup()

    l = LFS_Log(PRIMARY, module_files=True)
    l = None

    assert os.path.isdir(FOLDER)
    assert os.path.isfile(PRIMARY)
    assert os.path.isfile(os.path.join(FOLDER, "0.log"))
    assert not os.path.exists(os.path.join(FOLDER, "0.twin.log"))

def test_every_module_matches_its_twin_after_mixed_ops():
    _cleanup()

    l = LFS_Log(PRIMARY, module_files=True)
    _do_mixed_ops(l)
    l = None

    pairs = _module_pairs()
    assert len(pairs) > 1
    for n, (primary, twin) in pairs.items():
        assert primary is not None
        if n == 0:
            assert twin is None
            continue
        assert twin is not None
        with open(primary, "rb") as f:
            pdata = f.read()
        with open(twin, "rb") as f:
            tdata = f.read()
        assert len(pdata) == 4096
        assert pdata == tdata

def test_operations_succeed_after_a_random_primary_is_deleted():
    _cleanup()

    l = LFS_Log(PRIMARY, module_files=True)
    fnum_a, dnum = _do_mixed_ops(l)
    l = None

    pairs = _module_pairs()
    candidates = [n for n in pairs if n != 0]
    victim = random.choice(candidates)
    primary, _ = pairs[victim]
    os.remove(primary)

    l2 = LFS_Log(PRIMARY, module_files=True)
    fnum_a2 = l2.lookup(0, "a.bin")
    assert fnum_a2 == fnum_a
    type_, size = l2.stat(fnum_a2)
    assert type_ == LFS_REGULAR_FILE
    assert size == 3 * 4096
    assert l2.read(fnum_a2, 0) == bytes([0xaa]) * 4096
    assert l2.read(fnum_a2, 2) == bytes([0xbb]) * 4096

    dnum2 = l2.lookup(0, "d")
    assert dnum2 == dnum

    l2.creat(0, LFS_REGULAR_FILE, "c.bin")
    cnum = l2.lookup(0, "c.bin")
    l2.write(cnum, bytes([0xcc]) * 4096, 0)
    assert l2.read(cnum, 0) == bytes([0xcc]) * 4096
    l2 = None

def test_both_copies_of_a_module_missing_raises_lfserror():
    _cleanup()

    l = LFS_Log(PRIMARY, module_files=True)
    fnum_a, dnum = _do_mixed_ops(l)
    # Target the module actually holding a.bin's block 0 data, so deleting
    # both copies is guaranteed to be hit on a later read (unlike a stale,
    # superseded module that nothing still references).
    inode = l._resolve_inode(fnum_a)
    victim = inode.blockaddr[0] // 4096
    l = None

    pairs = _module_pairs()
    primary, twin = pairs[victim]
    os.remove(primary)
    os.remove(twin)

    l2 = LFS_Log(PRIMARY, module_files=True)
    fnum_a2 = l2.lookup(0, "a.bin")
    with pytest.raises(LFSError):
        l2.read(fnum_a2, 0)
    l2 = None

def test_inject_failure_helper_deletes_requested_copies():
    _cleanup()

    l = LFS_Log(PRIMARY, module_files=True)
    _do_mixed_ops(l)

    pairs = _module_pairs()
    candidates = [n for n in pairs if n != 0]
    n = random.choice(candidates)
    primary, twin = pairs[n]

    l.inject_failure(n, which="primary")
    assert not os.path.exists(primary)
    assert os.path.exists(twin)

    l = None

def test_opening_existing_module_files_image_works():
    _cleanup()

    l = LFS_Log(PRIMARY, module_files=True)
    fnum_a, dnum = _do_mixed_ops(l)
    l = None

    l2 = LFS_Log(PRIMARY, module_files=True)
    fnum_a2 = l2.lookup(0, "a.bin")
    assert fnum_a2 == fnum_a
    type_, size = l2.stat(fnum_a2)
    assert type_ == LFS_REGULAR_FILE
    assert size == 3 * 4096
    assert l2.read(fnum_a2, 0) == bytes([0xaa]) * 4096
    assert l2.read(fnum_a2, 1) == bytes(4096)
    assert l2.read(fnum_a2, 2) == bytes([0xbb]) * 4096
    l2 = None
