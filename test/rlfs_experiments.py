#!/usr/bin/env python3
"""Experiment harness for the Redundant LFS final report.

Each configuration runs in its own subprocess so that environment variables
(LFS_MODULE_SIZE, LFS_MODULE_FILES, LFS_REPAIR) and the imported lfs module
(baseline Project 2 LFS or Redundant LFS on main) are isolated.

Usage:
  python3 rlfs_experiments.py --baseline DIR --rlfs DIR --out results_dir
where DIR is a directory containing lfs.py (baseline: lfs-py.py from commit
b5e3457; rlfs: lfs-py.py from main).
"""
import argparse
import csv
import json
import os
import statistics
import subprocess
import sys
import tempfile

CONFIGS = [
    # name, which lfs, env
    ("baseline_lfs", "baseline", {}),
    ("mirror_packed", "rlfs", {}),
    ("mirror_4k", "rlfs", {"LFS_MODULE_SIZE": "4096"}),
    ("modfiles_none", "rlfs", {"LFS_MODULE_FILES": "1", "LFS_REPAIR": "none"}),
    ("modfiles_eager", "rlfs", {"LFS_MODULE_FILES": "1", "LFS_REPAIR": "eager"}),
    ("modfiles_deferred", "rlfs", {"LFS_MODULE_FILES": "1", "LFS_REPAIR": "deferred"}),
]

# ---------------------------------------------------------------- child code
CHILD = r'''
import os, sys, time, json, shutil, tracemalloc
from lfs import *

def disk_bytes(primary):
    total = 0
    for p in (primary, primary + ".mirror"):
        if os.path.isfile(p):
            total += os.path.getsize(p)
    folder = primary + ".modules"
    if os.path.isdir(folder):
        for e in os.listdir(folder):
            total += os.path.getsize(os.path.join(folder, e))
    return total

def clean(primary):
    for p in (primary, primary + ".mirror"):
        try: os.remove(p)
        except FileNotFoundError: pass
    shutil.rmtree(primary + ".modules", ignore_errors=True)

def workload(l):
    # Mixed metadata + data workload: 100 files x 3 blocks, a 20-deep
    # directory chain, reads of every block, then unlink half the files.
    fnums = []
    for i in range(100):
        name = "f%d" % i
        l.creat(0, LFS_REGULAR_FILE, name)
        f = l.lookup(0, name)
        for b in range(3):
            l.write(f, bytes([(i + b) & 0xff]) * 4096, b)
        fnums.append(f)
    p = 0
    for i in range(20):
        l.creat(p, LFS_DIRECTORY, "d%d" % i)
        p = l.lookup(p, "d%d" % i)
    for i, f in enumerate(fnums):
        for b in range(3):
            assert l.read(f, b) == bytes([(i + b) & 0xff]) * 4096
    for i in range(0, 100, 2):
        l.unlink(0, "f%d" % i)

mode = sys.argv[1]
primary = "exp.log"
if mode == "workload":
    clean(primary)
    tracemalloc.start()
    t0 = time.perf_counter()
    l = LFS_Log(primary)
    workload(l)
    l = None
    t1 = time.perf_counter()
    peak = tracemalloc.get_traced_memory()[1]
    print(json.dumps({"time_s": t1 - t0, "disk_bytes": disk_bytes(primary),
                      "peak_heap_bytes": peak}))
    clean(primary)
'''

