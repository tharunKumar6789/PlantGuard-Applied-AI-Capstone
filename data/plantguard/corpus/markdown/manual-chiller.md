# Water-Cooled Process Chiller (CHILLER) Equipment Manual and SOP

# STANDARD OPERATING PROCEDURE: WATER-COOLED PROCESS CHILLER
**Asset Class:** CHILLER  
**Document ID:** VPW-SOP-CH-014  
**Revision:** 4.2  
**Effective Date:** 01 October 2026  
**Plant Location:** Vindhya Precision Works, Block C Utility Bay  

---

## 1. PURPOSE AND SCOPE
This document defines the operation, condition monitoring, and preventive maintenance protocols for all Water-Cooled Process Chiller units within the CHILLER asset class at Vindhya Precision Works. Compliance is mandatory for all maintenance technicians, utility operators, and contracted specialists.

---

## 2. RESPONSIBLE TRADES
*   **Primary Trade:** Mechanical
*   **Supporting Trade:** Electrical

---

## 3. HAZARDOUS ENERGY ISOLATION
Before any invasive maintenance, disassembly, or corrective intervention, technicians shall isolate the following hazardous energy sources in accordance with Vindhya Precision Works Lockout/Tagout (LOTO) Policy VPW-EHS-04:
1.  **Electrical:** 415V AC 3-Phase Main Supply Breaker (Panel MCC-CH-04).
2.  **Refrigerant Pressure:** High-Pressure R-134a Circuit Isolation Valves (Liquid Line and Suction Line manual shut-offs).

---

## 4. NORMAL OPERATING RANGES AND ALARM SETPOINTS
The condition-monitoring system (CMS) evaluates asset health continuously. Healthy equipment within the CHILLER asset class operates strictly within the baseline parameters defined below. Any deviation beyond warning thresholds requires logging a corrective work order within 24 hours; deviation beyond trip thresholds demands immediate automated shutdown and manual intervention.

| Parameter | Healthy Operating Range | Warning Setpoint | Trip / Interlock Setpoint |
| :--- | :--- | :--- | :--- |
| **Vibration (RMS)** | 1.2 to 4.0 mm/s | 5.3 mm/s RMS | 8.2 mm/s RMS |
| **Surface Temperature** | 38 C to 66 C | 80 C | 95 C |
| **Operating Pressure** | 3.0 bar nominal | 2.4 bar (Low Pressure) | 2.1 bar (Emergency Cut-out) |
| **Compressor Current** | 115 A to 142 A | 158 A | 175 A |
| **Chilled Water Outlet** | 6.5 C to 7.5 C | 8.5 C | 10.0 C |

---

## 5. PREVENTIVE MAINTENANCE SCHEDULE BY RUNNING HOURS
The base preventive maintenance interval for all units in asset class CHILLER is **3000 running hours**, tracked automatically by the plant maintenance management system.

### 5.1 Interval: 3,000 Running Hours (Minor Service)
*   Inspect compressor mounting bolts and verify torque specifications (Section 7).
*   Replace **VPW-P-00022 (Per filter)** on the oil return line.
*   Test and calibrate **VPW-P-00014 (End sensor)** and **VPW-P-00027 (Program sensor)** against known reference standards.
*   Inspect electrical control panel terminals for thermal discoloration and secure connection integrity.

### 5.2 Interval: 6,000 Running Hours (Intermediate Service)
*   Perform all 3,000-hour service tasks.
*   Inspect compressor drive components and replace **VPW-P-00015 (Down coupling)** if rotational play exceeds 0.15 mm.
*   Overhaul and test **VPW-P-00012 (Live valve)** and **VPW-P-00043 (Cause valve)** assemblies for internal leakage.
*   Perform non-destructive testing (NDT) on primary refrigerant containment welds.

### 5.3 Interval: 12,000 Running Hours (Major Overhaul)
*   Perform all 3,000-hour and 6,000-hour service tasks.
*   Disassemble compressor housing to replace **VPW-P-00010 (We bearing)** and **VPW-P-00041 (Difficult seal)**.
*   Perform eddy-current testing on condenser and evaporator tube bundles.
*   Evacuate, flush, and recharge refrigerant circuit under certified environmental protocols.

