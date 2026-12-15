"""M1: plans are valid DAGs and writes can never skip their checks."""
import pytest

from common.contracts import PlanStep, Understanding
from m1_orchestration.planner import WORKFLOWS, build_plan, pattern_of, validate_plan


@pytest.mark.parametrize("intent", sorted(WORKFLOWS))
def test_every_workflow_template_is_valid(intent):
    plan = build_plan(Understanding(intent=intent))
    validate_plan(plan)


def test_patterns():
    assert pattern_of(build_plan(Understanding(intent="policy_question"))) == "single_agent"
    assert pattern_of(build_plan(Understanding(intent="refund"))) == "sequential_specialists"
    assert pattern_of(build_plan(Understanding(intent="quote"))) == "parallel_reads"


def test_unknown_intent_is_rejected():
    with pytest.raises(ValueError, match="unsupported"):
        build_plan(Understanding(intent="unknown"))


def test_cycle_is_rejected():
    plan = [PlanStep(step_id="a", role="support", action="resolve_order", depends_on=["b"]),
            PlanStep(step_id="b", role="support", action="resolve_order", depends_on=["a"])]
    with pytest.raises(ValueError, match="cycle"):
        validate_plan(plan)


def test_refund_cannot_be_committed_before_eligibility_check():
    plan = [PlanStep(step_id="prepare", role="finance", action="prepare_refund"),
            PlanStep(step_id="commit", role="finance", action="commit_refund",
                     depends_on=["prepare"], side_effect="write")]
    with pytest.raises(ValueError, match="check_refund_eligibility"):
        validate_plan(plan)
