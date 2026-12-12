#!/usr/bin/env python3
# Measures read() latency under each repair mode, with and without a primary
# module failure, to show the cost of self-repair. Run from the repo root
# with the build's lfs.py on the path, e.g.:
#   PYTHONPATH=build/src .venv/bin/python scripts/repair_timing.py

import os
import random
import shutil
import statistics
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "build", "src"))
from lfs import LFS_Log, LFS_REGULAR_FILE

PRIMARY = "repair_timing.log"
FOLDER = PRIMARY + ".modules"
NFILES = 20
REPS = 1000
SEED = 12345

MODES = ["none", "eager", "deferred"]
FAILURES = ["none", "primary_deleted"]


def _cleanup():
    try:
        os.remove(PRIMARY)
    except FileNotFoundError:
        pass
    shutil.rmtree(FOLDER, ignore_errors=True)


def _build_image():
    _cleanup()
    l = LFS_Log(PRIMARY, module_files=True, repair="none")
    fnums = []
    for i in range(NFILES):
        name = "f{0}.bin".format(i)
        l.creat(0, LFS_REGULAR_FILE, name)
        fnum = l.lookup(0, name)
        l.write(fnum, bytes([i & 0xff]) * 4096, 0)
        fnums.append(fnum)
    inode = l._resolve_inode(fnums[0])
    victim_module = inode.blockaddr[0] // 4096
    l = None
    return fnums, victim_module


def _inject(failure, victim_module):
    if failure == "none":
        return
    primary = os.path.join(FOLDER, "{0}.log".format(victim_module))
    os.remove(primary)


def run_trial(mode, failure, fnums, victim_module):
    _inject(failure, victim_module)
    l = LFS_Log(PRIMARY, module_files=True, repair=mode)

    start = time.perf_counter()
    l.read(fnums[0], 0)
    read_elapsed = time.perf_counter() - start

    total_elapsed = read_elapsed
    if mode == "deferred":
        start = time.perf_counter()
        l.f.run_pending_repairs()
        total_elapsed += time.perf_counter() - start

    l = None
    return read_elapsed, total_elapsed


def main():
    random.seed(SEED)
    results = []

    for mode in MODES:
        for failure in FAILURES:
            read_times = []
            total_times = []
            for rep in range(REPS):
                fnums, victim_module = _build_image()
                read_elapsed, total_elapsed = run_trial(
                    mode, failure, fnums, victim_module)
                read_times.append(read_elapsed)
                total_times.append(total_elapsed)

            read_median = statistics.median(read_times)
            total_median = statistics.median(total_times)
            print("mode={0:9s} failure={1:16s} "
                  "read_median={2:.6f}s total_median={3:.6f}s".format(
                      mode, failure, read_median, total_median))
            results.append((mode, failure, read_median, total_median))

    _cleanup()

    os.makedirs("results", exist_ok=True)
    with open(os.path.join("results", "repair_timing.csv"), "w") as f:
        f.write("mode,failure,read_median_s,total_median_s\n")
        for mode, failure, read_median, total_median in results:
            f.write("{0},{1},{2:.6f},{3:.6f}\n".format(
                mode, failure, read_median, total_median))


if __name__ == "__main__":
    main()
