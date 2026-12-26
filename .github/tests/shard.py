"""Optional sharding for the fixture test files (TASK-308): STEM_TEST_SHARD=i/n runs every n-th test (0-based i), so
stem-check.py can run shards of one file in parallel. STEM_TEST_CLASSES=A,B keeps only those test classes (TASK-643).
Without the variables all tests run as with unittest.main()."""
import os, sys, time, unittest

# TASK-430: every test file imports this module, so a local test run and its subprocesses never fire usage probes (docs/agent/PROBES.md)
os.environ["STEM_TEST"] = "1"


def main(verbosity=1):
    spec = os.environ.get("STEM_TEST_SHARD")
    classes = os.environ.pop("STEM_TEST_CLASSES", "")  # popped: tests that start test files must not inherit it
    if not spec:
        unittest.main(module="__main__", verbosity=verbosity)  # as before: honors test names given on the command line
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules["__main__"])
    if spec:
        i, n = (int(x) for x in spec.split("/"))
        tests = []
        def flat(s):
            for t in s:
                flat(t) if isinstance(t, unittest.TestSuite) else tests.append(t)
        flat(suite)
        if classes:
            keep = set(classes.split(","))
            tests = [t for t in tests if type(t).__name__ in keep]
        suite = unittest.TestSuite(t for k, t in enumerate(tests) if k % n == i)
    started = time.monotonic_ns()
    res = unittest.TextTestRunner(verbosity=verbosity).run(suite)
    print(f"STEM_TEST_SHARD_RESULT {res.testsRun} {started} {time.monotonic_ns()}")
    sys.exit(0 if res.wasSuccessful() else 1)
