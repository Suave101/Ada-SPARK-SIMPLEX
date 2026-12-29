import pytest

from src.aadl_agree_wrapper.ProcessEngine import AgreeRunner, default_agree_output_parser


@pytest.mark.parametrize(
    "line",
    [
        "G-2: Invalid",
        "G-2: FAIL (cex found)",
        "G-2: INVALID (0.3s)",
        "G-2: ERROR",
        "G-2: VIOLATED",
        "G-2: something new",
        "G-2: FAIL - previously: VALID",
        "G-2 ... Unknown",
        "[Failed] G-2",
        "[INCONSISTENT] G-2",
        'guarantee "G-2: output is bounded" : Invalid',
    ],
)
def test_unrecognised_or_failed_status_is_a_failure(line):
    proved, failed, _ = default_agree_output_parser(f"G-1: PASS\n{line}\n")
    assert proved == ["G-1"]
    assert failed == ["G-2"]


@pytest.mark.parametrize(
    "line",
    [
        "G-2: PASS",
        "G-2: Valid",
        "G-2: VALID (0.3s)",
        "G-2 ... Valid",
        "[Proved] G-2",
        "[PASS] guarantee G-2",
        'guarantee "G-2: output is bounded" : Valid',
        "G-2: output is bounded : PROVED",
    ],
)
def test_recognised_passes(line):
    assert default_agree_output_parser(line) == (["G-2"], [], [])


def test_log_noise_is_not_a_result():
    noise = "[INFO] Starting AGREE\nLoading: sys.aadl\nErrors: 0\nError: 0\nResult: PASS\n"
    assert default_agree_output_parser(noise) == ([], [], [])


@pytest.mark.parametrize("line", ["Verification: FAILED", "ERROR: could not load model"])
def test_overall_failure_is_reported(line):
    assert default_agree_output_parser(f"G-1: PASS\n{line}")[1]


@pytest.mark.parametrize(
    "text",
    [
        '{"passed": false, "proved_clauses": ["X"]}',
        '{"status": "error", "proved_clauses": ["X"]}',
        '{"error": "no solver", "proved_clauses": ["X"]}',
        '{"proved_clauses": null}',
        '{"proved_clauses": ["X"]',
    ],
)
def test_negative_or_malformed_json_is_a_failure(text):
    assert default_agree_output_parser(text)[1]


def test_positive_json():
    text = '{"passed": true, "status": "ok", "proved_clauses": ["X"]}'
    assert default_agree_output_parser(text) == (["X"], [], [])


def test_counterexample_trace_still_parsed():
    text = "G-1: INVALID\nCounterexample for G-1:\nStep 0: x = 1, y = 2\nz = 3\n\nG-2: PASS\n"
    proved, failed, cex = default_agree_output_parser(text)
    assert (proved, failed) == (["G-2"], ["G-1"])
    assert cex == [
        {"clause_id": "G-1", "steps": [{"step": 0, "assignments": {"x": "1", "y": "2", "z": "3"}}]}
    ]


def test_failed_assumption_blocks_the_runner(tmp_path):
    model = tmp_path / "m.aadl"
    model.write_text("package m\n")
    tool = tmp_path / "tool"
    tool.write_text("#!/bin/sh\necho 'G-1: PASS'\necho 'A-1: Invalid'\n")
    tool.chmod(0o755)
    result = AgreeRunner(tool).verify_files([model], "m.impl", expected_clauses=["G-1"])
    assert result.passed is False
    assert result.failed_clauses == ["A-1"]
