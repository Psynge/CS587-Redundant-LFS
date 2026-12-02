from lfs import *
from mirror import for_each_mirror
import os

# Every test body below runs twice, once per mirror log (active, backup),
# via for_each_mirror/subtests: same commands against both, so a single test
# function still verifies that the two logs stay identical.

def test_empty_journal_length(subtests):
    def body(logname):
        # Remove any journal if it already exists
        try:
            os.remove(logname)
        except FileNotFoundError:
            pass

        # Use LFS_Log to create a new journal
        l = LFS_Log(logname)
        # Close that log
        l = None;

        # Make sure it is the right length - it should have:
        # a Checkpoint region (4 + 256*4 = 1028 bytes)
        # a root directory block (4096 bytes) with '.' and '..' entries
        # a root inode (64 bytes)
        # a single inode map entry (16*4 = 64 bytes)
        # Total: 5252 bytes
        s = os.stat(logname)
        assert s.st_size == 5252

    for_each_mirror(subtests, body)

def test_root_directory_contents(subtests):
    def body(logname):
        # Use LFS_Log to open existing journal
        l = LFS_Log(logname)

        # Lookup '.' in the root inode and make sure it is inode 0
        assert l.lookup(0, ".") == 0

        # Lookup '..' in the root inode and make sure it is inode 0
        assert l.lookup(0, "..") == 0

    for_each_mirror(subtests, body)

def test_root_directory_stat(subtests):
    def body(logname):
        # Open the existing log
        l = LFS_Log(logname)

        # Stat the root directory
        type, size = l.stat(0)

        # It should be a directory
        assert type == LFS_DIRECTORY

        # Still with one block of data
        assert size == 4096

        # Release the log
        l = None

    for_each_mirror(subtests, body)
