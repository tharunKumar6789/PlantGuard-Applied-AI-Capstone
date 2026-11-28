"""Argument grounding for proposed tool calls (M2 Phase 5): is each value stated by the user?

Schema validation proves a value has the right *form*; it cannot tell a value the user gave from
one the model invented (live finding: "What would downtime on VPW-PUMP-CENT-02 cost?" produced
downtime_hours=1). This module checks every argument the model supplied against the evidence:
the text of the user's own messages only. System prompts, tool descriptions, examples and the
model's own words are never evidence.

Each argument field has a typed check (identifier, hour quantity, count, date, enumerated value,
search words or free text). A value equal to the field's default is treated as omitted and needs
no evidence, because the tool would use it anyway. A field without a check, or any value the
check cannot confirm, is unsupported: when in doubt, reject. Nothing is filled in or corrected.

Used by capstone.llm.tool_calling after schema validation; it never executes a tool.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from datetime import date, timedelta
from enum import Enum
from typing import Any

from pydantic import BaseModel

# --- evidence ---------------------------------------------------------------------------------

_ID_SPAN = re.compile(r"\bvpw(?:[-_][a-z0-9]+)+", re.IGNORECASE)  # VPW-... identifiers in running text
_ID_TOKEN = re.compile(r"[a-z]+|\d+")
_WORD = re.compile(r"[a-z]+")

NUMBER_WORDS = {
    word: value
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
        "fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
} | {"thirty": 30, "forty": 40, "fifty": 50}
_NUM = r"(\d+(?:\.\d+)?|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + r")"


def _number(text: str) -> float:
    return float(text) if text[0].isdigit() else float(NUMBER_WORDS[text])


class Evidence:
    """The user's words, prepared once per decision. `today` resolves relative dates."""

    def __init__(self, text: str, today: date) -> None:
        self.text = text
        self.today = today
        self.lower = text.lower()
        self.id_tokens = _ID_TOKEN.findall(self.lower)  # identifiers: letters and digit runs
        self.words = _WORD.findall(self.lower)  # ordered words, identifiers included
        self.plain = _ID_SPAN.sub(" ", self.lower)  # quantities: digits inside identifiers do not count
        self.numbers = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", self.lower)} | {
            float(NUMBER_WORDS[w]) for w in self.words if w in NUMBER_WORDS
        }

    @classmethod
    def from_messages(cls, messages: Iterable[Mapping[str, Any]], today: date) -> Evidence:
        """Only messages with role "user"; system, assistant and tool messages are not evidence."""
        return cls("\n".join(_content_text(m.get("content")) for m in messages if m.get("role") == "user"), today)


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # OpenAI-style content parts
        return " ".join(p.get("text", "") for p in content if isinstance(p, Mapping) and p.get("type") == "text")
    return ""


# --- matching helpers -------------------------------------------------------------------------


def _stem(word: str) -> str:
    for suffix, replacement in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", ""), ("ly", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)] + replacement
    return word


def word_match(word: str, user_word: str) -> bool:
    """Same word up to a short inflection: bearing/bearings, vibration/vibrations, seal/sealing."""
    for a, b in ((word, user_word), (_stem(word), _stem(user_word))):
        short, long_ = sorted((a, b), key=len)
        if a == b or (len(short) >= 4 and long_.startswith(short) and len(long_) - len(short) <= 3):
            return True
    return False


def _token_equal(value_token: str, user_token: str) -> bool:
    if value_token.isdigit():
        return user_token.isdigit() and int(value_token) == int(user_token)  # 02 == 2, 00042 == 42
    return value_token == user_token


def _find_sequence(tokens: list[str], parts: list[str]) -> list[int]:
    """Start positions where `parts` appear as consecutive tokens."""
    n = len(parts)
    return [i for i in range(len(tokens) - n + 1) if all(_token_equal(p, t) for p, t in zip(parts, tokens[i : i + n]))]


