# 400-Tonne Hydraulic Press (HYD-PRESS) Equipment Manual and SOP

**VINDHYA PRECISION WORKS**
**STANDARD OPERATING PROCEDURE & EQUIPMENT MANUAL**
**ASSET CLASS: HYD-PRESS (400-TONNE HYDRAULIC PRESS)**
**DOCUMENT ID: VPW-SOP-HYD-0400-REV04**
**DATE OF ISSUE: 14 JANUARY 2026**

---

### 1. SCOPE AND GENERAL SPECIFICATIONS

**1.1** This document defines the operating limits, preventive maintenance schedules, fault diagnosis protocols, torque requirements, and isolation mandates for the 400-Tonne Hydraulic Press (Asset Class: HYD-PRESS).

**1.2** Maintenance responsibility is assigned to the **Hydraulics** trade, with **Mechanical** trade in support. Electrical interventions shall be executed exclusively by authorized plant electricians.

**1.3** Hazardous energy sources requiring complete isolation prior to invasive maintenance are:
1. **Hydraulic Energy:** Main proportional and directional valve manifold pressure, accumulator charge.
2. **Electrical Energy:** 415V AC 3-Phase supply via main incoming circuit breaker (Panel QF1).
3. **Mechanical / Gravitational Energy:** Upper platen ram mass (32.3 tonnes) mechanically locked via drop pins.

---

### 2. NORMAL OPERATING RANGES AND CONDITION MONITORING THRESHOLDS

**2.1** Healthy equipment within asset class HYD-PRESS shall operate strictly within the baseline parameters defined in Table 2.1.

| Parameter | Normal Healthy Range | Warning Setpoint | Trip / Interlock Setpoint |
| :--- | :--- | :--- | :--- |
| **Vibration (RMS)** | 1.2 to 4.0 mm/s | 5.6 mm/s RMS | 8.5 mm/s RMS |
| **Surface Temperature** | 38.0 °C to 66.0 °C | 78.0 °C | 92.0 °C |
| **System Operating Pressure** | 210.0 bar nominal | 185.0 bar (Low Pressure) | 170.0 bar (Emergency Trip) |
| **Motor Operating Current** | 115 A to 142 A | 158 A | 175 A |

**2.2** *Vibration Protocol:* If vibration reaches the warning setpoint of 5.6 mm/s RMS, the asset shall be flagged for inspection within 48 operational hours. If vibration reaches 8.5 mm/s RMS, the PLC shall initiate an immediate controlled cycle stop and safety interlock trip.

**2.3** *Temperature Protocol:* Surface temperature measurements shall be taken at the main hydraulic pump casing and the primary manifold block. A warning at 78.0 °C mandates cooler efficiency verification. A trip at 92.0 °C initiates pump shutdown.

---

### 3. PREVENTIVE MAINTENANCE SCHEDULE

**3.1** The base preventive maintenance (PM) interval for asset class HYD-PRESS is **750 running hours** ($\pm$ 25 hours tolerance).

**3.2** Preventive Maintenance Task Breakdown by Interval:

* **750 Running Hours (PM-1):**
  1. Inspect primary hydraulic reservoir fluid level; top off with ISO VG 46 anti-wear oil if required.
  2. Replace return line filter elements.
  3. Inspect and grease main platen guide pillars using high-temperature lithium complex grease.
  4. Verify calibration of pressure transducers (nominal 210.0 bar).
  5. Check security of all electrical terminations in control panel enclosure.

* **1,500 Running Hours (PM-2):**
  1. Execute all PM-1 tasks.
  2. Drain, flush, and refill hydraulic reservoir (full oil change).
  3. Inspect main hydraulic pump internal seals; replace part number **VPW-P-00002** (Deep seal) and **VPW-P-00005** (Inside seal) as a preventative set.
  4. Replace circuit contactors showing pitting; install part number **VPW-P-00042** (Notice contactor).
  5. Test accumulator nitrogen pre-charge pressure (nominal 110 bar).

* **3,000 Running Hours (PM-3):**
  1. Execute all PM-1 and PM-2 tasks.
  2. Overhaul proportional control valves and replace internal elastomer seals, including part number **VPW-P-00032** (Almost seal).
  3. Inspect mechanical drive components and replace drive belts using part number **VPW-P-00037** (Economy belt).
  4. Calibrate optical alignment and replace feedback sensors, including part number **VPW-P-00009** (Left sensor).
  5. Inspect optical inspection assembly, replacing part number **VPW-P-00013** (Camera bearing) and mechanical load-monitoring bearings, part number **VPW-P-00024** (Account bearing).

---

### 4. FAULT-CODE TABLE AND TROUBLESHOOTING PROSE

**4.1** The following fault conditions, identified by the plant SCADA system, shall be diagnosed and rectified in accordance with the prose instructions below:

1. **Fault Code F-01 (Low System Pressure):**
   * *Probable Cause:* Internal bypass leakage across the main proportional valve spool, or primary hydraulic pump displacement controller failing to stroke.
   * *Corrective Action:* Verify pump swashplate feedback signal. If feedback is normal, isolate hydraulic energy, remove proportional valve manifold assembly, and replace internal dynamic seals. Inspect and adjust pressure relief valve setpoint to 210.0 bar.

