"""Harden low-resource guest monitoring and verdict parsing without a board."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import board


class Monitor(unittest.TestCase):
    def test_panic_labels_not_substrings(self):
        self.assertFalse(board.failed_log("DEBUG: loading\n[1.02] DEBUG: ok"))
        for message in ("BUG: kernel", "[  1.2] BUG: example", "Oops:", "Kernel panic",
                        "Out of memory", "DMA timeout"):
            with self.subTest(message=message):
                self.assertTrue(board.failed_log(message))

    def test_memory_refusal(self):
        with patch.object(board, "mem_available", return_value=board.FLOOR_KIB-1):
            with self.assertRaisesRegex(RuntimeError, "before launch"):
                board.launch(["/not-a-real-command"], os.environ)

    def test_crossing_floor_stops_only_own_process(self):
        with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"]) as unrelated:
            try:
                started = time.monotonic()
                with patch.object(board, "mem_available", side_effect=[120000, 85000, board.FLOOR_KIB-1]):
                    with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "memory"):
                        board.launch([sys.executable, "-c", "import time; time.sleep(15)"], os.environ)
                self.assertLess(time.monotonic() - started, 5)
                self.assertIsNone(unrelated.poll())
            finally:
                unrelated.terminate()

    def test_deadline(self):
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(RuntimeError, "deadline"):
            board.launch([sys.executable, "-c", "import time; time.sleep(15)"], os.environ, deadline=0.05)

    def test_clean_exit(self):
        with contextlib.redirect_stdout(io.StringIO()):
            text = board.launch([sys.executable, "-c", "print('DEBUG: clean')"], os.environ)
        self.assertEqual(text, "DEBUG: clean\n")


if __name__ == "__main__":
    unittest.main()
