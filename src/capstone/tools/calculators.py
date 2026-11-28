"""Deterministic calculations with explicit units for the M2 tools (no LLM arithmetic).

calculate_downtime_cost: production downtime cost in rupees (INR), as the Data Sourcing Guide
defines it: hours lost x the hourly downtime cost, using the asset's own rate
(asset_criticality) and the class default (criticality_matrix) only when the asset is unknown.
Work-order mode takes the downtime minutes and the asset from work_orders and reports the stored
work_order_details.downtime_cost_inr for comparison.

Tool functions take validated arguments and a repository; run them through run_tool():

    run_tool(CALCULATE_DOWNTIME_COST, partial(calculate_downtime_cost, repository=repo), arguments)
"""

from __future__ import annotations

from capstone.schemas.response import ToolErrorCode
from capstone.schemas.tools import CalculateDowntimeCostArgs, CalculateDowntimeCostResult, downtime_cost_inr
from capstone.tools.repository import MockApiRepository
from capstone.tools.runner import ToolCallError

MINUTES_PER_HOUR = 60


def calculate_downtime_cost(
    args: CalculateDowntimeCostArgs, repository: MockApiRepository
) -> CalculateDowntimeCostResult:
    """Downtime cost for one of the three argument combinations the argument model allows."""
    if args.work_order_id is not None:
        return _from_work_order(args.work_order_id, repository)
    if args.asset_tag is not None:
        return _from_asset(args.downtime_hours, args.asset_tag, repository)
    return _from_class_default(args.downtime_hours, args.criticality, repository)


def _from_work_order(work_order_id: str, repository: MockApiRepository) -> CalculateDowntimeCostResult:
    order = repository.get("work_orders", work_order_id)
    if order is None:
        raise ToolCallError(ToolErrorCode.NOT_FOUND, f"No work order {work_order_id} exists.", field="work_order_id")
    asset = repository.require("asset_criticality", order.asset_tag)
    details = repository.require("work_order_details", work_order_id)
    hours = order.downtime_minutes / MINUTES_PER_HOUR
    rate = asset.downtime_cost_per_hour_inr
    cost = downtime_cost_inr(hours, rate)
    return CalculateDowntimeCostResult(
        downtime_hours=hours,
        rate_inr_per_hour=rate,
        rate_source="asset",
        criticality=asset.criticality,
        asset_tag=order.asset_tag,
        work_order_id=work_order_id,
        cost_inr=cost,
        recorded_cost_inr=details.downtime_cost_inr,
        calculation=(
            f"{order.downtime_minutes} min = {hours:g} h x {rate:,} INR/h ({order.asset_tag} rate) = {cost:,} INR"
        ),
    )


def _from_asset(hours: float, asset_tag: str, repository: MockApiRepository) -> CalculateDowntimeCostResult:
    if repository.get("assets", asset_tag) is None:
        raise ToolCallError(ToolErrorCode.NOT_FOUND, f"No machine with asset_tag {asset_tag} exists.", field="asset_tag")
    asset = repository.require("asset_criticality", asset_tag)
    rate = asset.downtime_cost_per_hour_inr
    cost = downtime_cost_inr(hours, rate)
    return CalculateDowntimeCostResult(
        downtime_hours=hours,
        rate_inr_per_hour=rate,
        rate_source="asset",
        criticality=asset.criticality,
        asset_tag=asset_tag,
        work_order_id=None,
        cost_inr=cost,
        recorded_cost_inr=None,
        calculation=f"{hours:g} h x {rate:,} INR/h ({asset_tag} rate) = {cost:,} INR",
    )


def _from_class_default(hours: float, criticality: str, repository: MockApiRepository) -> CalculateDowntimeCostResult:
    rule = repository.require("criticality_matrix", criticality)
    rate = rule.default_downtime_cost_inr_per_hour
    cost = downtime_cost_inr(hours, rate)
    return CalculateDowntimeCostResult(
        downtime_hours=hours,
        rate_inr_per_hour=rate,
        rate_source="class_default",
        criticality=criticality,
        asset_tag=None,
        work_order_id=None,
        cost_inr=cost,
        recorded_cost_inr=None,
        calculation=f"{hours:g} h x {rate:,} INR/h (class {criticality} default rate) = {cost:,} INR",
    )
