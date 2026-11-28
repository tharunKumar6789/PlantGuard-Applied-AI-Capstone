"""Read-only lookups over the runtime copy of the mock API tables for the M2 tools.

find_spare_parts: spare parts from inventory joined to part_suppliers (the Data Sourcing Guide's
mapping for the spare-parts inventory API). Every supplied search criterion must match (AND);
an exact part_number that does not exist is NOT_FOUND, while criteria that match nothing give
an empty successful result. Results are sorted by part_number.

find_available_technicians: who can take a job on a given day, from technicians and
technician_calendar ("filter technicians by trade, then keep calendar rows with status on_shift and
enough available_hours", Data Sourcing Guide 4.5.3). The trade may match the primary or the
secondary skill. Read-only: nobody is booked, assigned or dispatched.

get_sensor_history: the last N hourly readings of one machine (telemetry, plus telemetry_pressure
for classes with a pressure system), summarised and compared with the class's alarm limits in
asset_classes. Hour 719 is the most recent hour; the window is 720-N through 719.

Tool functions take validated arguments and a repository; run them through run_tool():

    run_tool(FIND_SPARE_PARTS, partial(find_spare_parts, repository=repo), arguments)
    run_tool(FIND_AVAILABLE_TECHNICIANS,
             partial(find_available_technicians, repository=repo, reference_date=settings.intake.reference_date),
             arguments)
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import date
from statistics import fmean, linear_regression
from typing import get_args

from capstone.schemas.response import ToolErrorCode
from capstone.schemas.tools import (
    MAX_HISTORY_HOURS,
    UNITS,
    AvailableTechnicianItem,
    Certification,
    FindAvailableTechniciansArgs,
    FindAvailableTechniciansResult,
    FindSparePartsArgs,
    FindSparePartsResult,
    GetSensorHistoryArgs,
    HistoryWindow,
    ReadingSummary,
    SensorHistoryResult,
    SparePartItem,
    scheduling_window,
)
from capstone.tools.repository import (
    AssetClassRow,
    InventoryRow,
    MockApiRepository,
    TechnicianCalendarRow,
    TechnicianRow,
)
from capstone.tools.runner import ToolCallError

logger = logging.getLogger(__name__)


def find_spare_parts(args: FindSparePartsArgs, repository: MockApiRepository) -> FindSparePartsResult:
    """Parts matching every given criterion, sorted by part_number, at most args.max_results."""
    if args.part_number is not None:
        part = repository.get("inventory", args.part_number)
        if part is None:
            raise ToolCallError(ToolErrorCode.NOT_FOUND, f"No part {args.part_number} exists.", field="part_number")
        candidates: tuple[InventoryRow, ...] = (part,)
    else:
        candidates = repository.rows("inventory")

    needle = args.description_contains.casefold() if args.description_contains is not None else None
    matches = sorted(
        (
            part
            for part in candidates
            if (args.asset_code is None or part.asset_code == args.asset_code)
            and (needle is None or needle in part.description.casefold())
            and (not args.at_or_below_reorder_point_only or part.on_hand <= part.reorder_point)
        ),
        key=lambda part: part.part_number,
    )
    shown = matches[: args.max_results]
    return FindSparePartsResult(
        parts=tuple(_spare_part_item(part, repository) for part in shown),
        total_matches=len(matches),
        returned=len(shown),
        truncated=len(matches) > len(shown),
    )


def _spare_part_item(part: InventoryRow, repository: MockApiRepository) -> SparePartItem:
    quote = repository.get("part_suppliers", part.part_number)
    if quote is None:  # every part has one supplier quote; a missing one is a data inconsistency
        logger.error("part %s exists in inventory but has no row in part_suppliers", part.part_number)
        raise ToolCallError(
            ToolErrorCode.DATA_UNAVAILABLE,
            f"Supplier terms for part {part.part_number} are unavailable right now. Tell the user; do not guess them.",
        )
    return SparePartItem(
        part_number=part.part_number,
        description=part.description,
        asset_code=part.asset_code,
        on_hand=part.on_hand,
        reorder_point=part.reorder_point,
        at_or_below_reorder_point=part.on_hand <= part.reorder_point,
        unit_cost_inr=part.unit_cost_inr,
        lead_time_days=part.lead_time_days,
        supplier_tier=part.supplier_tier,
        criticality=part.criticality,
        supplier_id=quote.supplier_id,
        min_order_quantity=quote.min_order_quantity,
    )


# --- find_available_technicians -------------------------------------------------------------

SKILL_LEVEL_RANK = {"L1": 1, "L2": 2, "L3": 3}  # L1 trainee, L2 technician, L3 senior


def find_available_technicians(
    args: FindAvailableTechniciansArgs, repository: MockApiRepository, reference_date: date
) -> FindAvailableTechniciansResult:
    """Technicians who can take the job on args.date, most free hours first. Read-only."""
    _check_scheduling_window(args.date, repository, reference_date)

    matches: list[AvailableTechnicianItem] = []
    for technician in repository.rows("technicians"):
        matched_by = _trade_match(technician, args.trade)
        if matched_by is None:
            continue
        day = repository.get("technician_calendar", technician.technician_id, args.date)
        if day is None:  # the calendar has one row per technician per day; a gap is a data inconsistency
            logger.error("technician %s has no calendar row for %s", technician.technician_id, args.date)
            raise ToolCallError(
                ToolErrorCode.DATA_UNAVAILABLE,
                f"The scheduling calendar for {args.date.isoformat()} is incomplete. Tell the user; do not guess availability.",
            )
        if not _is_available(technician, day, args):
            continue
        matches.append(_technician_item(technician, day, matched_by))

    matches.sort(key=lambda m: (-m.available_hours, -SKILL_LEVEL_RANK[m.skill_level], m.technician_id))
    shown = matches[: args.max_results]
    return FindAvailableTechniciansResult(
        date=args.date, matches=tuple(shown), total_matches=len(matches), truncated=len(matches) > len(shown)
    )


def _check_scheduling_window(day: date, repository: MockApiRepository, reference_date: date) -> None:
    """Dates from today (reference_date) to the calendar's last day, read from the data itself.

    The argument model checks the same window when validation context is given; this check makes
    the tool safe without it.
    """
    calendar_dates = [row.date for row in repository.rows("technician_calendar")]
    try:
        (first, last), = scheduling_window(reference_date, min(calendar_dates), max(calendar_dates)).values()
    except ValueError:
        logger.error("scheduling calendar ends before the reference date %s", reference_date)
        raise ToolCallError(
            ToolErrorCode.DATA_UNAVAILABLE,
            "The scheduling calendar has no dates from today onward. Tell the user; do not guess availability.",
        ) from None
    if not first <= day <= last:
        raise ToolCallError(
            ToolErrorCode.OUT_OF_RANGE,
            f"date {day.isoformat()} is outside the scheduling calendar; choose a date from "
            f"{first.isoformat()} to {last.isoformat()}",
            field="date",
        )


def _trade_match(technician: TechnicianRow, trade: str) -> str | None:
    if technician.primary_skill == trade:
        return "primary"
    if technician.secondary_skill == trade:
        return "secondary"
    return None


def _certifications(technician: TechnicianRow) -> tuple[str, ...]:
    """Permit types the technician is certified for, in the schema's order (column X_certified)."""
    return tuple(permit for permit in get_args(Certification) if getattr(technician, f"{permit}_certified"))


