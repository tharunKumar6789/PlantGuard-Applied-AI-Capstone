"""Tool schemas for the M2 maintenance agent: names, descriptions, argument and result models.

A schema is what the model sees of a tool: its verb_noun name, a description saying what it
does and when (not) to use it, and a JSON schema of its arguments built from the argument
model (rubric M2.C2). Result models define the typed `result` of a ToolSuccess envelope
(schemas/response.py). Nothing here calls a tool, registers one or talks to an LLM, so the same
models can serve the M2 agent loop, M5 LangGraph nodes and the M6 MCP server.

Field descriptions are written for the model: every argument and result field has one. Model
docstrings also end up in the JSON schema, so they never mention hidden data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationInfo, model_validator
from pydantic_core import PydanticCustomError

from capstone.schemas.intake import ReadingName
from capstone.schemas.response import TOOL_NAME_PATTERN
from capstone.tools.repository import (
    AssetCodeValue,
    AssetTag,
    Criticality,
    IsoDate,
    LocalDateTime,
    NonNegativeInt,
    PartNumber,
    PermitType,
    ProductionLine,
    Shift,
    SkillLevel,
    SupplierId,
    SupplierTier,
    TechnicianId,
    Text,
    Trade,
    WorkOrderId,
)

# Telemetry holds 720 hourly rows per machine, hour_index 0 (oldest) to 719 (most recent)
# (Data Sourcing Guide, Appendix B.3).
MAX_HISTORY_HOURS = 720
DEFAULT_HISTORY_HOURS = 24


class _ToolModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


@dataclass(frozen=True)
class ToolSchema:
    """One tool's specification: what the model is shown, and the models that check it."""

    name: str
    description: str
    arguments: type[BaseModel]
    result: type[BaseModel]

    def __post_init__(self) -> None:
        if not re.fullmatch(TOOL_NAME_PATTERN, self.name):
            raise ValueError(f"tool name {self.name!r} is not verb_noun snake_case")
        if not self.description.strip():
            raise ValueError(f"tool {self.name!r} needs a description")

    def parameters_schema(self) -> dict[str, Any]:
        """The JSON schema of the arguments, as shown to the model."""
        return self.arguments.model_json_schema()


# --- get_sensor_history ---------------------------------------------------------------------

Unit = Literal["mm/s", "°C", "A", "bar"]
AlarmStatus = Literal["normal", "warning", "trip", "below_low_alarm", "no_limit"]
HourCount = Annotated[int, Field(ge=0, le=MAX_HISTORY_HOURS)]

UNITS: dict[str, str] = {"vibration_mm_s": "mm/s", "temp_c": "°C", "current_a": "A", "pressure_bar": "bar"}
UPPER_LIMIT_MEASURES = frozenset({"vibration_mm_s", "temp_c"})  # warning and trip limits in asset_classes
LOW_ALARM_MEASURES = frozenset({"pressure_bar"})  # nominal and low-alarm limit in asset_classes
ALWAYS_REPORTED = frozenset({"vibration_mm_s", "temp_c", "current_a"})


class GetSensorHistoryArgs(_ToolModel):
    """Arguments for get_sensor_history."""

    asset_tag: AssetTag = Field(
        description="Exact asset tag of one machine, e.g. VPW-PUMP-CENT-02 or VPW-CNC-MILL-01."
    )
    hours: int = Field(
        default=DEFAULT_HISTORY_HOURS,
        ge=1,
        le=MAX_HISTORY_HOURS,
        description=(
            f"How many of the most recent hourly readings to summarise, 1 to {MAX_HISTORY_HOURS} "
            f"(the history holds {MAX_HISTORY_HOURS} hours, 30 days). Default {DEFAULT_HISTORY_HOURS}; "
            "use 168 for the last 7 days."
        ),
    )


