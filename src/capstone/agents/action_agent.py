"""The action-proposing agent of the PlantGuard M6 team is the Procurement role (``capstone.agents.procurement_agent``).

This scaffold module only points to it: the role proposes a purchase draft from verified read-only lookups. It takes
no action: nothing is ordered, stored, approved or sent.
"""

from capstone.agents.procurement_agent import ProcurementRole

__all__ = ["ProcurementRole"]
