"""Phase 2 fix F-02: the two scaffold agent modules that only point to the M6 roles
(src/capstone/agents/action_agent.py and reviewer_agent.py) resolve to the real role classes and export nothing else."""

from capstone.agents import action_agent, procurement_agent, reviewer_agent, safety_reviewer


def test_the_action_agent_module_is_the_procurement_role():
    assert action_agent.ProcurementRole is procurement_agent.ProcurementRole
    assert action_agent.__all__ == ["ProcurementRole"]


def test_the_reviewer_agent_module_is_the_safety_reviewer():
    assert reviewer_agent.SafetyReviewer is safety_reviewer.SafetyReviewer
    assert reviewer_agent.__all__ == ["SafetyReviewer"]


def test_the_scaffold_modules_define_no_behaviour_of_their_own():
    for module in (action_agent, reviewer_agent):
        public = {name for name in vars(module) if not name.startswith("_")}
        assert public == set(module.__all__), module.__name__