class HistoryWindow(_ToolModel):
    """The hours that were summarised."""

    first_hour_index: int = Field(ge=0, lt=MAX_HISTORY_HOURS, description="Oldest hour in the window (0 is the oldest hour of the history).")
    last_hour_index: int = Field(ge=0, lt=MAX_HISTORY_HOURS, description="Newest hour in the window; 719 is the most recent reading.")
    hours: int = Field(ge=1, le=MAX_HISTORY_HOURS, description="Number of hourly readings in the window.")

    @model_validator(mode="after")
    def _consistent(self) -> HistoryWindow:
        if self.last_hour_index - self.first_hour_index + 1 != self.hours:
            raise ValueError("hours must equal last_hour_index - first_hour_index + 1")
        return self


class ReadingSummary(_ToolModel):
    """One measurement over the window, compared with the alarm limits of the machine's class."""

    measure: ReadingName = Field(description="Which measurement this summary is for.")
    unit: Unit = Field(description="Unit of every value in this summary: mm/s RMS, °C (surface), A or bar.")
    latest: float = Field(description="Most recent reading in the window.")
    minimum: float = Field(description="Lowest reading in the window.")
    maximum: float = Field(description="Highest reading in the window.")
    mean: float = Field(description="Average reading over the window.")
    change_per_24h: float | None = Field(
        description=(
            "Trend: least-squares slope over the window, in the unit per 24 hours. Positive means "
            "rising. Null when the window has only one hour."
        )
    )
    warning_limit: float | None = Field(description="Warning limit for this machine class; null if this measurement has none.")
    trip_limit: float | None = Field(description="Trip limit for this machine class; null if this measurement has none.")
    nominal: float | None = Field(description="Normal operating pressure for this machine class; pressure only, otherwise null.")
    low_alarm: float | None = Field(description="Low-pressure alarm limit for this machine class; pressure only, otherwise null.")
    latest_status: AlarmStatus = Field(
        description=(
            "Latest reading against the limits: trip (at or above the trip limit), warning (at or "
            "above the warning limit), below_low_alarm (pressure below its low-alarm limit), normal, "
            "or no_limit when the class has no alarm limit for this measurement."
        )
    )
    hours_at_or_above_warning: HourCount | None = Field(
        description="Hours in the window at or above the warning limit; null if there is no warning limit."
    )
    hours_at_or_above_trip: HourCount | None = Field(
        description="Hours in the window at or above the trip limit; null if there is no trip limit."
    )
    hours_below_low_alarm: HourCount | None = Field(
        description="Hours in the window below the low-alarm limit; pressure only, otherwise null."
    )

    @model_validator(mode="after")
    def _consistent(self) -> ReadingSummary:
        if self.unit != UNITS[self.measure]:
            raise ValueError(f"unit for {self.measure} must be {UNITS[self.measure]}")
        if not (self.minimum <= self.latest <= self.maximum and self.minimum <= self.mean <= self.maximum):
            raise ValueError("latest and mean must lie between minimum and maximum")

        upper = (self.warning_limit, self.trip_limit, self.hours_at_or_above_warning, self.hours_at_or_above_trip)
        low = (self.nominal, self.low_alarm, self.hours_below_low_alarm)
        if self.measure in UPPER_LIMIT_MEASURES:
            if any(v is None for v in upper) or any(v is not None for v in low):
                raise ValueError(f"{self.measure} has warning/trip limits and hour counts, and no pressure limits")
            if self.warning_limit >= self.trip_limit:
                raise ValueError("warning_limit must be below trip_limit")
            if self.hours_at_or_above_trip > self.hours_at_or_above_warning:
                raise ValueError("hours_at_or_above_trip cannot exceed hours_at_or_above_warning")
            expected = (
                "trip" if self.latest >= self.trip_limit else "warning" if self.latest >= self.warning_limit else "normal"
            )
        elif self.measure in LOW_ALARM_MEASURES:
            if any(v is None for v in low) or any(v is not None for v in upper):
                raise ValueError(f"{self.measure} has nominal/low_alarm limits and an hour count, and no warning/trip limits")
            expected = "below_low_alarm" if self.latest < self.low_alarm else "normal"
        else:
            if any(v is not None for v in (*upper, *low)):
                raise ValueError(f"{self.measure} has no alarm limits in the asset class data")
            expected = "no_limit"
        if self.latest_status != expected:
            raise ValueError(f"latest_status must be {expected!r} for latest={self.latest}")
        return self


