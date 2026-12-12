#!/usr/bin/env python3
# A step-by-step trace CLI for the module-files backend. Always runs
# against module_files=True. Each invocation is its own process and
# performs exactly one command against the "current" image, whose
# filename is remembered in .lfs_trace_current (repo-root relative,
# gitignored) between invocations.
#
# Run via the `manualRedundant_LFS` wrapper at the repo root, or directly:
#   PYTHONPATH=build/src python3 scripts/lfs_trace.py -i demo.log
#   PYTHONPATH=build/src python3 scripts/lfs_trace.py -c /notes.txt
#   ...

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "build", "src"))
from lfs import LFS_Log, LFS_REGULAR_FILE, LFS_DIRECTORY, LFSError

CURRENT_FILE = ".lfs_trace_current"
BLOCK_SIZE = 4096


def _current_image():
    if not os.path.exists(CURRENT_FILE):
        print("no current image; run -i IMAGE first", file=sys.stderr)
        sys.exit(1)
    with open(CURRENT_FILE) as f:
        return f.read().strip()


def _resolve_path(l, path):
    # Walk PATH ("/" separated, root-relative) from the root directory
    # (inode 0), returning (parent_inum, leaf_name). An empty leaf name
    # means PATH is the root itself.
    parts = [p for p in path.split("/") if p]
    if not parts:
        return None, ""
    pinum = 0
    for part in parts[:-1]:
        pinum = l.lookup(pinum, part)
    return pinum, parts[-1]


class _Stats:
    def __init__(self):
        self.modules_read = {"primary": 0, "twin": 0}
        self.modules_written = {"primary": 0, "twin": 0}

    def observe(self, line):
        if line.startswith("read "):
            if " primary " in line:
                self.modules_read["primary"] += 1
            elif " twin " in line:
                self.modules_read["twin"] += 1
        elif line.startswith("write "):
            if " primary " in line:
                self.modules_written["primary"] += 1
            elif " twin " in line:
                self.modules_written["twin"] += 1


def _scan_modules(folder):
    pairs = {}
    if not os.path.isdir(folder):
        return pairs
    for name in os.listdir(folder):
        base, dot, rest = name.partition(".")
        if not dot or not base.isdigit():
            continue
        n = int(base)
        pairs.setdefault(n, [False, False])
        if rest == "log":
            pairs[n][0] = True
        elif rest == "twin.log":
            pairs[n][1] = True
    return pairs


def _print_stats(image, elapsed, stats, loglen_before, loglen_after, repairs_done,
                  twin_fallbacks):
    folder = image + ".modules"
    pairs = _scan_modules(folder)
    missing_primary = sum(1 for n, (p, t) in pairs.items() if not p)
    missing_twin = sum(1 for n, (p, t) in pairs.items() if n != 0 and not t)

    print("--- stats ---")
    print("wall time:        {0:.6f}s".format(elapsed))
    print("modules read:     primary={0} twin={1}".format(
        stats.modules_read["primary"], stats.modules_read["twin"]))
    print("modules written:  primary={0} twin={1}".format(
        stats.modules_written["primary"], stats.modules_written["twin"]))
    print("bytes read:       {0}".format(
        (stats.modules_read["primary"] + stats.modules_read["twin"]) * BLOCK_SIZE))
    print("bytes written:    {0}".format(
        (stats.modules_written["primary"] + stats.modules_written["twin"]) * BLOCK_SIZE))
    print("twin fallbacks:   {0}".format(twin_fallbacks))
    print("repairs done:     {0}".format(repairs_done))
    print("log end offset:   before={0} after={1}".format(loglen_before, loglen_after))
    print("modules in image: {0} total, {1} missing primary, {2} missing twin".format(
        len(pairs), missing_primary, missing_twin))


