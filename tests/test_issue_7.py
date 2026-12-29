import re

import pytest

from src.aadl_agree_wrapper.AADL_Objects import DAL, Port, PortDirection, Process, Processor, SchedulingProtocol, System
from src.aadl_agree_wrapper.AGREE_Annex import AgreeContract, ClauseKind, ContractClause
from src.aadl_agree_wrapper.ProcessEngine import (
    AadlEmitter,
    SimplexArchetype,
    TimingSpec,
    _format_time,
)

TIMING = TimingSpec(period_ms=5.0, deadline_ms=5.0, wcet_ms=1.0)


def cpu(name, owns_actuators=False):
    return Processor(name, DAL.A, True, 100.0, SchedulingProtocol.RMS, owns_actuators)


@pytest.fixture
def text():
    system = System("S", DAL.A, False)
    SimplexArchetype(
        "Ctl", "State", "Cmd", {"roll": (-1.0, 1.0)}, 1.0, TIMING, cpu("Safe", True), cpu("Adv"),
        id_prefix="SIM",
    ).build().apply_to(system)
    return AadlEmitter().emit(system)


def section(text, header):
    name = header.split()[-1]
    return re.search(rf"^  {re.escape(header)}\n.*?^  end {re.escape(name)};", text, re.S | re.M).group(0)


def test_lemmas_are_only_in_the_system_implementation(text):
    impl = section(text, "system implementation S_Sys.impl")
    assert text.count("lemma ") == impl.count("lemma ") == 1
    assert "abs(Ctl_Gatekeeper.cmd_out) <= Ctl_Gatekeeper_COMMAND_DELTA_MAX;" in impl
    assert "const Ctl_Gatekeeper_COMMAND_DELTA_MAX : real = 1.0;" in impl


def test_abs_is_defined_before_use(text):
    assert text.index("fun abs(x : real) : real") < text.index("abs(safe_cmd_in)")


def test_timing_is_whole_and_on_threads(text):
    thread = section(text, "thread Ctl_Gatekeeper_Thread")
    assert "Period => 5 ms;" in thread
    assert "Compute_Execution_Time => 1 ms .. 1 ms;" in thread
    assert "properties" not in section(text, "process Ctl_Gatekeeper_Process")
    assert "worker: thread Ctl_Gatekeeper_Thread;" in text
    assert "Ctl_Gatekeeper: process Ctl_Gatekeeper_Process.impl;" in text


@pytest.mark.parametrize("ms,expected", [(5.0, "5 ms"), (2.5, "2500 us"), (0.1, "100 us"), (1e-6, "1 ns")])
def test_time_units(ms, expected):
    assert _format_time(ms) == expected


def test_data_types_resolve(text):
    assert "data Cmd extends Base_Types::Float_64" in text
    assert "roll: data Base_Types::Float_64;" in section(text, "data implementation State.impl")
    assert "state_in: in data port State.impl;" in text


def emit_with(data_type, constants=None):
    port = Port("x", PortDirection.IN, data_type)
    clause = ContractClause("G-1", ClauseKind.GUARANTEE, "d", "true")
    contract = AgreeContract("P", guarantees=[clause], constants=constants or {})
    proc = Process("P", DAL.A, True, 5.0, 5.0, 1.0, ports=[port], contracts=[contract])
    return AadlEmitter().emit(System("S", DAL.A, False, subcomponents=[proc]))


def test_base_aliases_and_imported_packages():
    assert "x: in data port Base_Types::Float_64;" in emit_with("Float64")
    imported = emit_with("Nav_Types::Position")
    assert "with Base_Types, Nav_Types;" in imported
    assert "x: in data port Nav_Types::Position;" in imported


def test_string_constants_are_rejected():
    with pytest.raises(TypeError, match="no string type"):
        emit_with("Float64", {"LABEL": "hello"})
