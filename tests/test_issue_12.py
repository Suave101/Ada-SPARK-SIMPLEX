import pytest

from src.aadl_agree_wrapper.AADL_Objects import DAL, Processor, SchedulingProtocol, System
from src.aadl_agree_wrapper.ProcessEngine import (
    AadlEmitter,
    ComMonArchetype,
    FeedSpec,
    SimplexArchetype,
    TimingSpec,
    TmrVoterArchetype,
    _format_scalar,
)

TIMING = TimingSpec(period_ms=5.0, deadline_ms=5.0, wcet_ms=1.0)


def cpu(name, owns_actuators=False, dal=DAL.A):
    return Processor(name, dal, True, 100.0, SchedulingProtocol.RMS, owns_actuators)


NAN, INF = float("nan"), float("inf")


def simplex(name="Ctl", bounds=(-1.0, 1.0), delta=1.0, timing=TIMING, safe=None, adv=None):
    return SimplexArchetype(
        name, "State", "Cmd", {"roll": bounds}, delta, timing,
        safe or cpu("Safe", True), adv or cpu("Adv"),
    )


@pytest.mark.parametrize("value", [NAN, INF, -INF])
def test_non_finite_values_are_rejected(value):
    for build in (
        lambda: simplex(bounds=(value, 1.0)),
        lambda: simplex(delta=value),
        lambda: FeedSpec("f", "Real", bound_max=value),
        lambda: TimingSpec(value, 5.0, 1.0),
        lambda: ComMonArchetype("M", "S", "C", 1.0, value, TIMING, TIMING, cpu("A"), cpu("B")),
        lambda: _format_scalar(value),
    ):
        with pytest.raises(ValueError):
            build()


@pytest.mark.parametrize(
    "value,text",
    [(1e-7, "0.0000001"), (1e20, "100000000000000000000.0"), (-0.0, "0.0"), (0.5, "0.5"), (3.0, "3.0")],
)
def test_reals_use_plain_decimals(value, text):
    assert _format_scalar(value) == ("real", text)


def test_processor_dal_must_cover_the_software():
    with pytest.raises(ValueError, match="only DAL E"):
        simplex(safe=cpu("Safe", True, DAL.E))


def test_overload_within_one_archetype():
    # The safety controller and gatekeeper share a processor: 4 ms + 4 ms in 5 ms.
    with pytest.raises(ValueError, match="overloaded"):
        simplex(timing=TimingSpec(5.0, 5.0, 4.0))


def test_overload_across_archetypes_is_found_at_emission():
    safe, adv, system = cpu("Safe", True), cpu("Adv"), System("S", DAL.A, False)
    for name in ("One", "Two"):
        simplex(name, timing=TimingSpec(5.0, 5.0, 1.5), safe=safe, adv=adv).build().apply_to(system)
    with pytest.raises(ValueError, match="overloaded"):
        AadlEmitter().emit(system)


def test_one_sided_feed_bounds_are_kept():
    feeds = [FeedSpec("lo", "Real", bound_min=0.0), FeedSpec("hi", "Real", bound_max=9.0), FeedSpec("no", "Real")]
    bundle = TmrVoterArchetype(
        "V", feeds, "Real", 1.0, TIMING, TIMING, [cpu("A"), cpu("B"), cpu("C")], cpu("D"),
    ).build()
    assert [c.guarantees[0].expression for c in bundle.contracts[:3]] == [
        "(sample_out >= SAMPLE_MIN)", "(sample_out <= SAMPLE_MAX)", "true",
    ]
    assert bundle.contracts[0].constants == {"SAMPLE_MIN": 0.0}