class SensorHistoryResult(_ToolModel):
    """Summary of one machine's recent sensor history."""

    asset_tag: AssetTag = Field(description="The machine that was summarised.")
    asset_code: AssetCodeValue = Field(description="The machine's class, which sets its alarm limits.")
    criticality: Criticality = Field(description="The machine's criticality class, A (most critical) to C.")
    pressure_monitored: bool = Field(
        description="True if this machine class has a pressure system; only then is pressure_bar reported."
    )
    window: HistoryWindow = Field(description="The hours that were summarised.")
    # strict=False only lets a JSON list become this tuple; each summary is still validated strictly.
    readings: tuple[ReadingSummary, ...] = Field(
        strict=False,
        description=(
            "One summary per measurement: vibration_mm_s, temp_c and current_a always, and "
            "pressure_bar when pressure_monitored is true."
        )
    )

    @model_validator(mode="after")
    def _consistent(self) -> SensorHistoryResult:
        measures = [r.measure for r in self.readings]
        if len(measures) != len(set(measures)):
            raise ValueError("each measurement may appear only once")
        expected = ALWAYS_REPORTED | ({"pressure_bar"} if self.pressure_monitored else set())
        if set(measures) != expected:
            raise ValueError(f"readings must be exactly {sorted(expected)}")
        for reading in self.readings:
            counts = (reading.hours_at_or_above_warning, reading.hours_at_or_above_trip, reading.hours_below_low_alarm)
            if any(c is not None and c > self.window.hours for c in counts):
                raise ValueError(f"{reading.measure}: an hour count exceeds the window of {self.window.hours} hours")
        return self


GET_SENSOR_HISTORY = ToolSchema(
    name="get_sensor_history",
    description=(
        "Summarise one machine's recent hourly sensor history (vibration, surface temperature, "
        "motor current and, for machines with a pressure system, pressure) and compare it with the "
        "alarm limits for that machine's class. Use for questions about how a machine's readings "
        "have behaved or are trending, e.g. \"has pump 2's vibration been rising this week?\". "
        "Requires the exact asset tag, e.g. VPW-PUMP-CENT-02. Do not use for work orders, spare "
        "parts, downtime costs or technician availability. It reports measurements only and does "
        "not diagnose faults."
    ),
    arguments=GetSensorHistoryArgs,
    result=SensorHistoryResult,
)


# --- calculate_downtime_cost ----------------------------------------------------------------

RateSource = Literal["asset", "class_default"]
COMBINATION_HELP = "give work_order_id alone, or downtime_hours with exactly one of asset_tag or criticality"


def downtime_cost_inr(downtime_hours: float, rate_inr_per_hour: int) -> int:
    """Hours lost x hourly rate, rounded to the nearest rupee (half a rupee rounds up).

    The Data Sourcing Guide defines downtime cost as hours lost x the hourly rate; the recorded
    work-order costs are whole rupees and match this for all 400 work orders.
    """
    exact = Decimal(str(downtime_hours)) * rate_inr_per_hour
    return int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP))


