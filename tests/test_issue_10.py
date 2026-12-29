import pytest

from src.aadl_agree_wrapper.AADL_Objects import (
    DAL, Binding, Bus, BusType, Connection, Port, PortDirection, Process, Processor, SchedulingProtocol, System,
)
from src.aadl_agree_wrapper.ProcessEngine import AadlEmitter, SimplexArchetype, TimingSpec

TIMING = TimingSpec(period_ms=5.0, deadline_ms=5.0, wcet_ms=1.0)


def cpu(name, owns_actuators=False):
    return Processor(name, DAL.A, True, 100.0, SchedulingProtocol.RMS, owns_actuators)


def proc(name, *ports):
    return Process(name, DAL.A, True, 5.0, 5.0, 1.0, ports=list(ports))


def test_bound_processors_are_declared_without_changing_the_model():
    system = System("S", DAL.A, False)
    SimplexArchetype(
        "Ctl", "State", "Cmd", {"roll": (-1.0, 1.0)}, 1.0, TIMING, cpu("Safe", True), cpu("Adv"),
    ).build().apply_to(system)
    before = list(system.subcomponents)
    text = AadlEmitter().emit(system)
    for name in ("Safe", "Adv"):
        assert text.count(f"      {name}: processor {name}_Proc;") == 1
        assert text.count(f"  processor {name}_Proc\n") == 1
    assert system.subcomponents == before


def test_nested_system_ports_are_relative():
    outer = Port("i", PortDirection.IN_OUT, "T")
    inner = Port("x", PortDirection.IN, "T")
    sub = System(
        "Sub", DAL.A, True, ports=[outer], subcomponents=[proc("P", inner)],
        connections=[Connection("c", outer, inner)],
    )
    text = AadlEmitter().emit(System("Root", DAL.A, True, subcomponents=[sub]))
    assert "c: port i -> P.x;" in text


def test_root_binding_to_nested_elements_uses_paths():
    a, b = Port("o", PortDirection.OUT, "T"), Port("i", PortDirection.IN, "T")
    left, right, core = proc("L", a), proc("R", b), cpu("Core")
    link, bus = Connection("link", a, b), Bus("Can", BusType.CAN)
    sub = System("Sub", DAL.A, True, subcomponents=[left, right, core], connections=[link])
    root = System(
        "Root", DAL.A, True, subcomponents=[sub], buses=[bus],
        bindings=[Binding(left, core), Binding(link, bus)],
    )
    text = AadlEmitter().emit(root)
    assert "(reference (Sub.Core)) applies to Sub.L;" in text
    assert "(reference (Can)) applies to Sub.link;" in text


def test_unreachable_references_are_rejected():
    deep = Port("i", PortDirection.IN, "T")
    out = Port("o", PortDirection.OUT, "T")
    sub = System("Sub", DAL.A, True, subcomponents=[proc("P", deep)])
    root = System(
        "Root", DAL.A, True, subcomponents=[sub, proc("Q", out)],
        connections=[Connection("skip", out, deep)],
    )
    with pytest.raises(ValueError, match="direct subcomponents"):
        AadlEmitter().emit(root)

    root = System("Root", DAL.A, True, bindings=[Binding(proc("Ghost"), cpu("Core"))])
    with pytest.raises(ValueError, match="Ghost"):
        AadlEmitter().emit(root)


def test_same_name_for_a_different_processor_is_rejected():
    p = proc("P")
    root = System("Root", DAL.A, True, subcomponents=[p, cpu("Core")], bindings=[Binding(p, cpu("Core"))])
    with pytest.raises(ValueError, match="different object"):
        AadlEmitter().emit(root)
