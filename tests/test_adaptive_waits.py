import os
import tempfile
import unittest

os.environ.setdefault("ARK_CURSER_TEST_MODE", "1")

from utils.adaptive_waits import WaitOptimizer


class TestWaitOptimizerSave(unittest.TestCase):
    def test_save_waits_accepts_bare_filename(self):
        opt = object.__new__(WaitOptimizer)
        opt.enabled = True
        opt.save_file = "waits.pkl"
        opt.default_waits = {}
        opt.history = {}
        opt.convergence_data = {}
        opt.logger = __import__("logging").getLogger("test-waits")

        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                opt.save_waits()
                self.assertTrue(os.path.exists("waits.pkl"))
            finally:
                os.chdir(cwd)


if __name__ == "__main__":
    unittest.main()
