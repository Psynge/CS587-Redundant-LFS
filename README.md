# LFS Programming Assignment

## Redundant LFS final project

This repo is a log-structured file system (LFS) implemented in Python
(`src/lfs-py.py`), extended for a final project on redundancy and
self-repair: every log record can be mirrored to a backup copy
(`LFS_Log(backup=...)`), the log can be laid out in fixed-size modules
(`LFS_MODULE_SIZE` / `module_size=`), each module can be stored as a
primary/twin file pair (`module_files=True`), and a damaged copy can be
detected and repaired automatically (`repair="none"|"eager"|"deferred"`,
or `LFS_REPAIR`). `manualRedundant_LFS` (see "Manual trace CLI" below)
drives the module-files backend interactively and traces every module
access.

### Build

Building needs `pytest` and `pytest-cmake` so CMake's `find_package(Pytest
REQUIRED)` can find them. `.venv` is gitignored, so a fresh clone has none
yet; create it and install both first:

```
python3 -m venv .venv
.venv/bin/pip install pytest pytest-cmake
```

CMake does not look in `.venv` unless you point `CMAKE_PREFIX_PATH` at it:

```
cmake -S . -B build -DENABLE_LFS_C_LIBRARY=OFF -DCMAKE_PREFIX_PATH="$PWD/.venv"
cmake --build build
```

Without `CMAKE_PREFIX_PATH` set this way, configure fails with "Could not
find a package configuration file provided by Pytest" even after
installing `pytest`/`pytest-cmake` into `.venv`, because it's looking at
the system `cmake`/`python3`, not the venv. This generates
`build/src/lfs.py` from `src/lfs-py.py` (see "Building and testing
infrastructure" below for the C-library alternative) and the
pytest-discovered CTest suite under `build/test`.

### Run the tests

The project test suite lives in `test/` and uses pytest, via the `.venv`
created above:

```
cd build
PYTHONPATH=$PWD/src ../.venv/bin/python3 -m pytest -q ../test
```

(or `ctest` from `build/` once configured, which runs the same cases
through CTest). Expect 45 passed in a few seconds.

### Rerun the final-report experiments

Both experiment scripts are plain Python 3 standard library — no extra
packages beyond what building/testing already needs — and are meant to be
run from the repo root.

**`test/rlfs_experiments.py`** compares plain LFS (Project 2 baseline,
`lfs-py.py` at commit `b5e3457`) against this repo's Redundant LFS
(`main`) across configurations: no redundancy, byte-packed vs 4096-byte
modules, and the module-files backend under each repair mode. It needs
the baseline's `lfs.py` checked out separately, since the current
`src/lfs-py.py` has since changed:

```
mkdir -p baseline
git show b5e3457:src/lfs-py.py > baseline/lfs.py
python3 test/rlfs_experiments.py --baseline baseline/ --rlfs build/src/ --out results/
```

Writes `results/workload_raw.csv` (time, disk footprint, peak heap for a
mixed 100-file/20-directory workload, 20 trials per configuration),
`results/failure_raw.csv` (read latency with 0/1/2/4/8 failed data
modules, 200 reps per case), and `results/failure_outcomes.jsonl`
(correct/wrong-data/error counts per case). Takes several minutes at the
default trial counts (dominated by the 200-rep failure sweep); pass
`--trials` / `--fail-reps` to shrink it for a quick check.

**`test/failure_workload.py`** runs a similar mixed workload against the
module-files backend specifically, under every combination of repair mode
(none/eager/deferred), which copy fails (primary/twin/both), and how many
modules are hit (0/1/4/16/64, capped at 4 for "both"):

```
python3 test/failure_workload.py build/src results/failure_workload_raw.csv 20
```

Takes `LFSDIR` (a directory holding `lfs.py`, here `build/src`), an output
CSV path, and trials per case as positional arguments. Writes one row per
trial (mode, kind, k, outcome, repairs done, latency) to the given CSV.
With 20 trials per case this takes on the order of a minute.

Neither script touches `src/lfs-py.py` or the existing `test/test_*.py`
suite; `baseline/`, `build/`, and any stray `*.log`/`*.mirror`/`*.modules`
files they leave behind are gitignored and should not be committed.

In this assignment, you will implement a simple log-structured file system in 
either C or Python. The testing interface uses python, but I've also provided
interface code so that an implementation in C can be called by the Python 
testing code.

## Building and testing infrastructure

Because the LFS assignment code is a mixture of C and Python code, building and 
testing it is somewhat complicated. First:
  1. Edit CMakeLists.txt to set ENABLE_LFS_C_LIBRARY to either "ON" or "OFF" 
  depending on if you plan to implement the library purely in C ("ON") with 
  the provided python interface code tying it to the test cases, or purely 
  in Python ("OFF") if you do not plan to write the interface in C.
  2. Run the script `compile.sh` (e.g. by running `./compile.sh` from the 
  command line) to download the relevant test submodule and build the initial 
  code and tests. After this is done, you should be able to compile and test 
  simply by running "make" and "make test" in the build directory.
  3. Change to the 'build' directory and run 'make test' to run currently 
  deployed testcases. 

## Submitting your work

You cannot push to `main`. Commit on a branch, open a pull request against
`main`, and merge it yourself once the `build` check passes; nobody has to
review it first. The `build` check only configures and compiles, so it passes
from your first commit and a pull request never waits on the assignment
working. The test results are reported alongside it and do not block the
merge.

You are graded on `main` as it stands when your write access ends at the
deadline, so merge your branch before then. Work left in an open pull request
is not graded.

## On-Disk File System: A Log-Structured File System

Your on-disk file system structures will roughly follow that of the
log-structured file system discussed in class and presented
[here](https://pages.cs.wisc.edu/~remzi/OSTEP/file-lfs.pdf). The specific
format of the log you will use is included in the provided C and
Python files. Specifically
  * On-disk, the first structure in the log is a single checkpoint region.
  The checkpoint contain a disk pointer (a file offset) to the current end 
  of the log as well as pointers to pieces of the inode map. It assumes 
  there are a maximum of 4096 inodes and that each piece of the inode map 
  has 16 entries.

  * After the checkpoint region, the on-disk image just consists of an 
  ever-growing log (i.e., no cleaning). Thus, whenever you write to the disk, 
  you'll write all file system updates to the end of the log, and then update 
  the checkpoint region as need be. For example, if you are adding a new block 
  to a file, you will write the data block, new version of the inode, and a new
  piece of the inode map to the end of the log; when this write completes, you 
  will update the checkpoint region with the requisite new values. 

  * The inode map is just an array, indexed by inode number. Each entry is a 
  simple 4-byte integer, which is just the disk address of the location of the 
  inode in question. It is stored on disk in 16 entry pieces, your LFS code will
  read any valid pieces at startup to construct the runtime inode map, and 
  write new fragments of the inode map as part of log writes and updates to 
  the checkpoint region on where the current inode map fragments are in the log 
  when updating the checkpoint region after a log write.

  * Each inode is simple: a size field (the size of the file in bytes),
  a type field (regular or directory), and 14 direct pointers; thus, 
  the maximum file size is 14 times the 4KB block size, or 56 KB.

  * The other structure you'll have to manage on disk are directories. Each 
  directory has an inode, and points to one or more data blocks that contain 
  directory entries.  Each entry in the directory is 32 bytes: a name no 
  longer than 28 bytes (including a null terminator) and a (4 byte) inode 
  number. When a new directory is created, it should contain two entries: the 
  name `.` (dot), which refers to this new directory's inode number, and `..` 
  (dot-dot), which refers to the parent directory's inode number. For directory
  entries that are not yet in use (in an allocated 4-KB directory block), the 
  inode number should be set to -1. This way, utilities can scan through the 
  entries to check if they are valid.

When your library is initialized, it is passed the name of the file system image
file storing the log. If this file does not exist, the library should create
it, and initialize it properly, and force it to disk. Such initialization 
includes creating the checkpoint region, the initial inode map, and creating a 
single root directory with proper `.` and `..` entries. The root inode number 
should be 0.

When booting off of an existing image, your library should read in the 
checkpoint region (and keep an in-memory version of it), as well as the entire 
inode map and keep it in-memory, too.

## File System Library Python Interface

The LFS python interface is defined in `src/lfs-py.py` and is a class `LFS_Log`
that implements the methods below. The test cases drive this interface for both
languages: a Python implementation provides it directly, and a C implementation
reaches it through `src/lfs-c.py`, which translates the C return codes into the
same exceptions.

### Reporting failure

A method reports failure by raising `LFSError`, which is defined in the
interface file alongside `LFS_Log`. It reports success by returning; the
descriptions below give what each method returns.

Raise `LFSError`, or something you derive from it, and nothing else. The
tests check that a call fails with `pytest.raises(LFSError)`, so an
implementation that raises `ValueError`, `IndexError`, or
`NotImplementedError` where a failure is expected does not pass, and neither
does one that lets an exception escape from the Python runtime — an
`IndexError` out of an unchecked list subscript is a bug, not a detected
error. Validate the argument and raise `LFSError` yourself.

The message you pass to `LFSError` is for your own debugging; nothing checks
it.

### Methods

- `__init__(self, filename)`: Open the log image named by `filename`, or create
and initialize it if no such file exists. Raises `LFSError` if the file can
neither be opened nor created, or if it exists but does not hold a valid log.
- `__del__(self)`: Flush every update made through this object to disk and
close the log file. Raises nothing. A later `LFS_Log` on the same filename,
whether in this process or another, must see everything written through this
one, so any state you cached in memory has to reach the disk by the time this
returns.
- `lookup(self, pinum, name)`: Look `name` up in the directory `pinum` and
return its inode number. Raises `LFSError` if `pinum` is not an inode in use,
if `pinum` is not a directory, or if `name` is not in it.
- `stat(self, inum)`: Return the tuple `(type, size)` for `inum`, where `type`
is `LFS_REGULAR_FILE` or `LFS_DIRECTORY` and `size` is a byte count. Raises
`LFSError` if `inum` is not an inode in use.
- `write(self, inum, buffer, block)`: Write `buffer` over block number `block`
of `inum` and return nothing. `buffer` is a `bytes` object of length 4096, not
a string. Raises `LFSError` if `inum` is not an inode in use, if `block` is
outside 0 through 13, or if `inum` is a directory — directories are written
only through `creat` and `unlink`.
- `read(self, inum, block)`: Return block number `block` of `inum` as a `bytes`
object of length 4096. This works on directories as well as regular files; a
directory block comes back in the on-disk format described above, 128 entries
of 28 name bytes followed by a 4-byte inode number. Raises `LFSError` if `inum`
is not an inode in use, if `block` is outside 0 through 13, or if `block` is at
or past the end of the file.
- `creat(self, pinum, type, name)`: Create an empty file (`type` is
`LFS_REGULAR_FILE`) or directory (`type` is `LFS_DIRECTORY`) called `name` in
the directory `pinum`, and return nothing. Raises `LFSError` if `pinum` is not
an inode in use, if `pinum` is not a directory, if `name` is longer than 27
bytes, if no inode is free, or if `pinum` is full. If `name` is already in
`pinum`, this succeeds and changes nothing; see the note on idempotency below.
- `unlink(self, pinum, name)`: Remove `name` from the directory `pinum` and
return nothing. Raises `LFSError` if `pinum` is not an inode in use, if `pinum`
is not a directory, or if `name` is a directory that is not empty. If `name` is
not in `pinum`, this succeeds and changes nothing; see the note on idempotency
below.

## File System Library C Interface

If implemented in C, the file system image library should export the following 
interfaces as defined in `lfs.h`. The Python file lfs-c.py uses this interface
to implement the python interface above.

- `int LFS_Init(LFS_Handle_t *handle, char *filename)`: `LFS_Init()` takes the 
name of a file system image file and either opens the provided file system image
or, if the provided file does not exist, initializes an empty file system image.
The handle is updated to initialize any relevant (student-defined) data for 
implementing the provided calls below. Failure modes: cannot open/create 
provided filename, file exists but does not hold a valid log.
- `int LFS_Lookup(LFS_Handle_t *handle, int pinum, char *name)`: `LFS_Lookup()` 
takes the parent inode number (which should be the inode number of a directory) 
and looks up the entry `name` in it. The inode number of `name` is returned. 
Success: return inode number of name; failure: return -1. Failure modes: invalid
pinum, pinum is not a directory, name does not exist in pinum.
- `int LFS_Stat(LFS_Handle_t *handle, int inum, int *type, int *size)`: Returns 
basic information about the file specified by inum. Upon success, 
return 0, otherwise -1. Failure modes: inum does not exist. 
- `int LFS_Write(LFS_Handle_t *handle, int inum, char *buffer, int block)`: 
`LFS_Write()` writes a block of size 4096 bytes at the block offset specified by
`block`. Returns 0 on success, -1 on failure. Failure modes: invalid inum, 
invalid block, not a regular file (because you can't write to directories).
- `int LFS_Read(LFS_Handle_t *handle, int inum, char *buffer, int block)`: 
`LFS_Read()` reads a block specified by `block` into the buffer from file 
specified by `inum`. The routine should work for either a file or directory;
directories should return data in the format specified by
`LFS_DirEnt_t`. Success: 0, failure: -1. Failure modes: invalid inum,
invalid block (outside 0 through 13, or at or past the end of the file). 
- `int LFS_Creat(LFS_Handle_t *handle, int pinum, int type, char *name)`: `LFS_Creat()` makes a
file (`type == LFS_REGULAR_FILE`) or directory (`type == LFS_DIRECTORY`)
in the parent directory specified by `pinum` of name `name`. Returns 0 on
success, -1 on failure. Failure modes: pinum does not exist, pinum is not a
directory, name is too long, no inode is free, or pinum is full. If `name`
already exists, return success.
- `int LFS_Unlink(LFS_Handle_t *handle, int pinum, char *name)`: `LFS_Unlink()` removes the file or
directory `name` from the directory specified by `pinum`. 0 on success, -1
on failure. Failure modes: pinum does not exist, pinum is not a directory,
name is a directory that is NOT empty. Note that the name not existing is NOT
a failure by our definition.
- `int LFS_Close(LFS_Handle_t *handle)`: `LFS_Close()` just tells the library to 
force all of its data structures to disk, release any allocated data in the 
provided LFS Handle, and close the log file.

## Semantics Required by the Test Cases

The two interfaces above say when a call fails. These are the rules the test
cases check when it succeeds, and they apply whichever language you implement
in.

### Idempotency

Two calls are deliberately not failures in case the library wants to be used
by an RPC server to build a distributed file system, and a client that retries
a request it already completed must not get an error back:

  * `creat` of a name that already exists in the parent succeeds and leaves
  the directory alone. It does not create a second entry, and it does not
  allocate a second inode. This holds for `.` and `..` as well, which already
  exist in every directory. The `type` you ask for does not enter into it: a
  request for a directory where a regular file of that name exists is the same
  duplicate as any other, and still changes nothing.
  * `unlink` of a name that is not in the parent succeeds and changes nothing.

### Inode numbers

The root directory is inode 0, and the `..` entry of the root refers back to
inode 0. Every inode you allocate for a new file or directory is nonzero, and
no two files in use share an inode number at the same time. There are at most
4096 inodes.

`unlink` frees the inode as well as the directory entry, so `stat` of that
inode number fails afterwards and a later `creat` may hand the number out
again. Clearing the entry and leaving the inode map pointing at the inode
leaks it: nothing can reach the file, and nothing can reuse the number. The
freeing is an update like any other and has to reach the disk, because the
test cases close the log and reopen it to check.

### Sizes

`stat` reports a size in bytes, which is not the number of bytes anyone wrote:

  * A newly created regular file has size 0.
  * A regular file's size is 4096 times one more than the highest block number
  ever written to it. Writing only block 3 of an empty file gives it a size of
  16384, not 4096.
  * A directory's size is 4096 times the number of directory blocks it has. A
  newly created directory has one block, holding `.` and `..`, so its size is
  4096 — not 0, and not the 64 bytes those two entries occupy.
  * A directory grows by one block when its existing blocks are full. With 128
  entries to a block and 14 direct pointers, a directory holds at most 1792
  entries, two of which are `.` and `..`.

### Blocks that were never written

Writing block 3 of an empty file extends the file over blocks 0 through 3
without writing anything to blocks 0 through 2. Reading one of those blocks is
not an error: it is inside the file, so `read` returns 4096 zero bytes. Only a
block at or past the end of the file fails.

### A freshly initialized image

Initializing a new image writes exactly four things and nothing else: the
checkpoint region (4 bytes of log length and 256 4-byte inode map pointers,
1028 bytes), one data block for the root directory holding `.` and `..` (4096
bytes), the root inode (64 bytes), and the one inode map fragment that points
at the root inode (64 bytes). The file is therefore exactly 5252 bytes, with
the checkpoint region at offset 0 and no padding anywhere. The test cases
check that size, so do not reserve space you have not used.

## Grading

Each of the 28 test cases is scored on its own and carries its own points, so
work that passes some of them earns those points. The 100 points divide by
area:

| Area | Test file | Cases | Points |
| --- | --- | --- | --- |
| Initialization | `test_init.py` | 3 | 10 |
| Creating files and directories | `test_create.py` | 6 | 20 |
| Reading and writing | `test_read_write.py` | 6 | 25 |
| Unlinking | `test_unlink.py` | 6 | 15 |
| Detecting bad arguments | `test_simple_errors.py` | 5 | 15 |
| Stress | `test_stress.py` | 2 | 15 |

The cases within a file share one log image and run in order, each reopening
what the one before it left behind. That is how they check that your updates
reached the disk, and it means a bug that corrupts the log costs you the
later cases in that file too. Run the whole file rather than the single case
you are working on.

## Manual trace CLI

`manualRedundant_LFS` (repo root) drives the module-files backend one
command at a time, tracing every module access and printing a stats block
after each command. It always runs with `module_files=True`; pass
`--repair none|eager|deferred` (default `none`) to select the self-repair
mode. Each invocation is its own process; the image name you created with
`-i` is remembered between runs in `.lfs_trace_current` (gitignored).

Commands: `-i IMAGE` (create and select an image), `-d` (close the current
image), `-l PATH` (lookup), `-s PATH` (stat), `-c PATH` (creat), `-k PATH`
(mkdir), `-u PATH` (unlink), `-r PATH OFF LEN` (read and print bytes),
`-w PATH OFF TEXT` (write TEXT), `-m N [primary|twin|both]` (inject a
failure on module N, default `primary`). Paths are root-relative, e.g.
`/notes.txt`.

Example session: create an image, write and read a file, inject a primary
failure, then read again with eager repair on:

```
$ ./manualRedundant_LFS -i trace_demo.log
write CP M0 primary ok
write DIR M1 primary ok
write DIR M1 twin ok
write INODE M2 primary ok
write INODE M2 twin ok
write IM M3 primary ok
write IM M3 twin ok
read CP M0 primary ok
write CP M0 primary ok
--- stats ---
wall time:        0.001334s
modules read:     primary=1 twin=0
modules written:  primary=5 twin=3
bytes read:       4096
bytes written:    32768
twin fallbacks:   0
repairs done:     0
log end offset:   before=0 after=16384
modules in image: 4 total, 0 missing primary, 0 missing twin

