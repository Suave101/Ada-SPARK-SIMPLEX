from pathlib import Path
import subprocess
import unittest

BINARY = Path(__file__).resolve().parent.parent / "sample" / "bin" / "simplex"

HUGE = "99999999999999999999999999999999999999"
MALFORMED = ["", " ", "abc", "1.5", "12abc", "--1", "1E-1", "16#G#"]


@unittest.skipUnless(BINARY.exists(), f"Binary not found at {BINARY}")
class TestInvalidInput(unittest.TestCase):
    def run_simplex(self, current: str, complex_cmd: str):
        return subprocess.run(
            [str(BINARY), current, complex_cmd],
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_invalid_complex_command_uses_baseline(self):
        baseline = {"-100": 10, "-5": 5, "0": 0, "7": -7, "100": -10}
        out_of_range = ["51", "-51", "99", "2147483648", "-2147483649",
                        HUGE, "-" + HUGE, "1E100"]
        for current, expected in baseline.items():
            for complex_cmd in out_of_range + MALFORMED:
                with self.subTest(current=current, complex_cmd=complex_cmd):
                    result = self.run_simplex(current, complex_cmd)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        result.stdout.split(), [str(expected), "BASELINE"]
                    )
                    self.assertEqual(result.stderr, "")

    def test_invalid_current_state_fails_cleanly(self):
        for current in ["101", "-101", "150", HUGE, "-" + HUGE] + MALFORMED:
            for complex_cmd in ["0", "99", "abc"]:
                with self.subTest(current=current, complex_cmd=complex_cmd):
                    result = self.run_simplex(current, complex_cmd)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stdout, "")
                    self.assertIn("current state", result.stderr)
                    self.assertNotIn("CONSTRAINT_ERROR", result.stderr)

    def test_valid_output_format_is_unchanged(self):
        cases = [
            ("0", "25", " 25 COMPLEX\n"),
            ("0", "0", " 0 COMPLEX\n"),
            ("-60", "-40", "-40 COMPLEX\n"),
            ("80", "30", "-10 BASELINE\n"),
        ]
        for current, complex_cmd, expected in cases:
            with self.subTest(current=current, complex_cmd=complex_cmd):
                result = self.run_simplex(current, complex_cmd)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)


if __name__ == "__main__":
    unittest.main()
