# Vertical CNC Machining Centre (CNC-MILL) Equipment Manual and SOP

# STANDARD OPERATING PROCEDURE: VERTICAL CNC MACHINING CENTRE
**DOCUMENT ID:** VPW-SOP-ENG-CNC-042  
**ASSET CLASS:** CNC-MILL  
**PLANT:** Vindhya Precision Works  
**OWNER:** Engineering Lead, Maintenance Department  

---

## 1. PURPOSE AND SCOPE
This document establishes the mandatory operating limits, condition-monitoring thresholds, preventive maintenance intervals, fault remediation protocols, and parts inventory for all Vertical CNC Machining Centres assigned to asset class `CNC-MILL`. Compliance with this procedure is mandatory for all maintenance technicians, operators, and engineering personnel.

---

## 2. HEALTHY OPERATING RANGES AND CONDITION MONITORING
Healthy equipment within asset class `CNC-MILL` operates within the following baseline parameters during standard cutting cycles. The plant condition-monitoring system is pre-programmed with these exact limits.

*   **Vibration (Spindle Housing):** Healthy range is $1.2\text{--}4.0\text{ mm/s RMS}$.
    *   Warning Setpoint: $4.5\text{ mm/s RMS}$ (Generates Amber Alarm on SCADA; requires technician inspection within 24 operating hours).
    *   Trip Setpoint: $7.1\text{ mm/s RMS}$ (Initiates automated feedhold and spindle emergency stop).
*   **Surface Temperature (Spindle Bearing Housing & Drive Motor):** Healthy range is $38\text{--}66\ ^\circ\text{C}$.
    *   Warning Setpoint: $72\ ^\circ\text{C}$ (Generates Amber Alarm; check coolant flow and lubrication feed).
    *   Trip Setpoint: $86\ ^\circ\text{C}$ (Initiates thermal interlock trip; immediate machine shutdown).
*   **Process Pressure:** Asset class `CNC-MILL` does not feature monitored process pressure points. Pneumatic system supply pressure is regulated centrally and managed under auxiliary utility SOPs; no direct process pressure limit applies to this asset class.
*   **Current Draw (Spindle Drive, 400V 3-Phase):** Normal load range is $14\text{--}42\text{ A}$ depending on material removal rate. Overload trip threshold is set at $68\text{ A}$ sustained for $>3.2\text{ seconds}$.

---

## 3. RESPONSIBLE TRADES AND HAZARDOUS ENERGY ISOLATION
*   **Primary Maintenance Trade:** Mechanical.
*   **Supporting Trade:** Electrical (required for all drives, encoder calibrations, and interlock verifications).
*   **Hazardous Energy Sources Requiring Isolation:**
    1.  *Electrical:* 400V AC 3-phase supply via main panel breaker (Lockout/Tagout required).
    2.  *Pneumatic:* 0.65 MPa plant air drop via lockable ball valve with downstream dump port (Lockout/Tagout required).

---

## 4. PREVENTIVE MAINTENANCE SCHEDULE
The base preventive maintenance interval for asset class `CNC-MILL` is **500 running hours** ($\pm 12$ hours tolerance). Maintenance must be executed according to the following schedule:

*   **Every 500 Running Hours (Level 1):**
    *   Replace part number `VPW-P-00008` (Hour filter) on the hydraulic/lubrication rig.
    *   Inspect and clean part number `VPW-P-00051` (Still sensor) lens and mounting bracket.
    *   Verify torque on all spindle clamp bolts and tool changer arm fasteners.
    *   Grease X, Y, and Z-axis ballscrews with specified lithium complex grease.
*   **Every 1,000 Running Hours (Level 2 - Includes Level 1):**
    *   Replace part number `VPW-P-00076` (Training filter) on the coolant clarification circuit.
    *   Inspect part number `VPW-P-00054` (Investment bearing) assembly for axial play using a dial indicator (reject if play $>0.015\text{ mm}$).
    *   Check and purge part number `VPW-P-00021` (Drug valve) pneumatic solenoid block for moisture contamination.
*   **Every 2,500 Running Hours (Level 3 - Overhaul Window):**
    *   Replace part number `VPW-P-00006` (Remain seal) on the main spindle pneumatic rotary union.
    *   Inspect and service part number `VPW-P-00067` (Report coupling) between servomotor and ballscrew.
    *   Replace part number `VPW-P-00079` (Dark sensor) safety enclosure interlock unit.