$ ./manualRedundant_LFS -c /notes.txt
creat: 'notes.txt' type 1 in dir inode 0
read INODE M2 primary ok
read DIR M1 primary ok
read DIR M1 primary ok
write DIR M4 primary ok
write DIR M4 twin ok
write INODE M5 primary ok
write INODE M5 twin ok
write INODE M6 primary ok
write INODE M6 twin ok
write IM M7 primary ok
write IM M7 twin ok
read CP M0 primary ok
write CP M0 primary ok
result: created
--- stats ---
...
log end offset:   before=16384 after=32768
modules in image: 8 total, 0 missing primary, 0 missing twin

$ ./manualRedundant_LFS -w /notes.txt 0 "hello world"
lookup: 'notes.txt' in dir inode 0
stat: inode 1
write: inode 1 block 0
write DATA M8 primary ok
write DATA M8 twin ok
write INODE M9 primary ok
write INODE M9 twin ok
write IM M10 primary ok
write IM M10 twin ok
read CP M0 primary ok
write CP M0 primary ok
result: wrote 11 bytes
--- stats ---
...

$ ./manualRedundant_LFS -r /notes.txt 0 11
lookup: 'notes.txt' in dir inode 0
read: inode 1 block 0
read DATA M8 primary ok
result: bytes=b'hello world'
--- stats ---
...

$ ./manualRedundant_LFS -m 8 primary
result: injected failure on module 8 (primary)
--- stats ---
...
modules in image: 11 total, 1 missing primary, 0 missing twin

$ ./manualRedundant_LFS --repair eager -r /notes.txt 0 11
lookup: 'notes.txt' in dir inode 0
read: inode 1 block 0
read DATA M8 twin (primary missing) -> repaired
result: bytes=b'hello world'
--- stats ---
...
twin fallbacks:   1
repairs done:     1
modules in image: 11 total, 0 missing primary, 0 missing twin

$ ./manualRedundant_LFS -d
image 'trace_demo.log' cleared
```

## Relevant Chapters

Read this:
- [Log-structured File System](https://pages.cs.wisc.edu/~remzi/OSTEP/file-lfs.pdf)
