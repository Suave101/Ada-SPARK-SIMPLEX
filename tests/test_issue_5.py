from src.aadl_agree_wrapper.AADL_Objects import DAL, Processor, SchedulingProtocol, System
from src.aadl_agree_wrapper.ProcessEngine import SimplexArchetype, TimingSpec

TIMING = TimingSpec(period_ms=5.0, deadline_ms=5.0, wcet_ms=1.0)


def cpu(name, owns_actuators=False):
    return Processor(name, DAL.A, True, 100.0, SchedulingProtocol.RMS, owns_actuators)


def test_safety_controller_does_not_assume_the_envelope():
    bundle = SimplexArchetype(
        "Ctl", "State", "Cmd", {"roll": (-1.0, 1.0)}, 1.0, TIMING, cpu("Safe", True), cpu("Adv"),
        id_prefix="SIM",
    ).build()
    safe = next(c for c in bundle.contracts if c.owner_id == "Ctl_SafeCtrl")
    assert [c.expression for c in safe.assumptions] == ["true"]
    # The unconditional bound is what discharges the gatekeeper's assumption.
    assert safe.get_clause("G-SIM-SAFE-01").expression == "abs(safe_cmd_out) <= COMMAND_DELTA_MAX"
    gatekeeper = next(c for c in bundle.contracts if c.owner_id == "Ctl_Gatekeeper")
    assert gatekeeper.get_clause("A-SIM-GK-01").expression == "abs(safe_cmd_in) <= COMMAND_DELTA_MAX"
