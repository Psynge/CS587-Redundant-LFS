from lfs import *
from mirror import for_each_mirror
import os
import pytest

# Every test body below runs twice, once per mirror log (active, backup),
# via for_each_mirror/subtests: same commands against both, so a single test
# function still verifies that the two logs stay identical.

def test_create_empty_file(subtests):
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

        # Make sure we can look it up.
        fnum = l.lookup(0, "empty.txt")
        assert fnum > 0

        # release the log object
        l = None

    for_each_mirror(subtests, body)

def test_stat_empty_file(subtests):
    def body(logname):
        # Open the existing log
        l = LFS_Log(logname)

        # Look it the still existing empty file
        fnum = l.lookup(0, "empty.txt")
        assert fnum > 0

        # Stat the file and see if its type and size are right
        type, size = l.stat(fnum)
        assert type == LFS_REGULAR_FILE
        assert size == 0

        # release the log object
        l = None

    for_each_mirror(subtests, body)

def test_create_directory(subtests):
    def body(logname):
        # Open the existing log
        l = LFS_Log(logname)

        # Create an empty directory in the root directory
        l.creat(0, LFS_DIRECTORY, "testdir")

        # Look up the empty directory
        fnum = l.lookup(0, "testdir")
        assert fnum > 0

        # Check the inodes in the empty directory
        fnum1 = l.lookup(fnum, ".")
        assert fnum1 == fnum

        # Check the inodes in the empty directory
        fnum2 = l.lookup(fnum, "..")
        assert fnum2 == 0

        # Stat the root directory
        type, size = l.stat(fnum)

        # It should be a directory
        assert type == LFS_DIRECTORY

        # Still with one block of entries
        assert size == 4096

    for_each_mirror(subtests, body)

def test_create_long_name(subtests):
    def body(logname):
        # Open the existing log
        l = LFS_Log(logname)

        # Create a file with a long name. This must fail.
        with pytest.raises(LFSError):
            l.creat(0, LFS_REGULAR_FILE, "thisnameistoolongforcreatetosucceedwithitshouldfail.txt")

    for_each_mirror(subtests, body)

def test_create_duplicate_name(subtests):
    def body(logname):
        # Open the existing log
        l = LFS_Log(logname)

        # Try to create a duplicate ".". THIS SHOULD SUCCEED but not actually
        # make a duplicate
        l.creat(0, LFS_DIRECTORY, ".")

        # Now read the directory contents directly
        bytes = l.read(0, 0)

        # The returned root directory should have only one '.' in it.
        numdot = 0
        for i in range(0,128):
            str = bytes[i*32:i*32+28].split(b'\x00')[0].decode('utf-8')
            if str == ".":
                numdot = numdot + 1
        assert numdot == 1

    for_each_mirror(subtests, body)

def test_create_duplicate_name_other_type(subtests):
    def body(logname):
        # Open the existing log
        l = LFS_Log(logname)

        # An existing name is an existing name, whatever type is asked for. Asking
        # for a directory where "empty.txt" is already a regular file succeeds
        # like any other duplicate, and changes nothing.
        l.creat(0, LFS_DIRECTORY, "empty.txt")

        # The regular file is still there, still a regular file, still empty
        fnum = l.lookup(0, "empty.txt")
        type, size = l.stat(fnum)
        assert type == LFS_REGULAR_FILE
        assert size == 0

    for_each_mirror(subtests, body)
