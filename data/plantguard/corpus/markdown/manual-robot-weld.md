# Six-Axis Welding Robot (ROBOT-WELD) Equipment Manual and SOP

**VINDHYA PRECISION WORKS**
**STANDARD OPERATING PROCEDURE & EQUIPMENT MANUAL**
**ASSET CLASS: ROBOT-WELD (SIX-AXIS WELDING ROBOT)**
**DOCUMENT REF: VPW-SOP-MCH-042**
**REVISION: 4.2**
**EFFECTIVE DATE: OCTOBER 1, 2024**

---

### 1. GENERAL & OPERATING PARAMETERS

**1.1** This manual governs the operation, routine servicing, and condition monitoring of asset class ROBOT-WELD (Six-Axis Welding Robot) deployed across Vindhya Precision Works. 

**1.2** Healthy equipment within this asset class operates strictly within the baseline parameters defined in Table 1.1.

**Table 1.1: Operating Ranges and Alarm Setpoints**
*   **Vibration (Healthy Baseline):** 1.2 to 4.0 mm/s RMS (measured at Axis 1 slewing ring and Axis 3 arm housing).
*   **Vibration Warning Setpoint:** 4.6 mm/s RMS (triggers amber beacon on cell controller; requires log entry by lead technician within 4 running hours).
*   **Vibration Trip Setpoint:** 7.3 mm/s RMS (initiates immediate Category 0 emergency stop and locks control cabinet).
*   **Surface Temperature (Healthy Baseline):** 38 °C to 66 °C (measured via IR thermography at servomotor housings and weld transformer casing).
*   **Surface Temperature Warning Setpoint:** 74 °C (triggers amber beacon and forces 15% reduction in axis feed rate).
*   **Surface Temperature Trip Setpoint:** 88 °C (initiates controlled ramp-down, cycle completion, and fault lock-out).
*   **Process Pressure:** Asset class ROBOT-WELD has no monitored process pressure parameters. Pneumatic supply pressure for weld gun actuation is governed under asset class UTIL-PNEUM, not ROBOT-WELD.
*   **Weld Current (Operating Range):** 180 A to 450 A DC continuous arc current (dependent on recipe ID).
*   **Weld Current Warning Threshold:** Exceeding 480 A for >1.5 seconds (triggers shunt fault log).
*   **Weld Current Trip Threshold:** Exceeding 520 A for >0.5 seconds (instantaneous arc abort).

**1.3** Preventative maintenance (PM) interval for asset class ROBOT-WELD is fixed at **1250 running hours**, as recorded by the cell PLC internal hour meter (Tag: *PLC_ROB042_RUNHRS*).

**1.4** Primary maintenance responsibility is assigned to the **Robotics** trade, with mandatory support from the **Electrical** trade for high-voltage cabinet interventions and safety circuit verifications.

**1.5** Hazardous energy sources requiring mandatory lockout/tagout (LOTO) prior to mechanical intervention comprise:
1.  **Electrical:** 415V AC 3-phase supply to the controller cabinet and 24V DC auxiliary safety bus.
2.  **Pneumatic:** 6.2 bar compressed air supply feeding the gun tip dresser and balancer cylinder.

---

### 2. PREVENTATIVE MAINTENANCE SCHEDULE BY RUNNING HOURS

**2.1** Maintenance tasks shall be executed strictly at the running-hour milestones defined in Table 2.1. A tolerance of $\pm 24$ running hours is permitted for scheduling convenience.

**Table 2.1: PM Schedule**
*   **Every 250 Hours:** Inspect external cabling, teach pendant umbilical, and TCP (Tool Center Point) calibration using master calibration cone. Clean spatter build-up from weld torch shroud using pneumatic scraper tool.
*   **Every 500 Hours:** Grease Axis 1 through Axis 6 harmonic drives using VPW-approved synthetic grease (Lithium complex, NLGI Grade 2). Inspect pneumatic air conditioning unit on controller cabinet; clean or replace filter element VPW-P-00060 (Health filter).
*   **Every 1250 Hours (Base PM Interval):** Execute full baseline service. Replace consumable contact tips and gas nozzles. Inspect and tension internal energy harness. Check torque on all structural mounting bolts (Axes 1 through 6). Verify encoder battery voltage (replace if $< 3.2\text{V DC}$). Perform dynamic brake test.
*   **Every 5000 Hours:** Major overhaul. Replace mechanical coupling components VPW-P-00000 (Show coupling) and VPW-P-00018 (Against coupling) on Axis 3 drive train. Replace secondary grounding strap VPW-P-00017 (Ground belt). Recalibrate resolver zero-positions across all six axes.

---

### 3. FAULT-CODE TABLE AND CORRECTIVE ACTIONS

**3.1** When the robot controller generates a fault, technicians shall reference Table 3.1 to identify probable causes and mandatory corrective actions.

