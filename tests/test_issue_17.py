"""Issue #17: stable hashes, relative executable paths and parser crashes."""
from pathlib import Path

import pytest

from src.aadl_agree_wrapper.ProcessEngine import AgreeRunner


def _stub(path: Path, body: str = "echo '[PASS] G1'") -> Path:
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def _model(tmp_path: Path) -> Path:
    model = tmp_path / "m.aadl"
    model.write_text("package M end M;", encoding="utf-8")
    return model


def test_identical_reruns_have_identical_hashes(tmp_path: Path):
    runner = AgreeRunner(_stub(tmp_path / "osate"))
    model = _model(tmp_path)

    first = runner.verify_files([model], "T.impl", ["G1"])
    second = runner.verify_files([model], "T.impl", ["G1"])

    assert first.passed and second.passed
    assert first.artifact_hashes == second.artifact_hashes
    # The reported command keeps the real temporary paths.
    assert first.command != second.command
    assert any("agree_gate_" in arg for arg in first.command)
    assert not any("<AGREE_ROOT>" in arg for arg in first.command)


def test_temp_root_embedded_in_an_argument_is_replaced(tmp_path: Path):
    stub = _stub(tmp_path / "osate")

    def builder(workspace_dir, aadl_files, target_impl):
        return [str(stub), f"--data={workspace_dir}"]

    runner = AgreeRunner(stub, command_builder=builder)
    model = _model(tmp_path)

    first = runner.verify_files([model], "T.impl", ["G1"])
    second = runner.verify_files([model], "T.impl", ["G1"])

    assert first.artifact_hashes["command"] == second.artifact_hashes["command"]
    assert first.artifact_hashes["manifest"] == second.artifact_hashes["manifest"]


def test_relative_executable_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _stub(tmp_path / "ok")
    model = _model(tmp_path)
    monkeypatch.chdir(tmp_path)

    result = AgreeRunner("./ok").verify_files([model], "T.impl", ["G1"])

    assert result.error_message is None
    assert result.passed is True


def test_relative_symlink_is_not_followed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _stub(tmp_path / "real")
    (tmp_path / "link").symlink_to(tmp_path / "real")
    monkeypatch.chdir(tmp_path)

    assert AgreeRunner("link").osate_executable == Path.cwd() / "link"


def _boom(stdout: str):
    raise ValueError("boom")


def test_parser_exception_becomes_failed_result(tmp_path: Path):
    runner = AgreeRunner(_stub(tmp_path / "osate"), output_parser=_boom)

    result = runner.verify_files([_model(tmp_path)], "T.impl", ["G1"])

    assert result.passed is False
    assert "parser failed" in result.error_message
    assert "boom" in result.error_message
    assert result.raw_output == "[PASS] G1\n"
    assert result.return_code == 0
    assert {"command", "stdout", "stderr", "manifest"} <= set(result.artifact_hashes)


def test_null_clauses_fail_without_raising(tmp_path: Path):
    stub = _stub(tmp_path / "osate", """echo '{"proved_clauses": null}'""")

    result = AgreeRunner(stub).verify_files([_model(tmp_path)], "T.impl", ["G1"])

    assert result.passed is False


def test_earlier_tool_error_stays_reported(tmp_path: Path):
    stub = _stub(tmp_path / "osate", "echo partial\nexit 3")
    runner = AgreeRunner(stub, output_parser=_boom)

    result = runner.verify_files([_model(tmp_path)], "T.impl", ["G1"])

    assert result.passed is False
    assert result.error_message == "OSATE/AGREE exited with non-zero status 3."
    assert result.raw_output == "partial\n"