def _is_available(technician: TechnicianRow, day: TechnicianCalendarRow, args: FindAvailableTechniciansArgs) -> bool:
    return (
        day.status == "on_shift"
        and day.available_hours >= args.hours_needed
        and (args.shift is None or day.shift == args.shift)
        and (args.required_certification is None or args.required_certification in _certifications(technician))
        and (not args.require_loto_authorised or technician.loto_authorised)
    )


def _technician_item(technician: TechnicianRow, day: TechnicianCalendarRow, matched_by: str) -> AvailableTechnicianItem:
    return AvailableTechnicianItem(
        technician_id=technician.technician_id,
        name=technician.name,
        matched_by=matched_by,
        skill_level=technician.skill_level,
        shift=day.shift,
        shift_start=day.shift_start,
        shift_end=day.shift_end,
        available_hours=day.available_hours,
        booked_hours=day.booked_hours,
        certifications=_certifications(technician),
        loto_authorised=technician.loto_authorised,
        home_line=technician.home_line,
    )


# --- get_sensor_history ---------------------------------------------------------------------

HOURS_PER_DAY = 24


def get_sensor_history(args: GetSensorHistoryArgs, repository: MockApiRepository) -> SensorHistoryResult:
    """Summary of the last args.hours hourly readings of one machine. Read-only."""
    asset = repository.get("assets", args.asset_tag)
    if asset is None:
        raise ToolCallError(ToolErrorCode.NOT_FOUND, f"No machine with asset_tag {args.asset_tag} exists.", field="asset_tag")
    limits = repository.get("asset_classes", asset.asset_code)
    if limits is None:  # every machine's class has a row; a missing one is a data inconsistency
        logger.error("asset class %s of %s has no row in asset_classes", asset.asset_code.value, args.asset_tag)
        raise _history_unavailable(args.asset_tag)

    first = MAX_HISTORY_HOURS - args.hours
    hours = range(first, MAX_HISTORY_HOURS)
    telemetry = [_hour(repository, "telemetry", args.asset_tag, hour) for hour in hours]
    readings = [
        _summary("vibration_mm_s", hours, [row.vibration_mm_s for row in telemetry], limits),
        _summary("temp_c", hours, [row.temp_c for row in telemetry], limits),
        _summary("current_a", hours, [row.current_a for row in telemetry], limits),
    ]
    pressure_monitored = limits.pressure_nominal_bar is not None
    if pressure_monitored:
        pressure = [_hour(repository, "telemetry_pressure", args.asset_tag, hour) for hour in hours]
        readings.append(_summary("pressure_bar", hours, [row.pressure_bar for row in pressure], limits))

    return SensorHistoryResult(
        asset_tag=args.asset_tag,
        asset_code=asset.asset_code,
        criticality=asset.criticality,
        pressure_monitored=pressure_monitored,
        window=HistoryWindow(first_hour_index=first, last_hour_index=MAX_HISTORY_HOURS - 1, hours=args.hours),
        readings=tuple(readings),
    )


