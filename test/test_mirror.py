from lfs import *
import os

# Uses its own file names, distinct from "lfstest.log", so it doesn't disturb
# the shared log state the other test files build on across runs.
PRIMARY = "lfstest_mirror.log"
BACKUP = PRIMARY + ".mirror"

def _cleanup():
    for fname in (PRIMARY, BACKUP):
        try:
            os.remove(fname)
        except FileNotFoundError:
            pass

def _read_bytes(fname):
    with open(fname, "rb") as f:
        return f.read()

def test_mirror_stays_identical_through_init_creat_write_unlink():
    _cleanup()

    # Use LFS_Log with the default backup to create a new, mirrored journal
    l = LFS_Log(PRIMARY)

    # Create a file, write a block to it, then unlink it, so every kind of
    # append (data block, inode, inode map piece, checkpoint) is exercised.
    l.creat(0, LFS_REGULAR_FILE, "mirrored.bin")
    fnum = l.lookup(0, "mirrored.bin")
    b = bytes(bytearray(range(256)) * 16)
    l.write(fnum, b, 0)
    l.unlink(0, "mirrored.bin")

    # release the log object
    l = None

    assert os.path.exists(BACKUP)
    assert _read_bytes(PRIMARY) == _read_bytes(BACKUP)

def test_stale_backup_is_replaced_on_recreate():
    _cleanup()

    # Create a journal and let it mirror normally.
    l = LFS_Log(PRIMARY)
    l.creat(0, LFS_REGULAR_FILE, "first.txt")
    l = None
    assert _read_bytes(PRIMARY) == _read_bytes(BACKUP)

    # Make the backup stale and remove the primary, simulating a backup left
    # over from a prior, since-deleted primary.
    with open(BACKUP, "ab") as f:
        f.write(b"stale-trailer")
    os.remove(PRIMARY)

    # Recreating the primary must truncate and rebuild the stale backup from
    # scratch, not reuse or append to what was left behind.
    l = LFS_Log(PRIMARY)
    l = None

    assert _read_bytes(PRIMARY) == _read_bytes(BACKUP)
