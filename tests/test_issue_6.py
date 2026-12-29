import itertools
import re
from types import SimpleNamespace

from src.aadl_agree_wrapper.AADL_Objects import DAL, Processor, SchedulingProtocol, System
from src.aadl_agree_wrapper.ProcessEngine import (
    ComMonArchetype,
    FeedSpec,
    SimplexArchetype,
    TimingSpec,
    TmrVoterArchetype,
)

TIMING = TimingSpec(period_ms=5.0, deadline_ms=5.0, wcet_ms=1.0)


def cpu(name, owns_actuators=False):
    return Processor(name, DAL.A, True, 100.0, SchedulingProtocol.RMS, owns_actuators)


def holds(expression, env):
    """Evaluate the small AGREE subset used by the archetype contracts."""
    antecedent, arrow, consequent = expression.partition("=>")
    if arrow:
        return not holds(antecedent, env) or holds(consequent, env)
    return eval(re.sub(r"(?<![<>=!])=(?!=)", "==", expression.strip()), {"abs": abs}, env)


def check_lemmas(contract, variables):
    """Search a grid: whenever all assumptions and guarantees hold, so must every lemma."""
    models = 0
    for values in itertools.product(*variables.values()):
        env = {**contract.constants, **dict(zip(variables, values))}
        if all(holds(c.expression, env) for c in (*contract.assumptions, *contract.guarantees)):
            models += 1
            for lemma in contract.lemmas:
                assert holds(lemma.expression, env), (lemma.clause_id, env)
    assert models > 0


GRID = [-9.0, -1.0, 0.0, 1.0, 9.0]


def test_simplex_lemma_follows():
    bundle = SimplexArchetype(
        "Ctl", "State", "Cmd", {"roll": (-1.0, 1.0)}, 1.0, TIMING, cpu("Safe", True), cpu("Adv"),
    ).build()
    states = [SimpleNamespace(roll=r) for r in (-2.0, 0.0, 2.0)]
    check_lemmas(
        bundle.contracts[2],
        {"state_in": states, "adv_cmd_in": GRID, "safe_cmd_in": GRID, "cmd_out": GRID},
    )


def test_com_mon_lemma_follows():
    bundle = ComMonArchetype(
        "Mon", "State", "Cmd", 1.0, 0.5, TIMING, TIMING, cpu("A"), cpu("B"),
    ).build()
    check_lemmas(
        bundle.contracts[1],
        {"cmd_in": GRID, "ref_cmd_in": GRID, "cmd_out": GRID, "fault_flag_out": [True, False]},
    )


def test_tmr_voter_masks_an_outlier():
    feeds = [FeedSpec(f"f{i}", "Real") for i in range(3)]
    bundle = TmrVoterArchetype(
        "Vote", feeds, "Real", 1.0, TIMING, TIMING, [cpu("A"), cpu("B"), cpu("C")], cpu("V"),
    ).build()
    grid = [-9.0, 0.0, 1.0, 2.0, 9.0]
    check_lemmas(
        bundle.contracts[-1],
        {
            "ch1_in": grid, "ch2_in": grid, "ch3_in": grid, "voted_out": grid,
            "disagreement_fault_out": [True, False],
        },
    )
