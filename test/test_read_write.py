from lfs import *
from mirror import for_each_mirror
import os
import pytest

# Every test body below runs twice, once per mirror log (active, backup),
# via for_each_mirror/subtests: same commands against both, so a single test
# function still verifies that the two logs stay identical.

def test_single_write(subtests):
    def body(logname):
        # Remove any journal if it already exists
        try:
            os.remove(logname)
        except FileNotFoundError:
            pass

        # Use LFS_Log to create a new journal
        l = LFS_Log(logname)

        # Create an empty file in the root directory and look it up
        l.creat(0, LFS_REGULAR_FILE, "testfile.bin")
        fnum = l.lookup(0, "testfile.bin")
        assert fnum > 0

        # Stat the file and check its length
        type, size = l.stat(fnum)
        assert type == LFS_REGULAR_FILE
        assert size == 0

        # Create a 4k byte array to write to the file
        b = bytearray(4096)
        for i in range(4096):
            b[i] = (4096 - i) & 0xff

        # Write it to the file
        l.write(fnum, bytes(b), 0)

        # Stat the file and check its length
        type, size = l.stat(fnum)
        assert type == LFS_REGULAR_FILE
        assert size == 4096

        # Close the log
        l = None

    for_each_mirror(subtests, body)

def test_invalid_write(subtests):
    def body(logname):
        # Use LFS_Log to open the existing log
        l = LFS_Log(logname)

        fnum = l.lookup(0, "testfile.bin")
        assert fnum > 0

        # Create a 4k byte array to write to the file
        b = bytearray(4096)
        for i in range(4096):
            b[i] = (4096 - i) & 0xff

        # Write to invalid inode number
        with pytest.raises(LFSError):
            l.write(514, bytes(b), 0)

        # Write to invalid block number. The buffer has to be a bytes object here
        # too: ctypes rejects a bytearray before the write is ever attempted, which
        # would pass this test without the block number being checked at all.
        with pytest.raises(LFSError):
            l.write(fnum, bytes(b), 15)

    for_each_mirror(subtests, body)

def test_single_read(subtests):
    def body(logname):
        # Use LFS_Log to open the existing log
        l = LFS_Log(logname)

        # Read back the written block
        fnum = l.lookup(0, "testfile.bin")
        assert fnum > 0
        b = l.read(fnum, 0)

        # Check its length and contents
        assert len(b) == 4096
        for i in range(4096):
            assert b[i] == (4096 - i) & 0xff

        # Close the log
        l = None;

    for_each_mirror(subtests, body)

def test_second_write(subtests):
    def body(logname):
        # Use LFS_Log to open the existing log
        l = LFS_Log(logname)

        # Write a second block to the file
        fnum = l.lookup(0, "testfile.bin")
        assert fnum > 0

        # Create a 4k byte array to write to the file
        b = bytearray(4096)

        for i in range(4096):
            b[i] = (4096 - i) & 0xff
        # Write it to the file
        l.write(fnum, bytes(b), 1)

        # Stat the file and check its length
        type, size = l.stat(fnum)
        assert type == LFS_REGULAR_FILE
        assert size == 8192

        # Close the log
        l = None;

    for_each_mirror(subtests, body)

# Now write to the *fourth* block of the file, skipping the third
def test_skip_write(subtests):
    def body(logname):
        # Use LFS_Log to open the existing log
        l = LFS_Log(logname)

        # Write a second block to the file
        fnum = l.lookup(0, "testfile.bin")
        assert fnum > 0

        # Create a 4k byte array to write to the file
        b = bytearray(4096)

        for i in range(4096):
            b[i] = (4096 - i) & 0xff
        # Write it to the file
        l.write(fnum, bytes(b), 3)

        # Stat the file and check its length. It should be
        # *4* blocks long
        type, size = l.stat(fnum)
        assert type == LFS_REGULAR_FILE
        assert size == 16384

        # Close the log
        l = None;

    for_each_mirror(subtests, body)


# Test skip read - see what happens if we read from a skipped interior
# block in a file.
def test_skip_read(subtests):
    def body(logname):
        # Use LFS_Log to open the existing log
        l = LFS_Log(logname)

        fnum = l.lookup(0, "testfile.bin")
        assert fnum > 0

        # Block 2 hasn't been written but should still be in the file
        # since its inside the length. Read should return 4096 bytes of 0
        b = l.read(fnum, 2)
        assert len(b) == 4096
        for i in range(4096):
            assert b[i] == 0

        # Close the log
        l = None;

    for_each_mirror(subtests, body)