def _has_identifier(value: str, ev: Evidence) -> bool:
    """The whole identifier is written by the user; case, separators and leading zeros may differ
    (vpw pump cent 2 == VPW-PUMP-CENT-02). Partial identifiers (PUMP-CENT-02, Pump 02) are not enough."""
    return bool(_find_sequence(ev.id_tokens, _ID_TOKEN.findall(value.lower())))


# --- typed checks: each returns None when supported, otherwise a short reason -----------------

Check = Callable[[Any, Evidence], str | None]
NOT_STATED = "not stated by the user"


def check_identifier(value: str, ev: Evidence) -> str | None:
    return None if _has_identifier(value, ev) else NOT_STATED


_HOUR_UNITS = {"h": 1, "hr": 1, "hrs": 1, "hour": 1, "hours": 1, "day": 24, "days": 24, "week": 168, "weeks": 168,
               "min": 1 / 60, "mins": 1 / 60, "minute": 1 / 60, "minutes": 1 / 60}
_QUANTITY = re.compile(
    r"\b(?:(an?)|" + _NUM + r")\s*-?\s*(" + "|".join(sorted(_HOUR_UNITS, key=len, reverse=True)) + r")\b"
)


def stated_hours(ev: Evidence) -> set[float]:
    """Durations the user wrote with a time unit: 6 hours, 6h, 1.5 hrs, two days, 90 minutes, an hour."""
    found = {(1.0 if article else _number(num)) * _HOUR_UNITS[unit] for article, num, unit in _QUANTITY.findall(ev.plain)}
    if re.search(r"\bhalf (?:an? )?hour\b", ev.plain):
        found.add(0.5)
    return found


def check_hours(value: float, ev: Evidence) -> str | None:
    return None if any(abs(value - h) < 1e-9 for h in stated_hours(ev)) else NOT_STATED + " as a duration"


_COUNT = re.compile(
    r"\b(?:top|first|up to|at most|no more than|max(?:imum)?|limit(?: to| of)?)\s+" + _NUM + r"\b"
    r"|\b" + _NUM + r"\s+(?:results?|parts?|technicians?|items?|options?|names?|people|candidates?|records?)\b"
)


def check_count(value: int, ev: Evidence) -> str | None:
    counts = {_number(a or b) for a, b in _COUNT.findall(ev.plain)}
    return None if float(value) in counts else NOT_STATED + " as a number of results"


def _letter_after(keywords: str, ev: Evidence) -> set[str]:
    """A, B or C written next to a keyword: "criticality B", "class: b", "B-class" (capital letter only)."""
    after = re.findall(r"\b(?:" + keywords + r")\s*(?:class|level|rating|of)?\s*[:=\-]?\s*([abc])\b", ev.lower)
    before = re.findall(r"\b([ABC])\s*-?\s*(?i:" + keywords + r")\b", ev.text)
    return {letter.upper() for letter in after} | set(before)


def check_criticality(value: str, ev: Evidence) -> str | None:
    return None if value in _letter_after("criticality|critical|class|category", ev) else NOT_STATED


_NAMED_SHIFTS = {"A": r"\bmorning shift\b", "B": r"\b(?:afternoon|evening) shift\b", "C": r"\bnight shift\b"}


def check_shift(value: str, ev: Evidence) -> str | None:
    if value in _letter_after("shift", ev) or re.search(_NAMED_SHIFTS[value], ev.lower):
        return None
    return NOT_STATED


# Words that name each trade (the trades are the scheduling calendar's own enumeration).
TRADE_STEMS = {
    "Mechanical": ("mechanic",),
    "Electrical": ("electric",),
    "Instrumentation": ("instrument",),
    "Hydraulics": ("hydraulic",),
    "Robotics": ("robot",),
}


def check_trade(value: str, ev: Evidence) -> str | None:
    stems = TRADE_STEMS.get(value, ())
    return None if any(w.startswith(stem) for w in ev.words for stem in stems) else NOT_STATED


