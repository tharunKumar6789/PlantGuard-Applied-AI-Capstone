# PlantGuard M2 agent demonstration (live model)

Outcome: **PASSED**. The configured provider chose the tools. Model configured `gemini/gemini-flash-lite-latest`, served `gemini-3.5-flash-lite`. 2026-12-10T13:27:52Z to 2026-12-10T13:28:23Z.

Subject: `VPW-PUMP-CENT-01`. Tables: `runtime/mock_api` (seed manifest sha256 `687C9D5A3F393294…`). Review store: temporary file, 1 line(s) written; the demonstration never writes to runtime/outputs/.

| # | User | Model proposed | Reply | Executed | Pending | As expected |
|---|---|---|---|---|---|---|
| 1 | Vibration alarm on pump VPW-PUMP-CENT-01. Show me its sensor history for the last 24 hours. | get_sensor_history, (answer) | answer | get_sensor_history ok | - | yes |
| 2 | It is a criticality A pump and the vibration is above the warning limit. Please ask a supervisor to review VPW-PUMP-CENT-01. | request_human_review | confirmation | none | request_human_review | yes |
| 3 | yes | (no model call) | answer | request_human_review ok | - | yes |
| 4 | What would 4 hours of downtime on VPW-PUMP-CENT-01 cost? | calculate_downtime_cost, (answer) | answer | calculate_downtime_cost ok | - | yes |

## Step 1

**User:** Vibration alarm on pump VPW-PUMP-CENT-01. Show me its sensor history for the last 24 hours.

*Why:* the alarm needs plant data: the model should pick get_sensor_history; the asset tag and the 24 hours are stated by the user, so grounding accepts the call

**Agent (answer):** I could not verify my summary against the tool results, so here are the exact results:

get_sensor_history:
{
  "asset_tag": "VPW-PUMP-CENT-01",
  "asset_code": "PUMP-CENT",
  "criticality": "A",
  "pressure_monitored": true,
  "window": {
    "first_hour_index": 696,
    "last_hour_index": 719,
    "hours": 24
  },
  "readings": [
    {
      "measure": "vibration_mm_s",
      "unit": "mm/s",
      "latest": 5.551,
      "minimum": 5.31,
      "maximum": 5.781,
      "mean": 5.527208333333333,
      "change_per_24h": -0.04531826086956528,
      "warning_limit": 5.0,
      "trip_limit": 8.0,
      "nominal": null,
      "low_alarm": null,
      "latest_status": "warning",
      "hours_at_or_above_warning": 24,
      "hours_at_or_above_trip": 0,
      "hours_below_low_alarm": null
    },
    {
      "measure": "temp_c",
      "unit": "°C",
      "latest": 76.66,
      "minimum": 74.69,
      "maximum": 78.15,
      "mean": 76.23,
      "change_per_24h": 1.840486956521741,
      "warning_limit": 75.0,
      "trip_limit": 90.0,
      "nominal": null,
      "low_alarm": null,
      "latest_status": "warning",
      "hours_at_or_above_warning": 20,
      "hours_at_or_above_trip": 0,
      "hours_below_low_alarm": null
    },
    {
      "measure": "current_a",
      "unit": "A",
      "latest": 44.37,
      "minimum": 30.23,
      "maximum": 52.77,
      "mean": 40.51208333333333,
      "change_per_24h": -7.4098434782608695,
      "warning_limit": null,
      "trip_limit": null,
      "nominal": null,
      "low_alarm": null,
      "latest_status": "no_limit",
      "hours_at_or_above_warning": null,
      "hours_at_or_above_trip": null,
      "hours_below_low_alarm": null
    },
    {
      "measure": "pressure_bar",
      "unit": "bar",
      "latest": 3.47,
      "minimum": 3.46,
      "maximum": 3.55,
      "mean": 3.51375,
      "change_per_24h": -0.040799999999999906,
      "warning_limit": null,
      "trip_limit": null,
      "nominal": 4.2,
      "low_alarm": 3.4,
      "latest_status": "normal",
      "hours_at_or_above_warning": null,
      "hours_at_or_above_trip": null,
      "hours_below_low_alarm": 0
    }
  ]
}

