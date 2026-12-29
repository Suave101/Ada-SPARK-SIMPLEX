from pathlib import Path
import os
import subprocess
import unittest

SAFE_MIN = -100
SAFE_MAX = 100
CMD_MIN = -50
CMD_MAX = 50

BINARY = Path(__file__).resolve().parent.parent / "sample" / "bin" / "simplex"


class TestSimplexController(unittest.TestCase):
    def setUp(self):
        if not BINARY.exists():
            reason = f"Binary not found at {BINARY}. Run 'alr build' first."
            if os.environ.get("REQUIRE_ADA_BINARY") == "1":
                self.fail(reason)
            self.skipTest(reason)

    def run_step(self, current: int, complex_cmd: int) -> tuple[int, str]:
        result = subprocess.run(
            [str(BINARY), str(current), str(complex_cmd)],
            capture_output=True,
            text=True,
            check=True,
        )
        cmd_str, mode = result.stdout.strip().split()
        return int(cmd_str), mode

    def test_accepts_safe_complex_command(self):
        output_cmd, mode = self.run_step(0, 25)
        self.assertEqual((output_cmd, mode), (25, "COMPLEX"))

    def test_allows_exact_safe_boundaries(self):
        self.assertEqual(self.run_step(60, 40), (40, "COMPLEX"))
        self.assertEqual(self.run_step(-60, -40), (-40, "COMPLEX"))

    def test_overrides_upper_bound_violation(self):
        output_cmd, mode = self.run_step(80, 30)
        self.assertEqual((output_cmd, mode), (-10, "BASELINE"))
        self.assertTrue(SAFE_MIN <= 80 + output_cmd <= SAFE_MAX)

    def test_overrides_lower_bound_violation(self):
        output_cmd, mode = self.run_step(-90, -20)
        self.assertEqual((output_cmd, mode), (10, "BASELINE"))
        self.assertTrue(SAFE_MIN <= -90 + output_cmd <= SAFE_MAX)

    def test_safety_invariant_edge_cases(self):
        cases = [
            (-100, -50),
            (-100, 50),
            (100, 50),
            (100, -50),
            (51, 50),
            (-51, -50),
            (10, 0),
        ]
        for current, complex_cmd in cases:
            with self.subTest(current=current, complex_cmd=complex_cmd):
                output_cmd, mode = self.run_step(current, complex_cmd)
                self.assertTrue(CMD_MIN <= output_cmd <= CMD_MAX)
                self.assertTrue(SAFE_MIN <= current + output_cmd <= SAFE_MAX)
                expected_mode = (
                    "COMPLEX"
                    if SAFE_MIN <= current + complex_cmd <= SAFE_MAX
                    else "BASELINE"
                )
                self.assertEqual(mode, expected_mode)

    def test_rejects_out_of_range_state(self):
        result = subprocess.run(
            [str(BINARY), "150", "0"],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
