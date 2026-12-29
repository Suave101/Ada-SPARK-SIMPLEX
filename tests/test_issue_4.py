"""Issue #4: inputs sharing a basename must not overwrite each other."""
from pathlib import Path

import pytest

from src.aadl_agree_wrapper.ProcessEngine import AgreeRunner


def _stub(tmp_path: Path) -> Path:
    """Stub OSATE that records that it ran and reports a passing proof."""
    script = tmp_path / "osate"
    script.write_text(
        f"#!/bin/sh\n: > '{tmp_path / 'ran'}'\necho '[PASS] G1'\n", encoding="utf-8"
    )
    script.chmod(0o755)
    return script


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("second_name", ["m.aadl", "M.aadl"])
def test_colliding_basenames_fail_before_tool_runs(tmp_path: Path, second_name: str):
    first = _write(tmp_path / "a" / "m.aadl", "package A end A;")
    second = _write(tmp_path / "b" / second_name, "package B end B;")

    result = AgreeRunner(_stub(tmp_path)).verify_files([first, second], "T.impl", ["G1"])

    assert result.passed is False
    assert "basename" in result.error_message
    assert str(first) in result.error_message
    assert str(second) in result.error_message
    assert result.expected_clauses == ["G1"]
    assert not (tmp_path / "ran").exists()


def test_distinct_basenames_still_verify(tmp_path: Path):
    first = _write(tmp_path / "a" / "m.aadl", "package A end A;")
    second = _write(tmp_path / "b" / "n.aadl", "package B end B;")

    result = AgreeRunner(_stub(tmp_path)).verify_files([first, second], "T.impl", ["G1"])

    assert result.passed is True
    assert {"aadl:m.aadl", "aadl:n.aadl"} <= set(result.artifact_hashes)
    assert (tmp_path / "ran").exists()