---

## 5. FAULT-CODE TROUBLESHOOTING TABLE
The following table details named fault conditions, their probable root causes, and mandatory corrective actions for asset class `CNC-MILL`.

| Fault Identifier & Name | Probable Cause | Corrective Action |
| :--- | :--- | :--- |
| **ERR-CNC-101: Spindle Over-Temp** | Insufficient chiller flow rate or thermal paste degradation at bearing housing. | Verify coolant flow meter reading; clean chiller heat exchanger fins; if temperature persists above $86\ ^\circ\text{C}$, replace spindle cartridge. |
| **ERR-CNC-102: Excessive Vibration** | Unbalanced toolholder, worn spindle bearing, or loose motor mounting bolts. | Perform dynamic tool balance check; inspect bearing condition via RMS trend; torque motor mounting bolts to spec ($120\text{ Nm}$). |
| **ERR-CNC-103: Axis Servo Fault** | Ballscrew binding, lubrication failure to linear guideways, or encoder cable interference. | Inspect guideway lubrication delivery; check ballscrew alignment; inspect encoder wiring shield grounding. |
| **ERR-CNC-104: Tool Change Fail** | Misalignment of tool magazine arm, low pneumatic pressure, or faulty proximity sensor. | Reset mechanical arm to home position; verify line pressure is $\ge 0.6\text{ MPa}$; replace part number `VPW-P-00051` (Still sensor) if unactivated. |
| **ERR-CNC-105: Lube Pressure Drop** | Blocked progressive distributor block or exhausted reservoir. | Top up lube reservoir; clear blocked metering valves; replace part number `VPW-P-00008` (Hour filter) if differential pressure switch trips. |
| **ERR-CNC-106: Safety Interlock Trip** | Faulty door switch, bypassed safety circuit, or failed optical curtain. | Inspect safety circuit continuity; realign door actuator dog; replace part number `VPW-P-00079` (Dark sensor) if optical path is degraded. |

---

## 6. TORQUE SPECIFICATIONS
Technicians must use calibrated torque wrenches for all assembly work on asset class `CNC-MILL`.
*   Spindle Arbor Drawbar Retention Studs: $85\text{ Nm}$ ($\pm 3\text{ Nm}$)
*   Axis Servomotor Coupling Clamp Bolts (part number `VPW-P-00067` interface): $42\text{ Nm}$ ($\pm 2\text{ Nm}$)
*   Linear Guideway Rail Mounting Cap Screws (M12 Property Class 12.9): $115\text{ Nm}$ ($\pm 5\text{ Nm}$)
*   Tool Magazine Drum Retaining Nut: $65\text{ Nm}$ ($\pm 2\text{ Nm}$)

---

## 7. CONSUMABLE AND SPARE PARTS LIST
Only exact part numbers recorded in the Vindhya Precision Works inventory system for asset class `CNC-MILL` shall be installed. No substitutions are permitted.

*   `VPW-P-00006` – Remain seal
*   `VPW-P-00008` – Hour filter
*   `VPW-P-00021` – Drug valve
*   `VPW-P-00051` – Still sensor
*   `VPW-P-00054` – Investment bearing
*   `VPW-P-00067` – Report coupling
*   `VPW-P-00076` – Training filter
*   `VPW-P-00079` – Dark sensor

---

## 8. SAFETY-CRITICAL CORRECTIVE ACTIONS (LOCKOUT & PERMIT MANDATE)
The following maintenance and corrective actions involve high-risk energy states or structural safety systems. They are explicitly designated as **safety-critical** and require a physical Lockout/Tagout (LOTO) of both electrical and pneumatic energy sources, accompanied by an approved Maintenance Work Permit issued by the Shift Engineering Supervisor before work commences:

1.  Replacement or alignment of the main spindle cartridge and part number `VPW-P-00054` (Investment bearing).
2.  Disassembly, repair, or replacement of the automatic tool changer mechanical arm and cam box.
3.  Servicing or replacement of part number `VPW-P-00067` (Report coupling) on high-torque axis servomotors.
4.  Intervention within the machine enclosure safety circuit, including replacement or adjustment of part number `VPW-P-00079` (Dark sensor) safety interlock devices.
5.  Any welding, flame cutting, or structural rigging performed within the machining envelope of the `CNC-MILL` asset.