**Table 3.1: Fault-Code Troubleshooting**
*   **Fault Code F-101 (Drive Overcurrent Axis 3):** Probable cause is mechanical binding in the harmonic reducer or excessive load from a fouled welding cable. Corrective action: Inspect Axis 3 mechanical assembly. Check for cable snagging along energy chain. If binding persists, inspect coupling assembly VPW-P-00059 (Lawyer coupling) for tooth wear.
*   **Fault Code F-204 (Feedback Communication Loss):** Probable cause is degradation of the internal wiring harness or loose terminal block inside the wrist assembly. Corrective action: Inspect internal harness VPW-P-00078 (Energy belt) for pinching or insulation chafing at the Axis 4/5 pivot points. Verify seating of sensor harness module VPW-P-00074 (Group sensor).
*   **Fault Code F-312 (Contactor Weld/Failure to Drop):** Probable cause is pitting or mechanical welding of the main power contactor contacts due to excessive arc-back. Corrective action: Isolate 415V electrical supply. Inspect main switching unit. Replace dual contactor assembly VPW-P-00089 (Two contactor). Retorque all load terminals to 4.5 Nm.
*   **Fault Code F-408 (Ground Fault / Leakage Current High):** Probable cause is breakdown of the welding transformer insulation or high-resistance secondary earthing. Corrective action: Measure resistance from weld secondary circuit to frame ground (must be $> 10\,\text{M}\Omega$). Inspect and clean secondary earthing braid VPW-P-00017 (Ground belt); replace if frayed or oxidized beyond 15% surface area.
*   **Fault Code F-520 (Thermal Trip Motor Axis 2):** Probable cause is sustained high-duty cycle operation exceeding thermal rating, or cooling fan failure in controller base. Corrective action: Verify surface temperature against warning setpoint (74 °C). Check controller cabinet cooling fans and clean filter element VPW-P-00060 (Health filter). Allow motor to cool below 40 °C before clearing fault.
*   **Fault Code F-615 (Vibration Warning Exceeded):** Probable cause is looseness in base mounting foundation or wear in transmission bearings. Corrective action: Measure vibration via portable accelerometer. Verify baseplate anchor bolt torque (M24 bolts to 320 Nm). Inspect primary drive coupling VPW-P-00000 (Show coupling) for axial play.

---

### 4. CONSUMABLE AND SPARE PARTS LIST

**4.1** Technicians shall only use plant-approved inventory part numbers listed in Table 4.1 for replacements on asset class ROBOT-WELD. Use of unlisted or generic equivalents is strictly prohibited.

**Table 4.1: Approved Inventory Part Numbers**
*   `VPW-P-00000` — Show coupling (Primary drive shaft flexible coupling)
*   `VPW-P-00017` — Ground belt (Secondary braided copper earthing strap)
*   `VPW-P-00018` — Against coupling (Secondary drive shaft mating hub)
*   `VPW-P-00059` — Lawyer coupling (Axis 3 articulated torque-limiting coupling)
*   `VPW-P-00060` — Health filter (Controller cabinet intake air filter element)
*   `VPW-P-00074` — Group sensor (Axis encoder feedback interface board)
*   `VPW-P-00078` — Energy belt (Internal multi-axis pneumatic/electrical umbilical harness)
*   `VPW-P-00089` — Two contactor (Main 415V safety power switching contactor assembly)

---

### 5. TORQUE SPECIFICATIONS

**5.1** All mechanical assembly and fastener torques for asset class ROBOT-WELD must conform to Table 5.1. Calibrated torque wrenches must be used and verified before application.

**Table 5.1: Torque Values**
*   **Axis Base Mounting Bolts (M24 Grade 10.9):** 320 Nm (Apply thread-locking fluid VPW-TL-242).
*   **Harmonic Drive Flange Bolts (M8 Grade 12.9):** 34 Nm (Star-pattern tightening sequence).
*   **Coupling Clamp Bolts (M6 Grade 10.9):** 14 Nm.
*   **Electrical Power Terminals (Main Contactor):** 4.5 Nm.
*   **Torch Clamping Collar Bolts (M5 Grade 8.8):** 6.0 Nm.

---

### 6. SAFETY-CRITICAL CORRECTIVE ACTIONS AND LOTO REQUIREMENTS

**6.1** The corrective actions listed in Table 6.1 are designated as **Safety-Critical**. They carry risk of unexpected mechanical motion, stored electrical energy discharge, or arc flash. 

**6.2** Execution of any safety-critical corrective action requires:
1.  Issuance of an active Mechanical/Electrical Permit to Work (PTW) authorized by the shift engineering supervisor.
2.  Full isolation of **Electrical** and **Pneumatic** energy sources in accordance with Vindhya Precision Works LOTO Standard VPW-ES-012.
3.  Application of personal padlock and danger tag by every technician involved in the task.
4.  Zero-energy verification using a calibrated multimeter (CAT IV rated) for electrical circuits and pressure gauge bleed verification for pneumatic lines.

**Table 6.1: Safety-Critical Corrective Actions**
*   **SC-01:** Replacement or adjustment of internal energy harness (`VPW-P-00078`) and group sensor module (`VPW-P-00074`).
*   **SC-02:** Replacement of main power switching contactor assembly (`VPW-P-00089`).
*   **SC-03:** Disassembly, alignment, or replacement of Axis 3 drive components, including couplings (`VPW-P-00000`, `VPW-P-00018`, `VPW-P-00059`).
*   **SC-04:** Replacement or physical maintenance of the secondary earthing braid (`VPW-P-00017`).
*   **SC-05:** Any intervention requiring entry into the physical envelope of the robot arm while unbraked (requires mechanical transport locking pins engaged).

---
**END OF SOP VPW-SOP-MCH-042**
