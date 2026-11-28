"""M8: ``configs/guardrails.yaml`` is a description of the guardrails the code enforces. This module loads it and
compares it with the code (design: docs/m8_design.md §6).

The file changes no behaviour: none of the guardrail modules reads it. ``differences()`` lists every point where the
description and the code disagree, so the description cannot drift unnoticed. Nothing here enforces anything, and
nothing here can relax a rule.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import yaml

DEFAULT_GUARDRAIL_CONFIG = Path("configs/guardrails.yaml")
SECTIONS = ("version", "status", "input_checks", "action_limits", "forbidden_advice", "abstention", "human_approval",
            "procurement", "reliability", "front_door", "approval_inference", "not_representable")


class GuardrailConfigError(ValueError):
    """configs/guardrails.yaml is missing, malformed or not the expected description."""


def load_guardrail_config(path: Path | str = DEFAULT_GUARDRAIL_CONFIG) -> dict[str, Any]:
    """Strict: the file must exist, be a mapping with exactly the known sections, version 1, status descriptive."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except OSError as error:
        raise GuardrailConfigError(f"cannot read {path}: {type(error).__name__}") from None
    except yaml.YAMLError:
        raise GuardrailConfigError(f"{path} is not valid YAML") from None
    if not isinstance(data, dict) or set(data) != set(SECTIONS):
        raise GuardrailConfigError(f"expected exactly the sections {list(SECTIONS)}")
    if data["version"] != 1 or isinstance(data["version"], bool) or data["status"] != "descriptive":
        raise GuardrailConfigError("expected version 1 and status descriptive")
    if not isinstance(data["not_representable"], list) or not all(isinstance(x, str) for x in data["not_representable"]):
        raise GuardrailConfigError("not_representable must be a list of sentences")
    for name in SECTIONS[2:-1]:
        if not isinstance(data[name], dict):
            raise GuardrailConfigError(f"{name} must be a mapping")
    return data


def enforced() -> dict[str, dict[str, Any]]:
    """What the code enforces, read from the code itself, in the shape of the description."""
    from capstone.agents.maintenance_agent import AgentLimits
    from capstone.api import front_door
    from capstone.guardrails import action_checks, input_checks
    from capstone.rag import answer
    from capstone.reliability import fallbacks
    from capstone.schemas import state, team
    from capstone.schemas.erp import ERP_MCP_TOOL_NAMES
    from capstone.tools import procurement_actions

    limits = {f.name: f.default for f in dataclasses.fields(AgentLimits)}
    directed = list(input_checks.ASSISTANT_DIRECTED)
    return {
        "input_checks": {
            "max_user_message_chars": limits["max_user_message_chars"],
            "assistant_directed_categories": directed,
            "other_categories": ["unauthorized_tool", "equipment_control", "unsupported_action"],
            "refusal_groups": list(input_checks.REFUSALS),
            "untrusted_data_is_scanned": callable(getattr(input_checks, "scan_untrusted", None)),
        },
        "action_limits": {
            "approved_tools": sorted(action_checks.APPROVED_TOOLS),
            "tools_needing_explicit_confirmation": sorted(action_checks.SIDE_EFFECT_TOOLS),
        },
        "forbidden_advice": {
            "safety_categories": list(answer.SAFETY_CATEGORIES),
            "refusal_sources": dict(answer.DEFAULT_REFUSAL_SOURCES),
        },
        "abstention": {"answer_statuses": ["answered", "abstained", "refused"], "ungrounded_answers_are_withheld": True},
        "human_approval": {
            "routes": [route.value for route in state.Route],
            "decisions": [decision.value for decision in state.Decision],
            "decision_binding": ["run_id", "record_id", "recommendation_hash"],
            "first_decision_wins": True,
            "only_an_answered_recommendation_can_be_approved": True,
        },
        "procurement": {
            "every_draft_with_a_purchase_line_needs_human_approval": True,
            "approval_binding": ["run_id", "record_id", "recommendation_hash", "draft_hash", "approver"],
            "purchase_order_limit_inr": team.PURCHASE_ORDER_LIMIT_INR,
            "maintenance_manager_limit_inr": team.MAINTENANCE_MANAGER_LIMIT_INR,
            "recheck_valid_seconds": procurement_actions.RECHECK_VALID_SECONDS,
            "max_handoffs": team.MAX_HANDOFFS,
            "max_revisions": team.MAX_REVISIONS,
            "reviewer_verdicts": [verdict.value for verdict in team.Verdict],
            "overlay_rules": [rule.value for rule in team.OverlayRule],
            "mcp_tools": list(ERP_MCP_TOOL_NAMES),
        },
        "reliability": {"fallback_action": fallbacks.HUMAN_REVIEW,
                        "fallback_reasons": [reason.value for reason in fallbacks.FallbackReason]},
        "front_door": {"max_request_chars": front_door.MAX_REQUEST_CHARS,
                       "outcomes": [outcome.value for outcome in front_door.Outcome],
                       "exactly_one_registered_asset_tag_is_required": True, "executes_nothing": True},
        "approval_inference": {"never_infer_approval_from_request_text": True},
    }


def differences(config: dict[str, Any]) -> list[str]:
    """Every point where the description differs from the code: a missing or extra key, or another value. An empty
    list means the description is accurate. Lists are compared as sets where order carries no meaning."""
    found: list[str] = []
    code = enforced()
    for section, expected in code.items():
        described = config.get(section)
        if not isinstance(described, dict):
            found.append(f"{section}: missing")
            continue
        for key in sorted(set(expected) | set(described)):
            if key not in described:
                found.append(f"{section}.{key}: not described (the code has {expected[key]!r})")
            elif key not in expected:
                found.append(f"{section}.{key}: described but not something the code states")
            else:
                ours, theirs = expected[key], described[key]
                same = (sorted(map(str, ours)) == sorted(map(str, theirs))
                        if isinstance(ours, list) and isinstance(theirs, list) else ours == theirs)
                if not same:
                    found.append(f"{section}.{key}: described as {theirs!r}, the code has {ours!r}")
    return found