def check_phrase(value: str, ev: Evidence) -> str | None:
    """An enumerated phrase such as work_at_height: its words in order (working at heights)."""
    parts = value.lower().split("_")
    for i in range(len(ev.words) - len(parts) + 1):
        if all(word_match(p, w) for p, w in zip(parts, ev.words[i : i + len(parts)])):
            return None
    return NOT_STATED


def check_asset_code(value: str, ev: Evidence) -> str | None:
    """PUMP-CENT is supported by "PUMP-CENT", by a full asset tag of that class (VPW-PUMP-CENT-02),
    or when every part abbreviates a word the user wrote ("centrifugal pump"). "pump" alone is not enough."""
    parts = _ID_TOKEN.findall(value.lower())
    if _find_sequence(ev.id_tokens, parts):
        return None
    for i in _find_sequence(ev.id_tokens, ["vpw", *parts]):
        following = i + 1 + len(parts)
        if following < len(ev.id_tokens) and ev.id_tokens[following].isdigit():
            return None
    if all(any(len(p) >= 3 and w.startswith(p) for w in ev.words) for p in parts):
        return None
    return NOT_STATED


def check_search_words(value: str, ev: Evidence) -> str | None:
    missing = [t for t in _ID_TOKEN.findall(value.lower())
               if not (any(_token_equal(t, u) for u in ev.id_tokens) if t.isdigit() else any(word_match(t, w) for w in ev.words))]
    return None if not missing else "words not used by the user: " + ", ".join(missing)


MONTHS = {m: i for i, m in enumerate(
    "january february march april may june july august september october november december".split(), start=1)}
MONTHS |= {m[:3]: i for m, i in list(MONTHS.items())} | {"sept": 9}
_MONTH = r"(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\.?"
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
WEEKDAYS = "monday tuesday wednesday thursday friday saturday sunday".split()