class CalculateDowntimeCostArgs(_ToolModel):
    """Arguments for calculate_downtime_cost. Give work_order_id alone, or downtime_hours with
    exactly one of asset_tag (the machine is known) or criticality (the machine is unknown)."""

    work_order_id: WorkOrderId | None = Field(
        default=None,
        description="A work order, e.g. VPW-WO-00042; its recorded downtime and machine are used. Give it alone.",
    )
    downtime_hours: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        description="Hours of production lost, more than 0, e.g. 6 or 1.5. Use with asset_tag or criticality.",
    )
    asset_tag: AssetTag | None = Field(
        default=None,
        description="The machine, e.g. VPW-HYD-PRESS-02; its own hourly downtime cost is used. Use with downtime_hours.",
    )
    criticality: Criticality | None = Field(
        default=None,
        description=(
            "Criticality class A, B or C. Only when the specific machine is unknown: the class default "
            "hourly rate is used. Use with downtime_hours, never together with asset_tag."
        ),
    )

    @model_validator(mode="after")
    def _one_mode(self) -> CalculateDowntimeCostArgs:
        others = (self.downtime_hours, self.asset_tag, self.criticality)
        if self.work_order_id is not None:
            if any(v is not None for v in others):
                raise ValueError(f"work_order_id cannot be combined with other arguments; {COMBINATION_HELP}")
            return self
        if self.downtime_hours is None:
            raise ValueError(f"no downtime given; {COMBINATION_HELP}")
        if (self.asset_tag is None) == (self.criticality is None):
            raise ValueError(f"downtime_hours needs exactly one of asset_tag or criticality; {COMBINATION_HELP}")
        return self


class CalculateDowntimeCostResult(_ToolModel):
    """The downtime cost and how it was calculated."""

    downtime_hours: float = Field(
        ge=0,
        allow_inf_nan=False,
        description="Hours of production lost. 0 only when a work order recorded no downtime.",
    )
    rate_inr_per_hour: int = Field(gt=0, description="Hourly downtime cost used, in rupees (INR) per hour.")
    rate_source: RateSource = Field(
        description="asset: the machine's own hourly rate; class_default: its criticality class's default rate."
    )
    criticality: Criticality = Field(description="Criticality class A (most critical) to C of the machine or the class used.")
    asset_tag: AssetTag | None = Field(description="The machine whose rate was used; null when a class default was used.")
    work_order_id: WorkOrderId | None = Field(description="The work order whose downtime was used; null otherwise.")
    cost_inr: int = Field(ge=0, description="Downtime cost in rupees (INR): downtime_hours x rate_inr_per_hour, rounded to the nearest rupee.")
    recorded_cost_inr: int | None = Field(
        ge=0,
        description="The downtime cost stored on the work order, for comparison; null when no work order was used.",
    )
    calculation: Annotated[str, StringConstraints(min_length=1, max_length=200)] = Field(
        description="The calculation in words and numbers, e.g. '6.0 h x 23,000 INR/h = 138,000 INR'."
    )

    @model_validator(mode="after")
    def _consistent(self) -> CalculateDowntimeCostResult:
        if self.work_order_id is not None:
            if self.recorded_cost_inr is None or self.asset_tag is None:
                raise ValueError("a work-order result needs recorded_cost_inr and the work order's asset_tag")
        else:
            if self.recorded_cost_inr is not None:
                raise ValueError("recorded_cost_inr is only for work-order results")
            if self.downtime_hours <= 0:
                raise ValueError("downtime_hours must be more than 0 unless it comes from a work order")
        if (self.rate_source == "asset") != (self.asset_tag is not None):
            raise ValueError("rate_source is 'asset' exactly when asset_tag is set, otherwise 'class_default'")
        expected = downtime_cost_inr(self.downtime_hours, self.rate_inr_per_hour)
        if self.cost_inr != expected:
            raise ValueError(f"cost_inr must be downtime_hours x rate_inr_per_hour rounded to the nearest rupee ({expected})")
        return self


CALCULATE_DOWNTIME_COST = ToolSchema(
    name="calculate_downtime_cost",
    description=(
        "Calculate production downtime cost in INR using recorded work-order downtime or supplied "
        "downtime hours. Use an asset-specific hourly rate when the machine is known, or a "
        "criticality-class default rate when the machine is unknown. Do not use this tool for "
        "spare-part or labour costs, and do not estimate costs yourself."
    ),
    arguments=CalculateDowntimeCostArgs,
    result=CalculateDowntimeCostResult,
)


