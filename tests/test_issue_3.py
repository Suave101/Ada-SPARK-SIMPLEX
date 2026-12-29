import pytest

from src.aadl_agree_wrapper.AADL_Objects import DAL, Processor, SchedulingProtocol, System
from src.aadl_agree_wrapper.ProcessEngine import AgreeRunner, SimplexArchetype, TimingSpec

TIMING = TimingSpec(period_ms=5.0, deadline_ms=5.0, wcet_ms=1.0)


def cpu(name, owns_actuators=False):
    return Processor(name, DAL.A, True, 100.0, SchedulingProtocol.RMS, owns_actuators)


def build_system(prefixes):
    system = System("S", DAL.A, False)
    safe, adv = cpu("Safe", True), cpu("Adv")
    for index, prefix in enumerate(prefixes):
        SimplexArchetype(
            f"Ctl{index}", "State", "Cmd", {"roll": (-1.0, 1.0)}, 1.0, TIMING, safe, adv,
            id_prefix=prefix,
        ).build().apply_to(system)
    return system


def test_shared_prefix_is_rejected_before_the_tool_runs(tmp_path):
    marker = tmp_path / "ran"
    tool = tmp_path / "tool"
    tool.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    tool.chmod(0o755)
    with pytest.raises(ValueError, match="Duplicate clause_id .*Ctl0.*Ctl1"):
        AgreeRunner(tool).verify_system(build_system(["SIM", "SIM"]))
    assert not marker.exists()


def test_distinct_prefixes_keep_every_obligation():
    system = build_system(["ONE", "TWO"])
    obligations = sum(
        len(k.guarantees) + len(k.lemmas) for c in system.subcomponents for k in c.contracts
    )
    assert len(AgreeRunner("unused")._collect_expected_clauses(system)) == obligations