def _hour(repository: MockApiRepository, table: str, asset_tag: str, hour: int):
    row = repository.get(table, asset_tag, hour)
    if row is None:  # every machine has hours 0-719; a gap is a data inconsistency
        logger.error("%s has no row for %s hour %d", table, asset_tag, hour)
        raise _history_unavailable(asset_tag)
    return row


def _history_unavailable(asset_tag: str) -> ToolCallError:
    return ToolCallError(
        ToolErrorCode.DATA_UNAVAILABLE,
        f"The sensor history of {asset_tag} is incomplete right now. Tell the user; do not guess the readings.",
    )


def _summary(measure: str, hours: Sequence[int], values: list[float], limits: AssetClassRow) -> ReadingSummary:
    """Statistics, trend and alarm comparison for one measurement, using the class's limits."""
    latest, minimum, maximum = values[-1], min(values), max(values)
    mean = min(max(fmean(values), minimum), maximum)  # guard against a last-digit rounding step past the range
    trend = linear_regression(list(hours), values).slope * HOURS_PER_DAY if len(values) > 1 else None
    warning = trip = nominal = low_alarm = None
    at_or_above_warning = at_or_above_trip = below_low_alarm = None
    if measure == "vibration_mm_s":
        warning, trip = limits.vibration_warning_mm_s, limits.vibration_trip_mm_s
    elif measure == "temp_c":
        warning, trip = limits.temp_warning_c, limits.temp_trip_c
    elif measure == "pressure_bar":
        nominal, low_alarm = limits.pressure_nominal_bar, limits.pressure_low_alarm_bar

    if warning is not None:  # upper limits: at or above the limit
        at_or_above_warning = sum(v >= warning for v in values)
        at_or_above_trip = sum(v >= trip for v in values)
        status = "trip" if latest >= trip else "warning" if latest >= warning else "normal"
    elif low_alarm is not None:  # low-pressure alarm: below the limit
        below_low_alarm = sum(v < low_alarm for v in values)
        status = "below_low_alarm" if latest < low_alarm else "normal"
    else:
        status = "no_limit"

    return ReadingSummary(
        measure=measure,
        unit=UNITS[measure],
        latest=latest,
        minimum=minimum,
        maximum=maximum,
        mean=mean,
        change_per_24h=trend,
        warning_limit=warning,
        trip_limit=trip,
        nominal=nominal,
        low_alarm=low_alarm,
        latest_status=status,
        hours_at_or_above_warning=at_or_above_warning,
        hours_at_or_above_trip=at_or_above_trip,
        hours_below_low_alarm=below_low_alarm,
    )