---

## 6. FAULT-CODE TABLE AND CORRECTIVE ACTIONS
The following table outlines the six primary fault conditions monitored by the chiller control architecture, their root causes, and mandatory corrective actions.

| Fault Condition / Code | Probable Cause | Corrective Action |
| :--- | :--- | :--- |
| **F-CH-01: Low Oil Pressure Trip** | Restricted oil circuit or degraded filter element. | Isolate unit, depressurize, and replace **VPW-P-00022 (Per filter)**. Verify oil pump discharge pressure. |
| **F-CH-02: High Vibration Warning** | Misalignment of compressor drive or bearing wear. | Check alignment of **VPW-P-00015 (Down coupling)**. If vibration exceeds 8.2 mm/s, schedule bearing replacement using **VPW-P-00010 (We bearing)**. |
| **F-CH-03: Refrigerant Low-Pressure Fault** | Leak in circuit or restricted expansion valve operation. | Perform electronic leak detection. Inspect and service **VPW-P-00043 (Cause valve)**; evacuate and recharge system to nominal 3.0 bar operating baseline. |
| **F-CH-04: Temperature Sensor Drift** | Sensor calibration failure or scale accumulation on probe tip. | Clean probe assembly. If telemetry fails verification, replace **VPW-P-00014 (End sensor)** or **VPW-P-00027 (Program sensor)**. |
| **F-CH-05: Compressor Seal Leakage** | Mechanical seal face degradation allowing refrigerant oil weeping. | Execute LOTO, isolate refrigerant pressure, and replace **VPW-P-00041 (Difficult seal)** following shaft clearance checks. |
| **F-CH-06: Solenoid Valve Actuation Failure** | Electrical coil burnout or internal spool obstruction in fluid control line. | Test coil resistance. If faulty, replace electrical assembly and overhaul or replace **VPW-P-00012 (Live valve)**. |

---

## 7. TORQUE SPECIFICATIONS
Technicians shall use calibrated torque wrenches for all mechanical assembly work on CHILLER assets:
*   Compressor Flange Bolts (M16): **185 Nm**
*   Electrical Busbar Terminal Fasteners (M10): **35 Nm**
*   Refrigerant Flare Nut Connections (1-3/8 inch): **110 Nm**
*   Bearing Housing Retaining Bolts (M12): **85 Nm**

---

## 8. CONSUMABLE AND SPARE PARTS LIST
Maintenance personnel shall exclusively utilize the following designated part numbers and descriptions as recorded in the Vindhya Precision Works inventory system. No substitutions are permitted.

*   **VPW-P-00010:** We bearing
*   **VPW-P-00012:** Live valve
*   **VPW-P-00014:** End sensor
*   **VPW-P-00015:** Down coupling
*   **VPW-P-00022:** Per filter
*   **VPW-P-00027:** Program sensor
*   **VPW-P-00041:** Difficult seal
*   **VPW-P-00043:** Cause valve

---

## 9. SAFETY-CRITICAL CORRECTIVE ACTIONS AND PERMIT REQUIREMENTS
The following corrective actions involve high-pressure fluids, rotating machinery, or high-voltage electricity. They are classified as **safety-critical** and require a mandatory Lockout/Tagout (LOTO) isolation, a signed Confined Space entry permit (if working inside water boxes), and a Hot Work permit (if brazing refrigerant lines):

1.  **Refrigerant Circuit Opening:** Any intervention requiring the recovery, evacuation, or breaching of the closed refrigerant circuit (specifically replacement of **VPW-P-00043 (Cause valve)** or piping modifications).
2.  **Mechanical Rotating Assembly Overhaul:** Disassembly of the drive train, replacement of **VPW-P-00015 (Down coupling)**, or removal of the compressor housing to access **VPW-P-00010 (We bearing)**.
3.  **Shaft Seal Replacement:** Any work involving the unsealing of the compressor crankcase to replace **VPW-P-00041 (Difficult seal)**.
4.  **High-Voltage Electrical Servicing:** Internal maintenance on the 415V compressor starter cabinet, soft-start module, or main incoming breaker terminals.

*No safety-critical task shall commence without verification signatures from both the Lead Mechanical Engineer and the Plant Safety Officer.*