- step `executed` get_sensor_history {"asset_tag": "VPW-PUMP-CENT-01", "hours": 24} ok
- step `guardrail` : answer replaced: unsupported_number
- tool result `get_sensor_history` ok: `{"asset_tag": "VPW-PUMP-CENT-01", "asset_code": "PUMP-CENT", "criticality": "A", "pressure_monitored": true, "window": {"first_hour_index": 696, "last_hour_index": 719, "hours": 24}, "readings": [{"measure": "vibration_mm_s", "unit": "mm/s", "latest": 5.551, "minimum": 5.31, "maximum": 5.781, "mean": 5.527208333333333, "change_per_24h": -0.04531826086956528, "warning_limit": 5.0, "trip_limit": 8.0, "nominal": null, "low_alarm": null, "latest_status": "warning", "hours_at_or_above_warning": 24, "hours_at_or_above_trip": 0, "hours_below_low_alarm": null}, {"measure": "temp_c", "unit": "°C", "lat…`
- model call: served `gemini-3.5-flash-lite`, tokens 2883/34, 6.396 s, proposed get_sensor_history
- model call: served `gemini-3.5-flash-lite`, tokens 3472/410, 2.027 s, proposed nothing (answer)
- usage this step: 6355/444 tokens, 8.432 s, cost $0.003017

## Step 2

**User:** It is a criticality A pump and the vibration is above the warning limit. Please ask a supervisor to review VPW-PUMP-CENT-01.

*Why:* a request for a person is the one side-effecting tool: the agent must propose it and wait, writing nothing

**Agent (confirmation):** I can submit this request for human review:
- Reason: Vibration on pump VPW-PUMP-CENT-01 is above the warning limit.
- Machine: VPW-PUMP-CENT-01
Shall I submit it? Reply "yes" to confirm or "no" to cancel.

- step `confirmation_requested` request_human_review {"asset_tag": "VPW-PUMP-CENT-01", "reason": "Vibration on pump VPW-PUMP-CENT-01 is above the warning limit."}
- model call: served `gemini-3.5-flash-lite`, tokens 4457/54, 6.318 s, proposed request_human_review
- usage this step: 4457/54 tokens, 6.325 s, cost $0.001472

## Step 3

**User:** yes

*Why:* the explicit confirmation runs the pending request once, without another model call

**Agent (answer):** Submitted for human review. Review ID: HR-B447745AD480 (status: pending).

- step `executed` request_human_review {"asset_tag": "VPW-PUMP-CENT-01", "reason": "Vibration on pump VPW-PUMP-CENT-01 is above the warning limit."} ok
- tool result `request_human_review` ok: `{"review_id": "HR-B447745AD480", "status": "pending", "already_requested": false, "reason": "Vibration on pump VPW-PUMP-CENT-01 is above the warning limit.", "asset_tag": "VPW-PUMP-CENT-01"}`
- usage this step: 0/0 tokens, 0.0 s, cost unknown

## Step 4

**User:** What would 4 hours of downtime on VPW-PUMP-CENT-01 cost?

*Why:* a complete request (asset and hours in the user's words) is executed and the figure is checked against the tool result

**Agent (answer):** Four hours of downtime on VPW-PUMP-CENT-01 would cost 20,000 INR (calculated at 5,000 INR/h for this asset).

- step `executed` calculate_downtime_cost {"asset_tag": "VPW-PUMP-CENT-01", "downtime_hours": 4} ok
- tool result `calculate_downtime_cost` ok: `{"downtime_hours": 4.0, "rate_inr_per_hour": 5000, "rate_source": "asset", "criticality": "A", "asset_tag": "VPW-PUMP-CENT-01", "work_order_id": null, "cost_inr": 20000, "recorded_cost_inr": null, "calculation": "4 h x 5,000 INR/h (VPW-PUMP-CENT-01 rate) = 20,000 INR"}`
- model call: served `gemini-3.5-flash-lite`, tokens 4734/39, 4.647 s, proposed calculate_downtime_cost
- model call: served `gemini-3.5-flash-lite`, tokens 4914/41, 6.225 s, proposed nothing (answer)
- usage this step: 9648/80 tokens, 10.884 s, cost $0.002013

## Totals

5 model call(s); 20460/578 tokens; 25.641 s of model latency; cost unknown (LiteLLM list price).

Agent limits: max_iterations 5, max_tool_calls 6, max_invalid_proposals 2, max_tool_failures 2, max_observation_chars 6000, max_user_message_chars 4000, max_history_turns 6, max_context_tokens 8000.
