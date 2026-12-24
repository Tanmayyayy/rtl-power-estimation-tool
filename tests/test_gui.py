"""Runs the window's own tests. They need a display and Tk."""
import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


@unittest.skipUnless(os.environ.get("DISPLAY") and shutil.which("wish") and shutil.which("yosys"),
                     "needs a display, wish and yosys")
class Window(unittest.TestCase):
    def test_window(self):
        r = subprocess.run(["wish", os.path.join(HERE, "gui_test.tcl")], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