FAIL_CHILD = r'''
import os, sys, time, json, shutil, random
from lfs import *
NFILES = 20
primary = "fail.log"
def clean():
    for p in (primary, primary + ".mirror"):
        try: os.remove(p)
        except FileNotFoundError: pass
    shutil.rmtree(primary + ".modules", ignore_errors=True)

def build(kw):
    clean()
    l = LFS_Log(primary, **kw)
    fnums = []
    for i in range(NFILES):
        l.creat(0, LFS_REGULAR_FILE, "f%d" % i)
        f = l.lookup(0, "f%d" % i)
        l.write(f, bytes([i + 1]) * 4096, 0)
        fnums.append(f)
    addrs = [l._resolve_inode(f).blockaddr[0] for f in fnums]
    l = None
    return fnums, addrs

which = sys.argv[1]          # "baseline" or a repair mode
k = int(sys.argv[2])         # number of data modules to fail
reps = int(sys.argv[3])
random.seed(12345)
samples = []
outcome = {"correct": 0, "wrong_data": 0, "error": 0}
for rep in range(reps):
    if which == "baseline":
        fnums, addrs = build({})
        victims = random.sample(range(NFILES), k)
        if k:
            # Plain LFS has one copy: losing the 4 KB holding a block is
            # modelled by zeroing those bytes in the single log file.
            with open(primary, "r+b") as f:
                for v in victims:
                    f.seek(addrs[v])
                    f.write(bytes(4096))
        l = LFS_Log(primary)
    else:
        fnums, addrs = build({"module_files": True, "repair": "none"})
        victims = random.sample(range(NFILES), k)
        for v in victims:
            os.remove(os.path.join(primary + ".modules",
                                   "%d.log" % (addrs[v] // 4096)))
        l = LFS_Log(primary, module_files=True, repair=which)
    t0 = time.perf_counter()
    ok = True
    try:
        for i, f in enumerate(fnums):
            if l.read(f, 0) != bytes([i + 1]) * 4096:
                ok = False
        if which == "deferred":
            l.f.run_pending_repairs()
        outcome["correct" if ok else "wrong_data"] += 1
    except LFSError:
        outcome["error"] += 1
    samples.append(time.perf_counter() - t0)
    l = None
clean()
print(json.dumps({"samples": samples, "outcome": outcome}))
'''


def run_child(code, lfsdir, env_extra, args, cwd):
    env = dict(os.environ)
    for key in ("LFS_MODULE_SIZE", "LFS_MODULE_FILES", "LFS_REPAIR"):
        env.pop(key, None)
    env.update(env_extra)
    env["PYTHONPATH"] = lfsdir
    out = subprocess.run([sys.executable, "-c", code] + args, env=env,
                         cwd=cwd, capture_output=True, text=True, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


def pct(xs, p):
    xs = sorted(xs)
    i = (len(xs) - 1) * p / 100.0
    lo, hi = int(i), min(int(i) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--rlfs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--trials", type=int, default=20)
    ap.add_argument("--fail-reps", type=int, default=200)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    dirs = {"baseline": os.path.abspath(a.baseline),
            "rlfs": os.path.abspath(a.rlfs)}
    work = tempfile.mkdtemp(prefix="rlfs_exp_")

    # E2 + E3: footprint and healthy-workload runtime
    raw = []
    for name, which, env in CONFIGS:
        for t in range(a.trials):
            r = run_child(CHILD, dirs[which], env, ["workload"], work)
            r.update(config=name, trial=t)
            raw.append(r)
            print(name, t, r, flush=True)
    with open(os.path.join(a.out, "workload_raw.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["config", "trial", "time_s",
                                          "disk_bytes", "peak_heap_bytes"])
        w.writeheader()
        for r in raw:
            w.writerow({k: r[k] for k in w.fieldnames})

    # E4/E5: reads with k failed data modules
    rows = []
    for mode in ["baseline", "none", "eager", "deferred"]:
        for k in [0, 1, 2, 4, 8]:
            lfsdir = dirs["baseline"] if mode == "baseline" else dirs["rlfs"]
            r = run_child(FAIL_CHILD, lfsdir, {},
                          [mode, str(k), str(a.fail_reps)], work)
            for s in r["samples"]:
                rows.append({"mode": mode, "failed_modules": k, "read20_s": s})
            print(mode, k, r["outcome"], statistics.median(r["samples"]),
                  flush=True)
            with open(os.path.join(a.out, "failure_outcomes.jsonl"), "a") as f:
                f.write(json.dumps({"mode": mode, "k": k,
                                    "outcome": r["outcome"]}) + "\n")
    with open(os.path.join(a.out, "failure_raw.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["mode", "failed_modules", "read20_s"])
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main()