2. **Fault Code F-02 (Excessive Vibration Trip):**
   * *Probable Cause:* Cavitation in the main hydraulic suction line, loose motor-to-pump coupling alignment, or internal mechanical degradation of rotating elements.
   * *Corrective Action:* Check suction strainer for clogging. Verify flexible coupling radial and axial alignment (tolerance $\le$ 0.05 mm). If vibration persists above 8.5 mm/s RMS, inspect pump bearings and replace camera/monitoring assemblies if sensor housing is compromised.

3. **Fault Code F-03 (High Oil Temperature Trip):**
   * *Probable Cause:* Heat exchanger fouling, excessive continuous pressure relief actuation, or degraded hydraulic oil viscosity.
   * *Corrective Action:* Inspect plate-type oil cooler for scaling or blockage; backflush secondary cooling water circuit. Verify that proportional valves are not locked in partial-bypass state. Check oil condition against ISO 4406 cleanliness standards.

4. **Fault Code F-04 (Main Motor Overcurrent):**
   * *Probable Cause:* Mechanical binding in the main pump drive shaft, high fluid viscosity during cold start, or electrical supply voltage imbalance.
   * *Corrective Action:* Measure phase-to-phase current draw (nominal 115-142 A). Check phase voltages at incoming terminals. Inspect pump rotating group for seizure. If contactor degradation is detected, replace with part number **VPW-P-00042** (Notice contactor).

5. **Fault Code F-05 (Platen Parallelism Error):**
   * *Probable Cause:* Asymmetric loading, proportional flow-divider valve imbalance, or optical feedback encoder drift.
   * *Corrective Action:* Perform zero-point recalibration of linear displacement transducers. Inspect left-side feedback loops; replace part number **VPW-P-00009** (Left sensor) if signal drift exceeds 0.5 mm over full stroke. Inspect structural guide bearings.

6. **Fault Code F-06 (Control Circuit Power Failure):**
   * *Probable Cause:* Blown control transformer fuse, tripped auxiliary circuit breaker, or faulty safety relay interlock string.
   * *Corrective Action:* Inspect 24V DC power supply output and verify incoming 415V AC control feeds. Check emergency stop loop continuity across all safety gate limit switches.

---

### 5. CONSUMABLE AND SPARE PARTS LIST

**5.1** Technicians shall only use plant inventory-approved part numbers listed in Table 5.1 for asset class HYD-PRESS. No substitutions are permitted.

| Part Number | Description | Application |
| :--- | :--- | :--- |
| **VPW-P-00002** | Deep seal | Hydraulic pump shaft primary sealing |
| **VPW-P-00005** | Inside seal | Internal manifold and cylinder gland sealing |
| **VPW-P-00009** | Left sensor | Platen position feedback (Left cylinder) |
| **VPW-P-00013** | Camera bearing | Optical quality inspection assembly pivot |
| **VPW-P-00024** | Account bearing | Platen load-monitoring journal bearing |
| **VPW-P-00032** | Almost seal | Proportional valve secondary static seal |
| **VPW-P-00037** | Economy belt | Auxiliary cooling fan drive belt |
| **VPW-P-00042** | Notice contactor | Main control panel auxiliary power contactor |

---

### 6. TORQUE SPECIFICATIONS

**6.1** Fastener torques for asset class HYD-PRESS must be strictly adhered to during reassembly:
* **M12 Grade 10.9 Flange Bolts (Pump Mounting):** 85 Nm ($\pm$ 3 Nm) applied in a star pattern.
* **M20 Grade 12.9 Tie-Rod Nuts (Main Cylinder Frame):** 420 Nm ($\pm$ 10 Nm) using calibrated hydraulic tensioner.
* **M8 Grade 8.8 Screws (Valve Manifold Mounting):** 28 Nm ($\pm$ 2 Nm).
* **High-Pressure Pipe Flange Bolts (SAE Code 62):** 115 Nm ($\pm$ 5 Nm).

---

### 7. SAFETY-CRITICAL CORRECTIVE ACTIONS AND LOCKOUT MANDATES

**7.1** The following corrective actions are classified as **Safety-Critical**. Execution of these tasks requires mandatory Plant Lockout/Tagout (LOTO) and an active **Confined Space / Hot Work / Invasive Maintenance Permit** issued by the Shift Safety Officer:

1. **Hydraulic Cylinder Overhaul or Seal Replacement:** Involves breaking high-pressure lines (VPW-P-00002, VPW-P-00005, VPW-P-00032 replacements) and uncoupling the 32.3-tonne upper platen. Mechanical drop pins must be positively engaged and locked before work commences.
2. **Main Hydraulic Pump Removal or Coupling Realignment:** Requires complete electrical isolation of the 415V supply at breaker QF1 and zero-energy verification of the hydraulic accumulator circuit.
3. **Internal Structural Bearing Replacement:** Replacement of heavy load-bearing components (including VPW-P-00024) beneath the main press bed, requiring engineered overhead crane rigging and dedicated slinging permits.
4. **Main Control Contactor Replacement:** Live-cabinet work is strictly prohibited; complete isolation of incoming switchgear and verification of zero energy on control busbars is required prior to installing part number **VPW-P-00042**.

**7.2** Bypassing any condition-monitoring trip setpoint (vibration $> 8.5$ mm/s RMS, surface temperature $> 92.0$ °C, or pressure drop $< 170.0$ bar) is a severe safety violation and will result in immediate disciplinary review.