def stated_dates(ev: Evidence) -> set[date]:
    """Dates the user wrote: 2026-08-05, 5 August, August 5th, today, tomorrow, the day after
    tomorrow, in 3 days, (this/next) Monday. Day/month without a year uses today's year."""
    text, today, found = ev.lower, ev.today, set()

    def add(year: int, month: int, day: int) -> None:
        try:
            found.add(date(year, month, day))
        except ValueError:
            pass

    for y, m, d in re.findall(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", text):
        add(int(y), int(m), int(d))
    for d, m, y in re.findall(r"\b" + _DAY + r"\s+(?:of\s+)?" + _MONTH + r"(?:,?\s+(\d{4}))?\b", text):
        add(int(y or today.year), MONTHS[m], int(d))
    for m, d, y in re.findall(r"\b" + _MONTH + r"\s+" + _DAY + r"(?:,?\s+(\d{4}))?\b", text):
        add(int(y or today.year), MONTHS[m], int(d))
    if re.search(r"\bday after tomorrow\b", text):
        found.add(today + timedelta(days=2))
        text = re.sub(r"\bday after tomorrow\b", " ", text)
    if re.search(r"\btomorrow\b", text):
        found.add(today + timedelta(days=1))
    if re.search(r"\btoday\b", text):
        found.add(today)
    for n in re.findall(r"\bin\s+" + _NUM + r"\s+days?\b", text):
        found.add(today + timedelta(days=int(_number(n))))
    for prefix, name in re.findall(r"\b(next\s+|this\s+|coming\s+)?(" + "|".join(WEEKDAYS) + r")\b", text):
        delta = (WEEKDAYS.index(name) - today.weekday()) % 7
        if prefix.strip() == "next":  # "next Monday" is read either way; both are the user's wording
            found |= {today + timedelta(days=delta or 7), today + timedelta(days=delta + 7)}
        else:
            found.add(today + timedelta(days=delta))
    return found


def check_date(value: date, ev: Evidence) -> str | None:
    return None if value in stated_dates(ev) else NOT_STATED


def check_loto(value: bool, ev: Evidence) -> str | None:
    return None if re.search(r"\bloto\b|\block[\s-]?out\b|\btag[\s-]?out\b", ev.lower) else NOT_STATED


def check_reorder(value: bool, ev: Evidence) -> str | None:
    pattern = r"\bre[\s-]?order|\blow (?:on )?stock\b|\brunning low\b|\bstock is low\b"
    return None if re.search(pattern, ev.lower) else NOT_STATED


# Free text: a review reason may be worded by the model, but every identifier, number and content
# word in it must come from the user. Only these neutral words of a review request are exempt.
NEUTRAL_WORDS = frozenset(
    """review reviews reviewed reviewing supervisor supervisors manager engineer request requests requested
    require requires required need needs needed please check assess assessment decide decision approve
    approval confirm confirmation human person someone user operator report reported reports asked asks
    regarding concern concerns issue issues problem possible potential machine asset equipment""".split()
)
STOP_WORDS = frozenset(
    """the and for with that this its are was were has have had been being from into than then there their
    they them what which who whom will would should could can may might must not but all any some our your
    you his her she him out off over under very also just only such each more most other own same too does
    did doing done how why when where while about whether per via because due yes""".split()
)


def check_free_text(value: str, ev: Evidence) -> str | None:
    problems = []
    ids = [m.group(0) for m in _ID_SPAN.finditer(value)]
    problems += [i for i in ids if not _has_identifier(i, ev)]
    rest = _ID_SPAN.sub(" ", value.lower())
    problems += [n for n in re.findall(r"\d+(?:\.\d+)?", rest) if float(n) not in ev.numbers]
    for word in _WORD.findall(rest):
        if len(word) < 3 or word in STOP_WORDS or word in NEUTRAL_WORDS:
            continue
        if not any(word_match(word, w) for w in ev.words):
            problems.append(word)
    unique = list(dict.fromkeys(problems))
    return None if not unique else "adds words the user did not use: " + ", ".join(unique[:8])


# --- per-field checks for the five tools ------------------------------------------------------

FIELD_CHECKS: Mapping[str, Check] = {
    "asset_tag": check_identifier,
    "work_order_id": check_identifier,
    "part_number": check_identifier,
    "downtime_hours": check_hours,
    "hours": check_hours,
    "hours_needed": check_hours,
    "max_results": check_count,
    "criticality": check_criticality,
    "shift": check_shift,
    "trade": check_trade,
    "date": check_date,
    "required_certification": check_phrase,
    "asset_code": check_asset_code,
    "description_contains": check_search_words,
    "reason": check_free_text,
    "require_loto_authorised": check_loto,
    "at_or_below_reorder_point_only": check_reorder,
}


def _plain(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def unsupported_arguments(validated: BaseModel, supplied: Iterable[str], ev: Evidence) -> list[str]:
    """Problems for the supplied arguments the user's words do not support; [] when all are grounded.

    `validated` is the schema-validated argument model; `supplied` the argument names the model gave.
    """
    return list(ungrounded_fields(validated, supplied, ev).values())


def ungrounded_fields(validated: BaseModel, supplied: Iterable[str], ev: Evidence) -> dict[str, str]:
    """The same check, keyed by argument name (used to ask the user for exactly those values)."""
    fields = type(validated).model_fields
    problems: dict[str, str] = {}
    for name in supplied:
        field = fields.get(name)
        if field is None:
            problems[name] = f"{name}: unknown argument"
            continue
        value = getattr(validated, name)
        if not field.is_required() and value == field.default:
            continue  # the same as leaving it out: the tool's default applies
        check = FIELD_CHECKS.get(name)
        shown = _plain(value)
        shown = f"{shown[:60]!r}" if isinstance(shown, str) else shown
        if check is None:
            problems[name] = f"{name}={shown}: cannot be checked against the user's request"
            continue
        detail = check(value.value if isinstance(value, Enum) else value, ev)
        if detail is not None:
            problems[name] = f"{name}={shown}: {detail}"
    return problems