def _run_command(args):
    # Trace lines are buffered and printed only after the timer stops, so
    # the time spent printing them never counts toward wall time.
    trace_lines = []
    stats = _Stats()

    def trace(line):
        stats.observe(line)
        trace_lines.append(line)

    if args.init is not None:
        image = args.init
        start = time.perf_counter()
        l = LFS_Log(image, module_files=True, repair=args.repair, trace=trace)
        loglen_before, loglen_after = 0, l.loglen
        elapsed = time.perf_counter() - start
        with open(CURRENT_FILE, "w") as f:
            f.write(image)
        repairs_done = l.repairs_done
        twin_fallbacks = len(l.f.served_from_twin)
        l = None
        for line in trace_lines:
            print(line)
        _print_stats(image, elapsed, stats, loglen_before, loglen_after,
                     repairs_done, twin_fallbacks)
        return

    if args.drop:
        image = _current_image()
        start = time.perf_counter()
        l = LFS_Log(image, module_files=True, repair=args.repair, trace=trace)
        l = None
        elapsed = time.perf_counter() - start
        os.remove(CURRENT_FILE)
        for line in trace_lines:
            print(line)
        print("--- stats ---")
        print("wall time:        {0:.6f}s".format(elapsed))
        print("image '{0}' cleared".format(image))
        return

    image = _current_image()
    start = time.perf_counter()
    l = LFS_Log(image, module_files=True, repair=args.repair, trace=trace)
    loglen_before = l.loglen
    try:
        if args.lookup is not None:
            pinum, name = _resolve_path(l, args.lookup)
            inum = l.lookup(pinum, name)
            result = "inum={0}".format(inum)
        elif args.stat is not None:
            pinum, name = _resolve_path(l, args.stat)
            inum = l.lookup(pinum, name)
            type_, size = l.stat(inum)
            kind = "dir" if type_ == LFS_DIRECTORY else "file"
            result = "type={0} size={1}".format(kind, size)
        elif args.creat is not None:
            pinum, name = _resolve_path(l, args.creat)
            l.creat(pinum, LFS_REGULAR_FILE, name)
            result = "created"
        elif args.mkdir is not None:
            pinum, name = _resolve_path(l, args.mkdir)
            l.creat(pinum, LFS_DIRECTORY, name)
            result = "created"
        elif args.unlink is not None:
            pinum, name = _resolve_path(l, args.unlink)
            l.unlink(pinum, name)
            result = "unlinked"
        elif args.read is not None:
            path, off, length = args.read
            off, length = int(off), int(length)
            pinum, name = _resolve_path(l, path)
            fnum = l.lookup(pinum, name)
            data = bytearray()
            pos = off
            end = off + length
            while pos < end:
                block = pos // BLOCK_SIZE
                within = pos % BLOCK_SIZE
                take = min(BLOCK_SIZE - within, end - pos)
                block_data = l.read(fnum, block)
                data += block_data[within:within + take]
                pos += take
            result = "bytes={0!r}".format(bytes(data))
        elif args.write is not None:
            path, off, text = args.write
            off = int(off)
            buf = text.encode("utf-8")
            pinum, name = _resolve_path(l, path)
            fnum = l.lookup(pinum, name)
            type_, size = l.stat(fnum)
            pos = off
            remaining = buf
            while remaining:
                block = pos // BLOCK_SIZE
                within = pos % BLOCK_SIZE
                take = min(BLOCK_SIZE - within, len(remaining))
                nblocks = size // BLOCK_SIZE
                if block < nblocks:
                    block_data = bytearray(l.read(fnum, block))
                else:
                    block_data = bytearray(BLOCK_SIZE)
                block_data[within:within + take] = remaining[:take]
                l.write(fnum, bytes(block_data), block)
                size = max(size, (block + 1) * BLOCK_SIZE)
                pos += take
                remaining = remaining[take:]
            result = "wrote {0} bytes".format(len(buf))
        elif args.inject is not None:
            parts = args.inject
            n = int(parts[0])
            which = parts[1] if len(parts) > 1 else "primary"
            l.inject_failure(n, which)
            result = "injected failure on module {0} ({1})".format(n, which)
        else:
            result = None
    except LFSError as e:
        result = "LFSError: {0}".format(e)

    elapsed = time.perf_counter() - start
    loglen_after = l.loglen
    repairs_done = l.repairs_done
    twin_fallbacks = len(l.f.served_from_twin)
    l = None

    for line in trace_lines:
        print(line)
    if result is not None:
        print("result: " + result)
    _print_stats(image, elapsed, stats, loglen_before, loglen_after,
                 repairs_done, twin_fallbacks)


def main():
    parser = argparse.ArgumentParser(
        description="Step-by-step trace CLI for the module-files LFS backend")
    parser.add_argument("--repair", choices=["none", "eager", "deferred"],
                         default="none")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("-i", dest="init", metavar="IMAGE",
                        help="create a new image and make it current")
    group.add_argument("-d", dest="drop", action="store_true",
                        help="clear the current image")
    group.add_argument("-l", dest="lookup", metavar="PATH")
    group.add_argument("-s", dest="stat", metavar="PATH")
    group.add_argument("-c", dest="creat", metavar="PATH")
    group.add_argument("-k", dest="mkdir", metavar="PATH", help="mkdir")
    group.add_argument("-u", dest="unlink", metavar="PATH")
    group.add_argument("-r", dest="read", nargs=3, metavar=("PATH", "OFF", "LEN"))
    group.add_argument("-w", dest="write", nargs=3, metavar=("PATH", "OFF", "TEXT"))
    group.add_argument("-m", dest="inject", nargs="+", metavar="N [COPY]")

    args = parser.parse_args()
    _run_command(args)


if __name__ == "__main__":
    main()
