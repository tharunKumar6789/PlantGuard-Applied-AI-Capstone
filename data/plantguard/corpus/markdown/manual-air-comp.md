# Rotary Screw Air Compressor (AIR-COMP) Equipment Manual and SOP

# VINDHYA PRECISION WORKS
## EQUIPMENT MANUAL AND MAINTENANCE STANDARD OPERATING PROCEDURE
### ASSET CLASS: AIR-COMP (ROTARY SCREW AIR COMPRESSOR)
**Document ID:** VPW-SOP-AIR-COMP-042  
**Revision:** 4.2  
**Effective Date:** 01 November 2023  
**Owner:** Maintenance Engineering Lead  

---

### 1. GENERAL & RESPONSIBILITIES

#### 1.1 Purpose
This document defines the operational limits, condition-monitoring thresholds, preventive maintenance intervals, fault diagnostics, parts inventory, and safety protocols for asset class **AIR-COMP** (Rotary Screw Air Compressors) at Vindhya Precision Works.

#### 1.2 Responsible Trades
* **Primary Trade:** Mechanical
* **Supporting Trade:** Instrumentation

#### 1.3 Hazardous Energy Sources
Before executing any corrective or preventive maintenance on asset class AIR-COMP, technicians must isolate the following hazardous energy sources in accordance with VPW Energy Control Procedure ECP-01:
1. **Electrical:** 415V AC, 3-Phase supply via main incoming breaker.
2. **Pneumatic:** Compressed air header pressure up to 8.5 bar downstream and receiver tank inventory.

---

### 2. NORMAL OPERATING RANGES & ALARM SETPOINTS

#### 2.1 Baseline and Alarm Thresholds
Asset class AIR-COMP must be monitored continuously via the plant condition-monitoring system. Healthy equipment operates within baseline ranges. Exceeding these thresholds triggers automated warnings or emergency trips as specified below:

| Parameter | Healthy Baseline | Warning Setpoint | Trip Setpoint | Action on Trip |
| :--- | :--- | :--- | :--- | :--- |
| **Vibration (RMS)** | 1.2 to 4.0 mm/s | 6.3 mm/s RMS | 9.5 mm/s RMS | Immediate auto-shutdown and lockout |
| **Surface Temperature** | 38 °C to 66 °C | 88 °C | 102 °C | Immediate auto-shutdown and lockout |
| **Operating Pressure** | 7.5 bar nominal | 6.2 bar (Low-Pressure Alarm) | N/A (Alarm only) | Stage warning to control room; reduce downstream demand |
| **Motor Current** | 78 A to 92 A (Full Load) | 108 A (10s delay) | 120 A (Instantaneous) | Immediate auto-shutdown and lockout |

---

### 3. PREVENTIVE MAINTENANCE SCHEDULE

#### 3.1 Running Hour Intervals
Preventive maintenance for asset class AIR-COMP is governed by the base running hour interval of **2000 running hours**. Tasks are cumulative.

* **Every 2,000 Running Hours (PM-1):**
  * Replace My belt (Part No. VPW-P-00036). Check and tension drive alignment.
  * Inspect and clean air intake filtration elements.
  * Test Give valve (Part No. VPW-P-00034) operation and seating.
  * Verify Time sensor (Part No. VPW-P-00106) calibration against a secondary standard.
  * Inspect Per contactor (Part No. VPW-P-00019) and Eight contactor (Part No. VPW-P-00050) contact tips for pitting or welding.

* **Every 4,000 Running Hours (PM-2 - Includes PM-1 tasks):**
  * Replace Road seal (Part No. VPW-P-00001) on the main airend shaft assembly.
  * Inspect main rotor support Sell bearing (Part No. VPW-P-00003) for axial and radial play.
  * Conduct full insulation resistance (Megger) test on drive motor windings.

* **Every 8,000 Running Hours (PM-3 - Includes PM-1 and PM-2 tasks):**
  * Complete overhaul of airend assembly.
  * Replace Sell bearing (Part No. VPW-P-00003).
  * Replace all electrical switching units: Per contactor (Part No. VPW-P-00019), Eight contactor (Part No. VPW-P-00050), and Such contactor (Part No. VPW-P-00075).

---

### 4. FAULT-CODE TROUBLESHOOTING TABLE

