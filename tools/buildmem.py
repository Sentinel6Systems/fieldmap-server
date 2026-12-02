"""Memory for the worker processes of the build tools (tilewriter.py, hillshade-raster.py,
contour-cells.py, detail-area.py).

Each tool works in parallel, one process per CPU. Left alone, every process also keeps GDAL's
read cache, 5 % of the machine's RAM each: on 16 CPUs that is most of the RAM before any work
is done, and the machine starts to swap and then kills processes. So:

  budget()   the memory a step may plan with: three quarters of what is free now, and of the
             build's cap (BUILD_MEMORY in Pi mode or .env, else BUILD_CEILING: scripts/lib.sh);
  plan()     how many processes fit in it, and the read cache each one gets;
  run()      runs the jobs. The processes are replaced after a few jobs each, so that what one
             has gathered goes back to the machine. When one is killed all the same (the
             machine was short of memory), the jobs it and the others had not finished are
             run again with half as many processes; a plain pool would wait for ever.

Python's standard library only: no GDAL here (a tool passes its own `init`, which sets the cache).
"""
import multiprocessing as mp
import os
import re
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool

SHARE = 0.75        # of the free memory: the rest is for the page cache and whatever else runs
MIN_CACHE = 64      # MB of GDAL read cache a process gets at least
MAX_CACHE = 512     # ...and at most: more than this did not make a build faster
RECYCLE = 8         # jobs per process before all processes are replaced
KILLED = 137        # the exit code of a killed process, as Docker gives it (lib.sh memory_hint)


def size_mb(text):
    """A size such as 3g or 3072m in MB; None for anything else."""
    m = re.fullmatch(r"\s*(\d+)\s*([gGmM])\s*", text or "")
    return None if not m else int(m.group(1)) * (1024 if m.group(2) in "gG" else 1)


def cap_mb():
    """The build's memory cap in MB, or None: BUILD_MEMORY, else BUILD_CEILING."""
    return size_mb(os.environ.get("BUILD_MEMORY")) or size_mb(os.environ.get("BUILD_CEILING"))


def available_mb(path="/proc/meminfo"):
    """What the machine can give out now without swapping (free and reclaimable), in MB; None
    when it cannot be read. In a container this is the machine's own figure."""
    try:
        with open(path) as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def budget(available=None, cap=None):
    """The MB a step may plan with."""
    available = available_mb() if available is None else available
    cap = cap_mb() if cap is None else cap
    known = [v for v in (available, cap) if v]
    return max(256, int((min(known) if known else 2048) * SHARE))


def cache_limit():
    """GDAL_CACHEMAX from the environment in MB, when it is a plain number of MB (lib.sh sets
    256 under BUILD_MEMORY); else MAX_CACHE."""
    text = os.environ.get("GDAL_CACHEMAX", "")
    return min(MAX_CACHE, int(text)) if text.isdigit() and 0 < int(text) < 100000 else MAX_CACHE


def plan(wanted, need_mb, budget_mb=None):
    """(processes, MB of read cache for each): as many of the `wanted` processes as fit in the
    budget when each needs `need_mb` for its work besides the cache; one at least."""
    budget_mb = budget() if budget_mb is None else budget_mb
    jobs = max(1, min(wanted, budget_mb // (need_mb + MIN_CACHE)))
    cache = int(min(cache_limit(), max(MIN_CACHE, budget_mb / jobs - need_mb)))
    return jobs, cache


def said(wanted, jobs, cache):
    """What plan() chose, for the build log."""
    fewer = f" (not {wanted}: the free memory is for {jobs})" if jobs < wanted else ""
    return f"{jobs} processes{fewer}, {cache} MB read cache each"


def run(fn, jobs, workers, init=None, initargs=(), recycle=RECYCLE):
    """Runs fn(job) for every job in `workers` processes and gives the results as they come,
    in no order (as multiprocessing's imap_unordered). An error in fn stops the run with that
    error. A process that is killed does not: see the top of this file."""
    todo = list(enumerate(jobs))
    fork = mp.get_context("fork")           # the tools' workers use what the parent has set up
    while todo:
        batch, done = todo[:max(1, workers) * recycle], set()
        try:
            with ProcessPoolExecutor(workers, mp_context=fork, initializer=init, initargs=initargs) as pool:
                futures = {pool.submit(fn, job): i for i, job in batch}
                for future in as_completed(futures):
                    result = future.result()
                    done.add(futures[future])
                    yield result
        except BrokenProcessPool:
            if workers <= 1:
                print("Error: a worker process was killed while it worked alone: most likely the machine "
                      "ran out of memory. Close other programs, or build a smaller area.", file=sys.stderr, flush=True)
                sys.exit(KILLED)
            workers = max(1, workers // 2)
            print(f"  a worker process was killed (most likely the machine ran out of memory): "
                  f"carrying on with {workers} processes", flush=True)
        todo = [(i, job) for i, job in todo if i not in done]
