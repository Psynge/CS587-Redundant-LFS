#!/usr/bin/env python3
"""Mixed workload on a module-files image after k modules lose a copy.
Usage: failure_workload.py LFSDIR OUTCSV TRIALS"""
import sys, os, time, random, shutil, csv
sys.path.insert(0, sys.argv[1])
from lfs import *
OUT, TRIALS = sys.argv[2], int(sys.argv[3])
IMG = "fw.log"

def clean():
    try: os.remove(IMG)
    except FileNotFoundError: pass
    shutil.rmtree(IMG + ".modules", ignore_errors=True)

def build():
    clean()
    l = LFS_Log(IMG, module_files=True, repair="none")
    f = []
    for i in range(100):
        l.creat(0, LFS_REGULAR_FILE, "f%d" % i)
        n = l.lookup(0, "f%d" % i)
        for b in range(3):
            l.write(n, bytes([(i + b) & 0xff]) * 4096, b)
        f.append(n)
    p = 0
    for i in range(20):
        l.creat(p, LFS_DIRECTORY, "d%d" % i)
        p = l.lookup(p, "d%d" % i)
    l = None
    return f

def modules():
    nums = set()
    for e in os.listdir(IMG + ".modules"):
        a, d, r = e.partition(".")
        if a.isdigit(): nums.add(int(a))
    return sorted(n for n in nums if n != 0)

def damaged(mods):
    d = IMG + ".modules"
    bad = 0
    for n in mods:
        for p in ("%d.log" % n, "%d.twin.log" % n):
            q = os.path.join(d, p)
            if not os.path.isfile(q) or os.path.getsize(q) != 4096:
                bad += 1
    return bad

rows = []
rng = random.Random(587)
for mode in ("none", "eager", "deferred"):
    for kind in ("primary", "twin", "both"):
        for k in (0, 1, 4, 16, 64):
            if kind == "both" and k > 4: continue
            for t in range(TRIALS):
                fn = build()
                mods = modules()
                victims = rng.sample(mods, k)
                d = IMG + ".modules"
                for v in victims:
                    for p in ({"primary": ["%d.log"], "twin": ["%d.twin.log"],
                               "both": ["%d.log", "%d.twin.log"]}[kind]):
                        os.remove(os.path.join(d, p % v))
                outcome = "correct"
                t0 = time.perf_counter()
                l = None
                try:
                    l = LFS_Log(IMG, module_files=True, repair=mode)
                    for i, n in enumerate(fn):
                        for b in range(3):
                            if l.read(n, b) != bytes([(i + b) & 0xff]) * 4096:
                                outcome = "wrong_data"
                    for i in range(0, 100, 2):
                        l.unlink(0, "f%d" % i)
                    for i in range(1, 100, 2):
                        l.write(fn[i], bytes([0xee]) * 4096, 3)
                    reps = l.repairs_done
                    l = None
                except LFSError as e:
                    outcome = "error"
                    reps = l.repairs_done if l is not None else 0
                    l = None
                dt = time.perf_counter() - t0
                rows.append(dict(mode=mode, kind=kind, k=k, trial=t,
                                 total_modules=len(mods), time_s=dt,
                                 outcome=outcome, repairs=reps,
                                 copies_still_missing=damaged(mods)))
            print(mode, kind, k, flush=True)
clean()
with open(OUT, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0]))
    w.writeheader(); w.writerows(rows)
