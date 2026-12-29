"""Issue #8: envelope signal names must not overwrite Simplex constants."""
import pytest

from src.aadl_agree_wrapper.AADL_Objects import DAL, Processor, SchedulingProtocol
from src.aadl_agree_wrapper.ProcessEngine import SimplexArchetype, TimingSpec


def _simplex(envelope_bounds):
    safety = Processor(
        name="Safety_Core",
        dal_level=DAL.A,
        is_verified=True,
        clock_mhz=400.0,
        scheduling_protocol=SchedulingProtocol.RMS,
        owns_actuators=True,
    )
    advanced = Processor(
        name="ML_Coprocessor",
        dal_level=DAL.D,
        is_verified=False,
        clock_mhz=1200.0,
        scheduling_protocol=SchedulingProtocol.ARINC653,
        owns_actuators=False,
    )
    return SimplexArchetype(
        name="S",
        state_type="State",
        command_type="Cmd",
        envelope_bounds=envelope_bounds,
        command_delta_max=1.0,
        timing=TimingSpec(period_ms=5.0, deadline_ms=5.0, wcet_ms=1.0),
        safety_processor=safety,
        advanced_processor=advanced,
    )


@pytest.mark.parametrize(
    "envelope_bounds, signal, constant",
    [
        # Signals differing only by case share constant names.
        ({"Roll": (-1, 1), "roll": (-9, 9)}, "roll", "ROLL_MIN"),
        # Distinct labels that sanitize to the same identifier.
        ({"body rate": (-1, 1), "body_rate": (-9, 9)}, "body_rate", "BODY_RATE_MIN"),
        # Collision with a built-in constant.
        ({"command_delta": (-50, 50)}, "command_delta", "COMMAND_DELTA_MAX"),
    ],
)
def test_constant_name_collision_raises(envelope_bounds, signal, constant):
    arch = _simplex(envelope_bounds)
    with pytest.raises(ValueError) as excinfo:
        arch.build()
    assert f"'{signal}'" in str(excinfo.value)
    assert f"'{constant}'" in str(excinfo.value)


def test_distinct_signals_keep_their_own_bounds():
    bundle = _simplex({"roll": (-1, 1), "pitch": (-9, 9)}).build()
    constants = bundle.contracts[0].constants
    assert constants["COMMAND_DELTA_MAX"] == 1.0
    assert (constants["ROLL_MIN"], constants["ROLL_MAX"]) == (-1.0, 1.0)
    assert (constants["PITCH_MIN"], constants["PITCH_MAX"]) == (-9.0, 9.0)