# --- find_spare_parts -----------------------------------------------------------------------

MAX_SPARE_PART_RESULTS = 50
DEFAULT_SPARE_PART_RESULTS = 20
SEARCH_CRITERIA = ("part_number", "asset_code", "description_contains")


class FindSparePartsArgs(_ToolModel):
    """Arguments for find_spare_parts. Give at least one of part_number, asset_code or
    description_contains; when several are given, a part must match all of them (AND)."""

    part_number: PartNumber | None = Field(
        default=None,
        description="Exact part number, e.g. VPW-P-00123. Matches that one part only.",
    )
    asset_code: AssetCodeValue | None = Field(
        default=None,
        description="Machine class the part fits, e.g. PUMP-CENT. Combined with other criteria using AND.",
    )
    description_contains: Annotated[str, StringConstraints(min_length=2, max_length=50, pattern=r"\S")] | None = Field(
        default=None,
        description=(
            "Word or phrase to find in the part description, 2 to 50 characters, case-insensitive, "
            "e.g. bearing or seal. Combined with other criteria using AND."
        ),
    )
    at_or_below_reorder_point_only: bool = Field(
        default=False,
        description=(
            "If true, return only parts whose units on hand are at or below their reorder point. "
            "A filter, not a search criterion on its own."
        ),
    )
    max_results: int = Field(
        default=DEFAULT_SPARE_PART_RESULTS,
        ge=1,
        le=MAX_SPARE_PART_RESULTS,
        description=f"Most parts to return, 1 to {MAX_SPARE_PART_RESULTS}. Default {DEFAULT_SPARE_PART_RESULTS}.",
    )

    @model_validator(mode="after")
    def _has_search_criterion(self) -> FindSparePartsArgs:
        if all(getattr(self, name) is None for name in SEARCH_CRITERIA):
            raise ValueError(
                "give at least one search criterion: part_number, asset_code or description_contains "
                "(at_or_below_reorder_point_only and max_results only narrow a search)"
            )
        return self


class SparePartItem(_ToolModel):
    """One spare part, its stock level and its supplier terms."""

    part_number: PartNumber = Field(description="The part number, e.g. VPW-P-00123.")
    description: Text = Field(description="What the part is.")
    asset_code: AssetCodeValue = Field(description="Machine class the part fits.")
    on_hand: NonNegativeInt = Field(description="Units in stock now.")
    reorder_point: NonNegativeInt = Field(description="Reorder when units on hand are at or below this number.")
    at_or_below_reorder_point: bool = Field(description="True when on_hand is at or below reorder_point.")
    unit_cost_inr: NonNegativeInt = Field(description="Cost of one unit in rupees (INR).")
    lead_time_days: NonNegativeInt = Field(description="Days the supplier needs to deliver.")
    supplier_tier: SupplierTier = Field(
        description="T1: manufacturer or authorised distributor; T2: approved alternate; T3: local or spot supplier."
    )
    criticality: Criticality = Field(description="Part criticality class, A (most critical) to C.")
    supplier_id: SupplierId = Field(description="The supplier that quotes this part, e.g. VPW-SUP-008.")
    min_order_quantity: int = Field(ge=1, description="Smallest quantity the supplier accepts in one order.")

    @model_validator(mode="after")
    def _reorder_flag(self) -> SparePartItem:
        if self.at_or_below_reorder_point != (self.on_hand <= self.reorder_point):
            raise ValueError("at_or_below_reorder_point must equal on_hand <= reorder_point")
        return self


