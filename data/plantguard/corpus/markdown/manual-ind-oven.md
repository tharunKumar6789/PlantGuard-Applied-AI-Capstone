# Continuous Curing Oven (IND-OVEN) Equipment Manual and SOP

**VINDHYA PRECISION WORKS**
**MAINTENANCE ENGINEERING DEPARTMENT**
**STANDARD OPERATING PROCEDURE AND EQUIPMENT MANUAL**
**ASSET CLASS: IND-OVEN (CONTINUOUS CURING OVEN)**
**DOCUMENT REF: VPW-SOP-IND-OVEN-042**

---

### 1.0 PURPOSE AND SCOPE

**1.1** This document defines the mandatory operating parameters, condition-monitoring thresholds, preventive maintenance schedules, fault-finding procedures, and spare parts schedules for asset class **IND-OVEN** (Continuous Curing Oven).

**1.2** Applicability extends to all mechanical technicians, electrical technicians, instrumentation specialists, and production supervisors operating within Vindhya Precision Works.

**1.3** Responsibility for execution of maintenance routines on asset class IND-OVEN is assigned to the **Electrical** trade, with mandatory support from **Instrumentation**.

---

### 2.0 HAZARDOUS ENERGY ISOLATION

**2.1** Prior to the execution of any non-routine maintenance, corrective intervention, or component replacement on asset class IND-OVEN, the following hazardous energy sources must be isolated in accordance with Vindhya Precision Works Lockout/Tagout (LOTO) procedure VPW-EHS-LOTO-01:
*   **Electrical Energy:** 415V AC, 3-Phase supply via main incomer circuit breaker MCB-IND-OVEN-03.
*   **Thermal Energy:** Internal convection chamber heating elements, requiring a mandatory cooling period until surface temperatures drop below 38°C.

**2.2** Note: There is no monitored process pressure on this asset class; therefore, no pneumatic or hydraulic energy isolation is required for IND-OVEN.

---

### 3.0 NORMAL OPERATING RANGES AND CONDITION-MONITORING THRESHOLDS

**3.1** Healthy equipment within asset class IND-OVEN operates within the baseline parameters defined in Table 3.1.

| Parameter | Healthy Operating Range | Warning Setpoint | Trip / Interlock Setpoint |
| :--- | :--- | :--- | :--- |
| **Vibration (RMS)** | 1.2 to 4.0 mm/s | 4.8 mm/s RMS | 7.5 mm/s RMS |
| **Surface Temperature** | 38°C to 66°C | 90°C | 105°C |
| **Current (Full Load)** | 42.0 A to 58.0 A | 65.0 A | 72.0 A |
| **Process Pressure** | N/A (Not Monitored) | N/A | N/A |

**3.2** **Vibration Thresholds:** If vibration exceeds 4.8 mm/s RMS, the condition-monitoring system logs a warning and generates an automated notification to the maintenance supervisor. If vibration reaches 7.5 mm/s RMS, the asset control system initiates an immediate trip of the drive motor.

**3.3** **Surface Temperature Thresholds:** External casing temperature warning is set at 90°C. A trip occurs at 105°C, cutting power to the heating element contactors.

**3.4** **Current Thresholds:** Operating current draw above 65.0 A triggers a warning flag. A current draw exceeding 72.0 A trips the main feeder breaker within 2.0 seconds.

---

### 4.0 PREVENTIVE MAINTENANCE SCHEDULE

**4.1** The base preventive maintenance interval for asset class IND-OVEN is strictly **1500 running hours**.

**4.2** **PM-1500 (Every 1500 Running Hours):**
*   Inspect and lubricate drive bearings. Replace bearings if radial play exceeds 0.05 mm using part number **VPW-P-00073** (Should bearing).
*   Inspect belt drive alignment and tension. Replace worn belts using part numbers **VPW-P-00038** (Family belt) and **VPW-P-00039** (Relationship belt).
*   Inspect chamber access door seals for degradation. Replace perished seals using part number **VPW-P-00058** (Reason seal).
*   Test pneumatic purge and cooling valve assemblies. Overhaul or replace internal actuation elements using part numbers **VPW-P-00004** (Forget valve) and **VPW-P-00069** (Race valve).

**4.3** **PM-4500 (Every 4500 Running Hours):**
*   Perform complete overhaul of electrical power switching modules. Replace power switching components using part numbers **VPW-P-00048** (Part contactor) and **VPW-P-00052** (Material contactor).
*   Recalibrate all temperature and current sensing instrumentation loops against certified plant standards.

---

### 5.0 FAULT-CODE TABLE AND CORRECTIVE ACTIONS

**5.1** The following prose-described fault conditions, probable causes, and mandatory corrective actions govern diagnostic procedures for IND-OVEN.

