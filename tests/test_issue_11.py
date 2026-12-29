import pytest

from src.aadl_agree_wrapper.AADL_Objects import (
    DAL,
    Connection,
    ConnectionLevel,
    Port,
    PortDirection,
    Process,
    System,
)
from src.aadl_agree_wrapper.ProcessEngine import AadlEmitter

IN, OUT = PortDirection.IN, PortDirection.OUT


def build(down_source=None):
    sys_in, sys_out = Port("sys_in", IN, "T"), Port("sys_out", OUT, "T")
    p_in, p_out = Port("x", IN, "T"), Port("y", OUT, "T")
    proc = Process("P", DAL.A, True, 5.0, 5.0, 1.0, ports=[p_in, p_out])
    return System(
        "S", DAL.A, True, ports=[sys_in, sys_out], subcomponents=[proc],
        connections=[
            Connection("down", down_source or sys_in, p_in, ConnectionLevel.DOWN),
            Connection("up", p_out, sys_out, ConnectionLevel.UP),
        ],
    )


def test_system_ports_connect_to_subcomponents():
    text = AadlEmitter().emit(build())
    assert "down: port sys_in -> P.x;" in text
    assert "up: port P.y -> sys_out;" in text


def test_level_must_match_the_system():
    with pytest.raises(ValueError, match="must join a port of System 'S'"):
        AadlEmitter().emit(build(down_source=Port("stray", IN, "T")))


@pytest.mark.parametrize(
    "source,destination,level",
    [
        (OUT, IN, ConnectionLevel.DOWN),
        (IN, OUT, ConnectionLevel.DOWN),
        (OUT, IN, ConnectionLevel.UP),
        (IN, OUT, ConnectionLevel.UP),
        (IN, IN, ConnectionLevel.PEER),
        (OUT, OUT, ConnectionLevel.PEER),
    ],
)
def test_wrong_directions_are_rejected(source, destination, level):
    with pytest.raises(ValueError):
        Connection("bad", Port("a", source, "T"), Port("b", destination, "T"), level)


def test_type_mismatch_still_rejected():
    with pytest.raises(TypeError):
        Connection("bad", Port("a", IN, "T"), Port("b", IN, "U"), ConnectionLevel.DOWN)