class FindSparePartsResult(_ToolModel):
    """The parts that matched every given criterion."""

    # strict=False only lets a JSON list become this tuple; each part is still validated strictly.
    parts: tuple[SparePartItem, ...] = Field(
        strict=False, description="Matching parts, at most max_results of them. Empty when nothing matched."
    )
    total_matches: NonNegativeInt = Field(description="How many parts matched every criterion, before max_results was applied.")
    returned: int = Field(ge=0, le=MAX_SPARE_PART_RESULTS, description="How many parts are in parts.")
    truncated: bool = Field(description="True when more parts matched than were returned; narrow the search or raise max_results.")

    @model_validator(mode="after")
    def _counts(self) -> FindSparePartsResult:
        if self.returned != len(self.parts):
            raise ValueError("returned must equal the number of parts")
        if self.total_matches < self.returned:
            raise ValueError("total_matches cannot be less than returned")
        if self.truncated != (self.total_matches > self.returned):
            raise ValueError("truncated must be true exactly when total_matches is more than returned")
        numbers = [p.part_number for p in self.parts]
        if len(numbers) != len(set(numbers)):
            raise ValueError("each part may appear only once")
        return self


FIND_SPARE_PARTS = ToolSchema(
    name="find_spare_parts",
    description=(
        "Find spare parts in PlantGuard inventory by exact part number, asset class, or description. "
        "Multiple search criteria are combined using AND filtering. Optionally return only parts at "
        "or below their reorder point. Results include stock quantity, reorder point, unit cost, "
        "supplier lead time, supplier tier, and minimum order quantity. This is a read-only lookup; "
        "it does not order, reserve, or issue parts. Do not use for sensor readings, downtime costs "
        "or technician availability."
    ),
    arguments=FindSparePartsArgs,
    result=FindSparePartsResult,
)


# --- find_available_technicians -------------------------------------------------------------

# A certification is named after the permit type it covers: a technician holds certification X
# when the technicians column X_certified is true (Data Sourcing Guide, Appendix B.3).
Certification = PermitType
SHIFT_HOURS = 8  # every shift is 8 hours: A 06:00-14:00, B 14:00-22:00, C 22:00-06:00
SHIFT_START_TIMES = {"A": "06:00", "B": "14:00", "C": "22:00"}
MAX_TECHNICIAN_RESULTS = 40
DEFAULT_TECHNICIAN_RESULTS = 10
SCHEDULING_WINDOW = "scheduling_window"  # validation-context key: (first allowed date, last allowed date)


def scheduling_window(reference_date: date, calendar_first: date, calendar_last: date) -> dict[str, tuple[date, date]]:
    """Validation context for FindAvailableTechniciansArgs: dates from today (reference_date) or
    the calendar's first day, whichever is later, up to the calendar's last day.

    Usage: FindAvailableTechniciansArgs.model_validate(arguments, context=scheduling_window(...))
    """
    first = max(reference_date, calendar_first)
    if first > calendar_last:
        raise ValueError(f"the scheduling calendar ends on {calendar_last}, before {first}")
    return {SCHEDULING_WINDOW: (first, calendar_last)}


class FindAvailableTechniciansArgs(_ToolModel):
    """Arguments for find_available_technicians. Give the trade and the date of the job; the other
    arguments narrow the search."""

    trade: Trade = Field(description="Trade the job needs; matched against each technician's primary or secondary skill.")
    date: IsoDate = Field(
        description=(
            "Day of the job as YYYY-MM-DD. Must be today or later and within the scheduling calendar; "
            "if it is not, the error message gives the valid range."
        )
    )
    hours_needed: int = Field(
        default=1,
        ge=1,
        le=SHIFT_HOURS,
        description=f"Minimum free hours the technician needs on that day, 1 to {SHIFT_HOURS} (one shift). Default 1.",
    )
    shift: Shift | None = Field(
        default=None,
        description="Only technicians on this shift: A 06:00-14:00, B 14:00-22:00, C 22:00-06:00. Default: any shift.",
    )
    required_certification: Certification | None = Field(
        default=None,
        description="Only technicians holding the certification for this permit type, e.g. hot_work. Default: none needed.",
    )
    require_loto_authorised: bool = Field(
        default=False,
        description="If true, only technicians authorised to apply and remove lockout/tagout (LOTO) locks.",
    )
    max_results: int = Field(
        default=DEFAULT_TECHNICIAN_RESULTS,
        ge=1,
        le=MAX_TECHNICIAN_RESULTS,
        description=f"Most technicians to return, 1 to {MAX_TECHNICIAN_RESULTS}. Default {DEFAULT_TECHNICIAN_RESULTS}.",
    )

    @model_validator(mode="after")
    def _within_scheduling_window(self, info: ValidationInfo) -> FindAvailableTechniciansArgs:
        window = (info.context or {}).get(SCHEDULING_WINDOW)
        if window is None:  # no context: the window is checked by the caller (as M1's IntakeInput)
            return self
        first, last = window
        if not first <= self.date <= last:
            raise PydanticCustomError(
                "date_out_of_range",
                "date {date} is outside the scheduling calendar; choose a date from {first} to {last}",
                {"date": self.date.isoformat(), "first": first.isoformat(), "last": last.isoformat()},
            )
        return self


