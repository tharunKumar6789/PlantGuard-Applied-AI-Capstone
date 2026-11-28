"""The reviewer of the PlantGuard M6 team is the Safety Reviewer role (``capstone.agents.safety_reviewer``).

This scaffold module only points to it: the role reviews grounding, asset-specific evidence, data quality, safety
wording and the procurement draft, and returns ``pass``, ``revise`` or ``escalate``. It cannot approve.
"""

from capstone.agents.safety_reviewer import SafetyReviewer

__all__ = ["SafetyReviewer"]