| Fault Condition & Code | Probable Cause | Corrective Action |
| :--- | :--- | :--- |
| **FLT-01: High Airend Temp** | Low lubricant level, blocked oil cooler matrix, or failing Time sensor (Part No. VPW-P-00106). | Top up compressor fluid to sight-glass midpoint, clean cooler fins with compressed air, or replace Time sensor (Part No. VPW-P-00106) if sensor resistance is out of tolerance. |
| **FLT-02: High Vibration Trip** | Loose motor/airend mounting bolts, shaft misalignment, or failing Sell bearing (Part No. VPW-P-00003). | Check foundation bolt torque, realign drive coupling to within 0.05 mm, or replace Sell bearing (Part No. VPW-P-00003) if RMS vibration exceeds 9.5 mm/s. |
| **FLT-03: Low Line Pressure** | Excessive downstream plant demand, stuck-open Give valve (Part No. VPW-P-00034), or slipping My belt (Part No. VPW-P-00050 / VPW-P-00036). | Isolate plant leaks, inspect and rebuild Give valve (Part No. VPW-P-00034), or adjust/replace My belt (Part No. VPW-P-00036). |
| **FLT-04: Motor Overload Trip** | High operating pressure, phase imbalance, or welded Per contactor (Part No. VPW-P-00019) main contacts. | Check line currents across all three phases, clean or replace Per contactor (Part No. VPW-P-00019) and Eight contactor (Part No. VPW-P-00050). |
| **FLT-05: Oil Leakage at Shaft** | Degraded or scored Road seal (Part No. VPW-P-00001) on the main airend shaft. | Lock out unit, remove drive pulley, extract old seal, and replace with new Road seal (Part No. VPW-P-00001). |
| **FLT-06: Control Power Failure** | Blown control transformer fuse, tripped miniature circuit breaker, or faulty Such contactor (Part No. VPW-P-00075) auxiliary circuit. | Reset control MCB, verify 24V DC control rail supply, or replace Such contactor (Part No. VPW-P-00075). |

---

### 5. CONSUMABLE AND SPARE PARTS LIST

Technicians must strictly use the following plant inventory part numbers when requisitioning spares for asset class AIR-COMP. No substitutions are permitted.

* **VPW-P-00001** – Road seal
* **VPW-P-00003** – Sell bearing
* **VPW-P-00019** – Per contactor
* **VPW-P-00034** – Give valve
* **VPW-P-00036** – My belt
* **VPW-P-00050** – Eight contactor
* **VPW-P-00075** – Such contactor
* **VPW-P-00106** – Time sensor

---

### 6. TORQUE SPECIFICATIONS

To maintain mechanical integrity during assembly and maintenance of asset class AIR-COMP, apply the following torque values:

* **Airend Mounting Fasteners (Grade 8.8, M16):** 185 Nm
* **Drive Motor Foot Bolts (Grade 8.8, M12):** 85 Nm
* **Minimum Pressure/Check Valve Cover Bolts (Grade 8.8, M10):** 48 Nm
* **Electrical Busbar Terminal Fasteners (Brass/Copper, M8):** 14 Nm
* **Airend Shaft Pulley Taper-Lock Bushing Screws:** 35 Nm

---

### 7. SAFETY-CRITICAL CORRECTIVE ACTIONS AND PERMIT REQUIREMENTS

The following maintenance tasks involve high-voltage electricity, stored pneumatic energy, or rotating machinery. They are classified as **Safety-Critical**. 

Before initiating any of the corrective actions listed below, technicians must:
1. Execute physical Lockout/Tagout (LOTO) of the electrical supply and pneumatic isolation valves.
2. Verify zero energy state using calibrated test equipment.
3. Obtain an active **High-Risk Maintenance Work Permit** issued by the Shift Safety Officer.

#### Safety-Critical Task List:
1. Replacement or adjustment of **My belt** (Part No. VPW-P-00036) involving guard removal and drive coupling interaction.
2. Replacement of the **Road seal** (Part No. VPW-P-00001) requiring shaft disassembly.
3. Replacement of internal rotating components including the **Sell bearing** (Part No. VPW-P-00003).
4. Replacement or internal servicing of electrical switching hardware including **Per contactor** (Part No. VPW-P-00019), **Eight contactor** (Part No. VPW-P-00050), and **Such contactor** (Part No. VPW-P-00075).
5. Overhaul, removal, or repair of the **Give valve** (Part No. VPW-P-00034) under pneumatic system pressure.
