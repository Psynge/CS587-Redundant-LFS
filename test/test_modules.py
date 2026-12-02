from lfs import *
import os
import pytest

# Uses its own file names, distinct from "lfstest.log", so it doesn't disturb
# the shared log state the other test files build on across runs. module_size
# is passed explicitly rather than through LFS_MODULE_SIZE, so this file's
# assertions hold regardless of how the suite as a whole is invoked.
PRIMARY = "lfstest_modules.log"
BACKUP = PRIMARY + ".mirror"
MODULE_SIZE = 4096

def _cleanup():
    for fname in (PRIMARY, BACKUP):
        try:
            os.remove(fname)
        except FileNotFoundError:
            pass

def _read_bytes(fname):
    with open(fname, "rb") as f:
        return f.read()

# Every inode in use, read via the same private helper LFS_Log itself uses,
# so blockaddr entries (not reachable through stat()) can be checked.
def _inodes_in_use(l):
    for inum, offset in enumerate(l.imap):
        if offset != -1:
            yield l._resolve_inode(inum)

def test_fresh_image_is_four_modules():
    _cleanup()

    l = LFS_Log(PRIMARY, module_size=MODULE_SIZE)
    l = None

    # checkpoint, root directory block, root inode, imap piece 0: four
    # modules of 4096 bytes each.
    assert os.stat(PRIMARY).st_size == 16384
    assert os.stat(BACKUP).st_size == 16384
    assert _read_bytes(PRIMARY) == _read_bytes(BACKUP)

def test_module_alignment_and_reopen_after_mixed_ops():
    _cleanup()

    l = LFS_Log(PRIMARY, module_size=MODULE_SIZE)

    # Mix creat, write, and unlink so every kind of appended record (data
    # block, inode, imap piece, directory block) exists at least once.
    l.creat(0, LFS_REGULAR_FILE, "a.bin")
    fnum_a = l.lookup(0, "a.bin")
    l.write(fnum_a, bytes([0xaa]) * 4096, 0)
    l.write(fnum_a, bytes([0xbb]) * 4096, 2)

    l.creat(0, LFS_DIRECTORY, "d")
    dnum = l.lookup(0, "d")
    l.creat(dnum, LFS_REGULAR_FILE, "b.bin")
    l.unlink(dnum, "b.bin")

    filesize = os.stat(PRIMARY).st_size
    assert l.loglen % MODULE_SIZE == 0
    assert l.loglen == filesize

    for v in l.checkpoint.imapents:
        if v != -1:
            assert v % MODULE_SIZE == 0

    for v in l.imap:
        if v != -1:
            assert v % MODULE_SIZE == 0

    for inode in _inodes_in_use(l):
        for addr in inode.blockaddr:
            if addr != -1:
                assert addr % MODULE_SIZE == 0

    assert _read_bytes(PRIMARY) == _read_bytes(BACKUP)

    l = None

    # Reopening in module mode must read everything back correctly.
    l2 = LFS_Log(PRIMARY, module_size=MODULE_SIZE)
    fnum_a2 = l2.lookup(0, "a.bin")
    assert fnum_a2 == fnum_a
    type_, size = l2.stat(fnum_a2)
    assert type_ == LFS_REGULAR_FILE
    assert size == 3 * 4096
    assert l2.read(fnum_a2, 0) == bytes([0xaa]) * 4096
    assert l2.read(fnum_a2, 1) == bytes(4096)
    assert l2.read(fnum_a2, 2) == bytes([0xbb]) * 4096

    dnum2 = l2.lookup(0, "d")
    assert dnum2 == dnum
    with pytest.raises(LFSError):
        l2.lookup(dnum2, "b.bin")

    l2 = None
    assert _read_bytes(PRIMARY) == _read_bytes(BACKUP)