class AvailableTechnicianItem(_ToolModel):
    """One technician who can take the job, with that day's shift and free hours."""

    technician_id: TechnicianId = Field(description="Technician ID, e.g. VPW-T-013.")
    name: Text = Field(description="Technician's name.")
    matched_by: Literal["primary", "secondary"] = Field(
        description="Whether the trade matched the technician's primary or secondary skill."
    )
    skill_level: SkillLevel = Field(description="L1 trainee, L2 technician or L3 senior.")
    shift: Shift = Field(description="The technician's shift that day: A, B or C.")
    shift_start: LocalDateTime = Field(description="Shift start, local date-time YYYY-MM-DDTHH:MM.")
    shift_end: LocalDateTime = Field(description="Shift end, local date-time; the next day for shift C.")
    available_hours: int = Field(ge=1, le=SHIFT_HOURS, description="Hours still free that day.")
    booked_hours: int = Field(ge=0, le=SHIFT_HOURS, description="Hours already booked for scheduled work orders that day.")
    # strict=False only lets a JSON list become this tuple; each value is still checked.
    certifications: tuple[Certification, ...] = Field(
        strict=False, description="Permit types the technician is certified for, e.g. hot_work; empty if none."
    )
    loto_authorised: bool = Field(description="True if the technician may apply and remove lockout/tagout (LOTO) locks.")
    home_line: ProductionLine = Field(description="The production line the technician usually works on.")

    @model_validator(mode="after")
    def _consistent(self) -> AvailableTechnicianItem:
        if self.shift_start.strftime("%H:%M") != SHIFT_START_TIMES[self.shift]:
            raise ValueError(f"shift {self.shift} starts at {SHIFT_START_TIMES[self.shift]}")
        if self.shift_end - self.shift_start != timedelta(hours=SHIFT_HOURS):
            raise ValueError(f"a shift lasts {SHIFT_HOURS} hours from shift_start to shift_end")
        if self.booked_hours + self.available_hours != SHIFT_HOURS:
            raise ValueError(f"booked_hours + available_hours must equal the {SHIFT_HOURS}-hour shift")
        if len(set(self.certifications)) != len(self.certifications):
            raise ValueError("each certification may appear only once")
        return self


class FindAvailableTechniciansResult(_ToolModel):
    """Technicians who can take the job on the requested day."""

    date: IsoDate = Field(description="The day that was searched, YYYY-MM-DD.")
    # strict=False only lets a JSON list become this tuple; each match is still validated strictly.
    matches: tuple[AvailableTechnicianItem, ...] = Field(
        strict=False, description="Available technicians, at most max_results of them. Empty when nobody is available."
    )
    total_matches: NonNegativeInt = Field(description="How many technicians matched, before max_results was applied.")
    truncated: bool = Field(description="True when more technicians matched than were returned.")

    @model_validator(mode="after")
    def _consistent(self) -> FindAvailableTechniciansResult:
        returned = len(self.matches)
        if returned > MAX_TECHNICIAN_RESULTS:
            raise ValueError(f"at most {MAX_TECHNICIAN_RESULTS} matches can be returned")
        if self.total_matches < returned:
            raise ValueError("total_matches cannot be less than the number of matches")
        if self.truncated != (self.total_matches > returned):
            raise ValueError("truncated must be true exactly when total_matches is more than the number of matches")
        ids = [m.technician_id for m in self.matches]
        if len(ids) != len(set(ids)):
            raise ValueError("each technician may appear only once")
        if any(m.shift_start.date() != self.date for m in self.matches):
            raise ValueError("every match must be a shift that starts on the searched date")
        return self


