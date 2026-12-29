"""Issue #18: ArchetypeBundle.apply_to must not leave a partly modified system."""
import pytest

from src.aadl_agree_wrapper.AADL_Objects import (
    Binding,
    Connection,
    DAL,
    Port,
    PortDirection,
    Process,
    Processor,
    SchedulingProtocol,
    System,
)
from src.aadl_agree_wrapper.ProcessEngine import ArchetypeBundle


def _processor():
    return Processor(
        name="Core",
        dal_level=DAL.A,
        is_verified=True,
        clock_mhz=400.0,
        scheduling_protocol=SchedulingProtocol.RMS,
        owns_actuators=False,
    )


def _process(name):
    return Process(
        name=name,
        dal_level=DAL.A,
        is_verified=True,
        period_ms=5.0,
        deadline_ms=5.0,
        wcet_ms=1.0,
    )


def _connection(name):
    return Connection(
        name,
        Port("o", PortDirection.OUT, "Float64"),
        Port("i", PortDirection.IN, "Float64"),
    )


def _bundle(component_names, connection_names):
    components = [_process(n) for n in component_names]
    cpu = _processor()
    return ArchetypeBundle(
        archetype_name="Test",
        instance_name="T",
        components=components,
        connections=[_connection(n) for n in connection_names],
        bindings=[Binding(c, cpu) for c in components],
        contracts=[],
    )


def _system():
    existing = _process("taken_comp")
    return System(
        name="Sys",
        dal_level=DAL.A,
        is_verified=False,
        subcomponents=[existing],
        connections=[_connection("taken_conn")],
        bindings=[Binding(existing, _processor())],
    )


@pytest.mark.parametrize(
    "component_names, connection_names, message",
    [
        (["a", "b", "taken_comp"], ["c1"], "Component name collision in System 'Sys': 'taken_comp'."),
        (["a", "b", "a"], ["c1"], "Component name collision in System 'Sys': 'a'."),
        (["a", "b"], ["c1", "taken_conn"], "Connection name collision in System 'Sys': 'taken_conn'."),
        (["a", "b"], ["c1", "c1"], "Connection name collision in System 'Sys': 'c1'."),
    ],
)
def test_collision_leaves_system_unchanged(component_names, connection_names, message):
    system = _system()
    before = (list(system.subcomponents), list(system.connections), list(system.bindings))
    bundle = _bundle(component_names, connection_names)

    with pytest.raises(ValueError) as excinfo:
        bundle.apply_to(system)

    assert str(excinfo.value) == message
    assert (system.subcomponents, system.connections, system.bindings) == before


def test_successful_apply_appends_everything_in_order():
    system = _system()
    bundle = _bundle(["a", "b"], ["c1", "c2"])

    assert bundle.apply_to(system) is system
    assert [c.name for c in system.subcomponents] == ["taken_comp", "a", "b"]
    assert [c.name for c in system.connections] == ["taken_conn", "c1", "c2"]
    assert system.bindings[1:] == bundle.bindings
