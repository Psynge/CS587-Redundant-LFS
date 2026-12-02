from lfs import *
from mirror import for_each_mirror
import os
import pytest

# Every test body below runs twice, once per mirror log (active, backup),
# via for_each_mirror/subtests: same commands against both, so a single test
# function still verifies that the two logs stay identical.

# Basic lookup correctness is tested in test_create. This checks an error
# condition.
def test_lookup_invalid_inode(subtests):
    def body(logname):
        # Remove any journal if it already exists
        try:
            os.remove(logname)
        except FileNotFoundError:
            pass

        # Use LFS_Log to create a new journal
        l = LFS_Log(logname)

        # Lookup on an invalid inode must fail
        with pytest.raises(LFSError):
            l.lookup(2, ".")

    for_each_mirror(subtests, body)

# Basic stat correctness is tested in test_create. This checks an error
# condition.
def test_stat_invalid_inode(subtests):
    def body(logname):
        # Use LFS_Log to open the journal
        l = LFS_Log(logname)

        # Stat on an invalid inode must fail
        with pytest.raises(LFSError):
            l.stat(2)

    for_each_mirror(subtests, body)

# Basic read correctness is tested in test_create. This checks an error
# condition.
def test_read_invalid_inode(subtests):
    def body(logname):
        # Use LFS_Log to open the journal
        l = LFS_Log(logname)

        # Read on an invalid inode must fail
        with pytest.raises(LFSError):
            l.read(2, 0)

    for_each_mirror(subtests, body)

# Basic read correctness is tested in test_create. This checks an error
# condition.
def test_read_past_file_end(subtests):
    def body(logname):
        # Use LFS_Log to open the journal
        l = LFS_Log(logname)

        # Read on a block past the end of the file must fail
        with pytest.raises(LFSError):
            l.read(0, 4)

    for_each_mirror(subtests, body)

# Basic read correctness is tested in test_create. This checks an error
# condition.
def test_read_before_file_begin(subtests):
    def body(logname):
        # Use LFS_Log to open the journal
        l = LFS_Log(logname)

        # Read on a negative block number must fail
        with pytest.raises(LFSError):
            l.read(0, -1)

    for_each_mirror(subtests, body)
