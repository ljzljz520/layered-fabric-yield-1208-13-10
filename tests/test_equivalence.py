import unittest

from fabric_nesting.native import ensure_native_lib, native_version
from fabric_nesting.verify import run_verification


class TestNativeEngineBuilds(unittest.TestCase):
    def test_library_loads(self):
        path = ensure_native_lib()
        self.assertTrue(path.exists())
        self.assertIn("nls", native_version())


class TestFullEquivalencePipeline(unittest.TestCase):
    def test_sample_permutations_and_fuzz(self):
        report = run_verification(verbose=False)
        if not report.passed:
            self.maxDiff = None
            self.fail(
                "verification failed\n"
                f"canonical problems: {report.canonical.get('problems')}\n"
                f"perm failures: {report.permutation_failures[:2]}\n"
                f"fuzz failures: {report.fuzz_failures[:2]}"
            )
        self.assertEqual(report.permutations_checked, 720)
        self.assertEqual(report.sample_pieces, 31)
        self.assertEqual(report.sample_layers, 6)
        self.assertGreater(report.fuzz_pairs, 1000)


if __name__ == "__main__":
    unittest.main()