1.  **Fault Condition 1: Excessive Drive-End Vibration Exceeding Trip Limit (7.5 mm/s RMS).**
    *   *Probable Cause:* Bearing failure or mechanical misalignment of the internal conveyor drive drum.
    *   *Corrective Action:* Isolate electrical and thermal energy. Inspect plummer block and shaft assembly. Replace failed components using part number **VPW-P-00073** (Should bearing) and realign drive assembly.

2.  **Fault Condition 2: Curing Chamber Surface Over-Temperature Trip (105°C Reached).**
    *   *Probable Cause:* Thermal insulation breakdown or failure of the primary heating control contactor welded in the closed position.
    *   *Corrective Action:* Isolate electrical supply. Inspect and replace the welded power contactor using part number **VPW-P-00048** (Part contactor). Inspect surrounding thermal insulation panels.

3.  **Fault Condition 3: Main Drive Slip and Synchronization Failure.**
    *   *Probable Cause:* Excessive wear, stretching, or glazing of the primary mechanical power transmission belts.
    *   *Corrective Action:* Perform electrical LOTO. Remove safety guards and replace the drive belt set using part numbers **VPW-P-00038** (Family belt) and **VPW-P-00039** (Relationship belt). Tension to 45 N span deflection force.

4.  **Fault Condition 4: Thermal Zone Pressure Seal Leakage / Ambient Fume Escape.**
    *   *Probable Cause:* Hardening or physical tearing of the chamber perimeter elastomeric sealing strip.
    *   *Corrective Action:* Allow oven to cool below 38°C and apply electrical LOTO. Strip down retaining tracks and replace the damaged perimeter seal using part number **VPW-P-00058** (Reason seal).

5.  **Fault Condition 5: Pneumatic Actuator Failure on Exhaust Damper Circuit.**
    *   *Probable Cause:* Internal seal blowout or particulate contamination within the valve spool assembly.
    *   *Corrective Action:* Isolate electrical and pneumatic supplies. Discard and replace the faulty pneumatic control valve using part number **VPW-P-00004** (Forget valve) or part number **VPW-P-00069** (Race valve) depending on the specific manifold bank.

6.  **Fault Condition 6: Continuous Over-Current Trip (Exceeding 72.0 A on Main Feeder).**
    *   *Probable Cause:* Internal mechanical binding of the conveyor chain or failure of the auxiliary heating element switching relay.
    *   *Corrective Action:* Isolate electrical power. Check conveyor track for mechanical obstruction. If clear, replace the heating element switching contractor using part number **VPW-P-00052** (Material contactor).

---

### 6.0 CONSUMABLE AND SPARE PARTS LIST

**6.1** Technicians must exclusively use the following plant inventory items when maintaining asset class IND-OVEN. No substitutions are permitted.

*   **VPW-P-00004** — Forget valve
*   **VPW-P-00038** — Family belt
*   **VPW-P-00039** — Relationship belt
*   **VPW-P-00048** — Part contactor
*   **VPW-P-00052** — Material contactor
*   **VPW-P-00058** — Reason seal
*   **VPW-P-00069** — Race valve
*   **VPW-P-00073** — Should bearing

---

### 7.0 TORQUE SPECIFICATIONS

**7.1** Maintenance personnel shall apply the torque values specified in Table 7.1 during reassembly of IND-OVEN components.

| Fastener Location / Application | Thread Size | Target Torque |
| :--- | :--- | :--- |
| Bearing Plummer Block Mounting Bolts | M16 Grade 8.8 | 195 Nm |
| Drive Pulley Taper Lock Bushings | M10 Grade 12.9 | 48 Nm |
| Electrical Busbar Terminals (Contactors) | M8 Grade 8.8 | 15 Nm |
| Chamber Access Flange Retaining Nuts | M12 Grade 8.8 | 85 Nm |

---

### 8.0 SAFETY-CRITICAL CORRECTIVE ACTIONS AND PERMIT REQUIREMENTS

**8.1** The following corrective actions are designated as **Safety-Critical**. They cannot be performed without an approved Work Permit (Hot Work, Electrical, or Confined Space as applicable) and the execution of a formal Lockout/Tagout (LOTO) sequence:
1.  Replacement of electrical switching components (**VPW-P-00048** Part contactor and **VPW-P-00052** Material contactor).
2.  Intervention involving internal mechanical drive components and bearing assemblies (**VPW-P-00073** Should bearing) requiring entry into the curing chamber envelope.
3.  Tensioning and replacement of power transmission belts (**VPW-P-00038** Family belt and **VPW-P-00039** Relationship belt) requiring removal of fixed rotating machinery guards.

**8.2** Bypassing of vibration trip setpoints (7.5 mm/s RMS) or surface temperature trip setpoints (105°C) is strictly prohibited during operational states. Any temporary software override for diagnostic testing requires a signed Level-3 Engineering Derogation Permit authorized by the Plant Maintenance Manager.
