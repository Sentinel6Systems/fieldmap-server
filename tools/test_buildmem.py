"""Tests for tools/buildmem.py: the memory plan of the build tools' worker processes, and the
pool that survives a killed process. Run: python3 -m unittest tools/test_buildmem.py"""
import contextlib
import io
import os
import signal
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import buildmem  # noqa: E402

MARK = os.path.join(tempfile.gettempdir(), f"buildmem-test-{os.getpid()}")


def double(n):
    return n * 2


def pid_of(_job):
    return os.getpid()


def dies_once(n):
    """Job 3 kills its process the first time it runs (as the kernel does when memory is short)."""
    if n == 3 and not os.path.exists(MARK):
        open(MARK, "w").close()
        os.kill(os.getpid(), signal.SIGKILL)
    return n * 2


def dies_always(n):
    os.kill(os.getpid(), signal.SIGKILL)


def fails(n):
    raise ValueError("bad job %d" % n)


def cache_set(mb):
    os.environ["TEST_CACHE"] = str(mb)


def cache_seen(_job):
    return os.environ.get("TEST_CACHE")


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ)
        self.env.start()
        for name in ("BUILD_MEMORY", "BUILD_CEILING", "GDAL_CACHEMAX"):
            os.environ.pop(name, None)

    def tearDown(self):
        self.env.stop()

    def test_sizes(self):
        self.assertEqual((3072, 3072, 24055, None, None, None),
                         tuple(buildmem.size_mb(t) for t in ("3g", "3072m", " 24055M ", "", None, "lots")))

    def test_what_is_free_is_read_from_the_machine(self):
        with tempfile.NamedTemporaryFile("w", suffix=".meminfo") as f:
            f.write("MemTotal:       29675520 kB\nMemFree:          776192 kB\nMemAvailable:   21340160 kB\n")
            f.flush()
            self.assertEqual(20840, buildmem.available_mb(f.name))
        self.assertIsNone(buildmem.available_mb("/no/such/file"))

    def test_the_budget_is_three_quarters_of_the_smaller_of_free_and_cap(self):
        self.assertEqual(15000, buildmem.budget(available=20000, cap=24000))
        self.assertEqual(2304, buildmem.budget(available=20000, cap=3072))
        os.environ["BUILD_CEILING"] = "24000m"
        self.assertEqual(18000, buildmem.budget(available=30000))
        os.environ["BUILD_MEMORY"] = "3072m"
        self.assertEqual(2304, buildmem.budget(available=30000), "BUILD_MEMORY comes first")
        self.assertEqual(256, buildmem.budget(available=100, cap=100), "never nothing")

    def test_a_large_machine_keeps_its_processes_with_a_small_cache_each(self):
        # 28 GB, 16 CPUs, 20 GB free: the build that ran out of memory with 5 % of the RAM as cache in each process.
        jobs, cache = buildmem.plan(15, 400, budget_mb=15000)
        self.assertEqual((15, 512), (jobs, cache))
        self.assertLessEqual(jobs * (400 + cache), 15000)

    def test_little_free_memory_means_fewer_processes(self):
        self.assertEqual((6, 100), buildmem.plan(15, 400, budget_mb=3000))
        self.assertEqual((1, 64), buildmem.plan(15, 400, budget_mb=256), "one at least")
        self.assertIn("6 processes (not 15", buildmem.said(15, 6, 100))
        self.assertEqual("15 processes, 512 MB read cache each", buildmem.said(15, 15, 512))

    def test_pi_mode_is_as_before(self):
        # BUILD_MEMORY=3072m, 3 of 4 CPUs, GDAL_CACHEMAX=256 from lib.sh.
        os.environ.update(BUILD_MEMORY="3072m", GDAL_CACHEMAX="256")
        self.assertEqual((3, 256), buildmem.plan(3, 400, budget_mb=buildmem.budget(available=3500)))
        os.environ["GDAL_CACHEMAX"] = "5%"
        self.assertEqual(buildmem.MAX_CACHE, buildmem.cache_limit(), "only a plain number of MB is taken")


class RunTest(unittest.TestCase):
    def tearDown(self):
        with contextlib.suppress(OSError):
            os.remove(MARK)

    def test_every_job_once_in_no_order(self):
        self.assertEqual([n * 2 for n in range(50)], sorted(buildmem.run(double, range(50), 4)))
        self.assertEqual([], list(buildmem.run(double, [], 4)))

    def test_processes_are_replaced_after_a_few_jobs(self):
        pids = set(buildmem.run(pid_of, range(40), 2, recycle=5))
        self.assertGreaterEqual(len(pids), 5, "40 jobs, 10 at a time in 2 processes: 4 rounds of new processes")

    def test_the_init_runs_in_every_process(self):
        self.assertEqual({"384"}, set(buildmem.run(cache_seen, range(8), 2, init=cache_set, initargs=(384,))))

    def test_a_killed_process_does_not_stop_the_build_or_hang_it(self):
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            got = sorted(buildmem.run(dies_once, range(20), 4))
        self.assertEqual([n * 2 for n in range(20)], got, "every job done once, the lost one again")
        self.assertIn("carrying on with 2 processes", said.getvalue())

    def test_killed_when_alone_is_an_error_in_plain_words(self):
        said = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(said), self.assertRaises(SystemExit) as stop:
            list(buildmem.run(dies_always, range(4), 2))
        self.assertEqual(137, stop.exception.code, "what lib.sh's memory_hint looks for")
        self.assertIn("ran out of memory", said.getvalue())

    def test_an_error_in_a_job_is_that_error(self):
        with self.assertRaises(ValueError):
            list(buildmem.run(fails, range(4), 2))


if __name__ == "__main__":
    unittest.main()
