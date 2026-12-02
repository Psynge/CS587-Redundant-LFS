from lfs import *
from mirror import for_each_mirror
import os
import pytest

# Every test body below runs twice, once per mirror log (active, backup),
# via for_each_mirror/subtests: same commands against both, so a single test
# function still verifies that the two logs stay identical.

def test_unlink_empty_file(subtests):
    def body(logname):
        # Remove any journal if it already exists
        try:
            os.remove(logname)
        except FileNotFoundError:
            pass

        # Use LFS_Log to create a new journal
        l = LFS_Log(logname)

        # Create an empty regular file in the root directory
        l.creat(0, LFS_REGULAR_FILE, "empty.txt")

        # Make sure we can look it up
        fnum = l.lookup(0, "empty.txt")
        assert fnum > 0

        # Now unlink the file in the root directory
        l.unlink(0, "empty.txt")

        # Make sure we can no longer look it up
        with pytest.raises(LFSError):
            l.lookup(0, "empty.txt")

        # release the log object
        l = None

    for_each_mirror(subtests, body)

def test_unlink_empty_directory(subtests):
    def body(logname):
        l = LFS_Log(logname)

        # Create an empty directory in the root directory
        l.creat(0, LFS_DIRECTORY, "emptydir")

        # Make sure we can look it up
        fnum = l.lookup(0, "emptydir")
        assert fnum > 0

        # Now unlink the directory in the root directory
        l.unlink(0, "emptydir")

        # Make sure we cannot look it up
        with pytest.raises(LFSError):
            l.lookup(0, "emptydir")

        # release the log object
        l = None

    for_each_mirror(subtests, body)

def test_unlink_nonempty_directory(subtests):
    def body(logname):
        l = LFS_Log(logname)

        # Create an empty directory in the root directory
        l.creat(0, LFS_DIRECTORY, "emptydir")

        # Make sure we can look it up
        fnum = l.lookup(0, "emptydir")
        assert fnum > 0

        # Now make a file in the empty directory
        l.creat(fnum, LFS_REGULAR_FILE, "empty.txt")

        # Now try to unlink the directory in the root directory. This must fail.
        with pytest.raises(LFSError):
            l.unlink(0, "emptydir")

    for_each_mirror(subtests, body)

def test_unlink_nonexistent_file(subtests):
    def body(logname):
        l = LFS_Log(logname)
        l.creat(0, LFS_REGULAR_FILE, "empty.txt")
        l.unlink(0, "empty.txt")
        l.unlink(0, "empty.txt") # This should succeed to ensure idempotency

    for_each_mirror(subtests, body)

def test_unlink_frees_inode(subtests):
    def body(logname):
        l = LFS_Log(logname)

        # Create a file and remember the inode it was given
        l.creat(0, LFS_REGULAR_FILE, "transient.txt")
        fnum = l.lookup(0, "transient.txt")

        l.unlink(0, "transient.txt")

        # Unlinking has to free the inode, not just drop the directory entry, so
        # the inode is no longer in use and stat on it must fail.
        with pytest.raises(LFSError):
            l.stat(fnum)

        # release the log object
        l = None

    for_each_mirror(subtests, body)

def test_unlink_frees_inode_on_disk(subtests):
    def body(logname):
        # Reopening the log must not resurrect the inode freed above, so whatever
        # the implementation keeps in memory has to have reached the disk.
        l = LFS_Log(logname)

        l.creat(0, LFS_REGULAR_FILE, "transient.txt")
        fnum = l.lookup(0, "transient.txt")
        l.unlink(0, "transient.txt")
        l = None

        l = LFS_Log(logname)
        with pytest.raises(LFSError):
            l.stat(fnum)

    for_each_mirror(subtests, body)
