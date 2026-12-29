import pytest

from src.aadl_agree_wrapper.AADL_Objects import DAL, Process, System
from src.aadl_agree_wrapper.AGREE_Annex import AgreeContract, ClauseKind, ContractClause
from src.aadl_agree_wrapper.ProcessEngine import (
    AgreeRunner,
    CompositionalProofResult,
    VerificationGateError,
)


def make_tool(tmp_path, output):
    tool = tmp_path / "tool"
    tool.write_text(f"#!/bin/sh\ncat <<'EOF'\n{output}\nEOF\n")
    tool.chmod(0o755)
    return tool


def make_process(name, verified):
    clause = ContractClause(f"G-{name}", ClauseKind.GUARANTEE, "bounded", "x > 0")
    return Process(
        name, DAL.A, verified, 5.0, 5.0, 1.0,
        contracts=[AgreeContract(name, guarantees=[clause])],
    )


def test_unverified_guarantee_does_not_leave_an_empty_check(tmp_path):
    system = System("S", DAL.A, False, subcomponents=[make_process("LEAF", False)])
    result = AgreeRunner(make_tool(tmp_path, "[PROVED] X")).verify_system(system)
    assert result.passed is False
    assert "No expected clauses" in result.error_message
    assert result.open_assumptions == ["G-LEAF"]


def test_open_assumptions_are_reported_on_a_pass(tmp_path):
    system = System(
        "S", DAL.A, False,
        subcomponents=[make_process("OK", True), make_process("LEAF", False)],
    )
    result = AgreeRunner(make_tool(tmp_path, "[PROVED] G-OK")).verify_system(system)
    assert result.passed is True
    result.assert_passed()
    assert result.expected_clauses == ["G-OK"]
    assert result.to_dict()["open_assumptions"] == ["G-LEAF"]


def test_gate_rechecks_coverage():
    result = CompositionalProofResult(passed=True, return_code=0, expected_clauses=["G-9"])
    with pytest.raises(VerificationGateError, match="G-9"):
        result.assert_passed()


def test_coverage_opt_out_is_explicit_and_recorded(tmp_path):
    model = tmp_path / "m.aadl"
    model.write_text("package m\n")
    runner = AgreeRunner(make_tool(tmp_path, "[PROVED] X"), require_clause_coverage=False)
    result = runner.verify_files([model], "m.impl")
    result.assert_passed()
    assert result.to_dict()["require_clause_coverage"] is False