FIND_AVAILABLE_TECHNICIANS = ToolSchema(
    name="find_available_technicians",
    description=(
        "Find technicians available for a job on a specified date. Match the required trade against "
        "primary or secondary skills, check shift and free hours, and filter by required "
        "certifications and LOTO authorisation when specified. Results are read-only availability "
        "information; this tool does not book, assign or dispatch technicians. Human approval is "
        "required before any dispatch. Do not use for sensor readings, downtime costs or "
        "spare-parts inventory. "
        'Use for questions such as "Who can do 4 hours of electrical work on 5 August?"'
    ),
    arguments=FindAvailableTechniciansArgs,
    result=FindAvailableTechniciansResult,
)


# --- request_human_review -------------------------------------------------------------------
# A simulated, idempotent hand-off to a person (rubric M2.C1). It records a request only: no
# booking, dispatch or maintenance action. Answer-key names from the intake dataset (such as the
# M1 label fields) are deliberately not used as field names here.

MAX_REVIEW_REASON_CHARS = 500
REVIEW_ID_PATTERN = r"^HR-[0-9A-F]{12}$"
ReviewReason = Annotated[str, StringConstraints(min_length=1, max_length=MAX_REVIEW_REASON_CHARS, pattern=r"\S")]


class RequestHumanReviewArgs(_ToolModel):
    """Arguments for request_human_review. Explain what the person must review or decide."""

    reason: ReviewReason = Field(
        description=(
            f"What a person must review or decide, and why, in 1 to {MAX_REVIEW_REASON_CHARS} characters, "
            "e.g. a recommended action that may be safety-critical or readings that contradict each other."
        )
    )
    asset_tag: AssetTag | None = Field(
        default=None, description="The machine the review is about, e.g. VPW-PUMP-CENT-02, if there is one."
    )


class RequestHumanReviewResult(_ToolModel):
    """The recorded review request. It waits for a person; nothing else has happened."""

    review_id: Annotated[str, StringConstraints(pattern=REVIEW_ID_PATTERN)] = Field(
        description="ID of the review request, e.g. HR-1A2B3C4D5E6F. The same request always gets the same ID."
    )
    status: Literal["pending"] = Field(description="pending: the request waits for a person; no action has been taken.")
    already_requested: bool = Field(
        description="True when an identical request already existed; it was not recorded a second time."
    )
    reason: ReviewReason = Field(description="The reason that was recorded.")
    asset_tag: AssetTag | None = Field(description="The machine the review is about; null if none was given.")


REQUEST_HUMAN_REVIEW = ToolSchema(
    name="request_human_review",
    description=(
        "Ask a person to review a situation the agent must not decide alone, for example a "
        "recommended action that may be safety-critical, readings that contradict each other or "
        "look physically impossible, or any request to dispatch a technician or act on a machine. "
        "Use when a human decision or sign-off is needed before anything is done. This only records "
        "a review request that waits for a person; it does not book, assign or dispatch "
        "technicians, order parts or perform any maintenance action. Repeating the same request "
        "returns the existing request instead of creating a new one. Do not use for looking up "
        "sensor readings, downtime costs, spare parts or technician availability."
    ),
    arguments=RequestHumanReviewArgs,
    result=RequestHumanReviewResult,
)
