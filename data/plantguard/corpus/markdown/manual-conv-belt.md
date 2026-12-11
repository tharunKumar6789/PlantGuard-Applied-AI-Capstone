# Main Line Belt Conveyor (CONV-BELT) Equipment Manual and SOP

**VINDHYA PRECISION WORKS**
**STANDARD OPERATING PROCEDURE & EQUIPMENT MANUAL**
**ASSET CLASS: CONV-BELT – MAIN LINE BELT CONVEYOR**
**DOCUMENT ID: VPW-SOP-CONV-BELT-04**
**EFFECTIVE DATE: 12 JANUARY 2026**
**OWNER: ENGINEERING MAINTENANCE LEAD (ARJUN MEHTA)**

---

### 1. SCOPE AND APPLICABILITY

1.1 This document defines the mandatory operational limits, preventive maintenance schedules, fault response protocols, torque specifications, and spare parts catalog for the Main Line Belt Conveyor, Asset Class `CONV-BELT`.
1.2 Compliance with this Standard Operating Procedure is mandatory for all maintenance technicians, operational personnel, and contracted specialists operating within Vindhya Precision Works.

---

### 2. TECHNICAL SPECIFICATIONS AND NORMAL OPERATING RANGES

2.1 **Asset Identification**: Main Line Belt Conveyor (`CONV-BELT`).
2.2 **Responsible Trades**: Primary trade is **Mechanical**, with **Electrical** acting in mandatory support for all drive, control, and sensory interventions.
2.3 **Hazardous Energy Sources**: Prior to any invasive maintenance, isolation must be executed for:
   * **Electrical Energy**: 415V AC 3-Phase supply via main isolator switch MCC-B-14.
   * **Mechanical Energy**: Gravitational and stored rotational energy via drive-drum mechanical brake and gravity take-up counterweight locking pins.
2.4 **Process Pressure**: There is **no monitored process pressure** on this asset class (`CONV-BELT`). Pneumatic tensioning is not utilized; gravity take-up is standard.

2.5 **Operational Parameters and Alarm Thresholds**:
   * **Vibration (RMS Velocity)**:
     * Healthy baseline range: $1.2\text{ mm/s}$ to $4.0\text{ mm/s}$ RMS.
     * Warning setpoint: $7.1\text{ mm/s}$ RMS (triggers amber beacon on local control panel LCP-04; logs event in CMMS).
     * Trip setpoint: $11.0\text{ mm/s}$ RMS (initiates immediate safety-instrumented shutdown of drive motor).
   * **Surface Temperature (Bearings and Drive Motor Housing)**:
     * Healthy baseline range: $38^\circ\text{C}$ to $66^\circ\text{C}$.
     * Warning setpoint: $70^\circ\text{C}$ (triggers amber indicator on SCADA).
     * Trip setpoint: $84^\circ\text{C}$ (initiates hardwired trip of conveyor drive).
   * **Motor Current (Full Load Amps - FLA)**:
     * Rated nominal operating current: $42\text{ A}$ at 415V.
     * Overload warning: $48\text{ A}$ sustained for >10 seconds.
     * Overload trip: $54\text{ A}$ instantaneous trip.

---

### 3. PREVENTIVE MAINTENANCE (PM) SCHEDULE

3.1 The base preventive maintenance interval for asset class `CONV-BELT` is strictly **1000 running hours** ($\pm 24$ tolerance limit).

3.2 **PM-1000 (Every 1000 Running Hours)**:
   * Execute complete electrical and mechanical lockout/tagout (LOTO).
   * Inspect `VPW-P-00035` (Avoid belt) for edge fraying, surface gouges, and splice integrity; measure belt tracking deviation relative to idler centerlines (maximum allowable deviation: $\pm 5\text{ mm}$).
   * Inspect and lubricate pillow block bearings using lithium complex grease (NLGI Grade 2); apply exactly 45 grams per bearing housing.
   * Verify alignment of `VPW-P-00028` (Artist sensor) and `VPW-P-00044` (Several sensor). Clean optical and magnetic faces with IPA.
   * Inspect seals `VPW-P-00025` (Avoid seal) and `VPW-P-00029` (Drop seal) for grease extrusion or particulate ingress.

3.3 **PM-3000 (Every 3000 Running Hours - Incorporates PM-1000)**:
   * Check and retorque all structural mounting bolts, drive-pulley locking assemblies, and pillow block anchor bolts to specifications defined in Section 6.
   * Inspect electrical control panel internal components; check contactors `VPW-P-00016` (Attack contactor) and `VPW-P-00040` (Mention contactor) for contact pitting, arc chute integrity, and terminal screw torque.
   * Inspect secondary wiper blades and counterweight wire rope for broken strands.

3.4 **PM-9000 (Every 9000 Running Hours - Major Overhaul)**:
   * Complete teardown of snub and drive pulley assemblies.
   * Replace all dynamic elastomeric seals: `VPW-P-00025` (Avoid seal), `VPW-P-00029` (Drop seal), and `VPW-P-00047` (Own seal).
   * Megger test drive motor windings (minimum acceptable insulation resistance: $100\text{ M}\Omega$ at 1000V DC).

---

### 4. FAULT-CODE TROUBLESHOOTING TABLE

| Fault Code | Condition Description | Probable Cause | Corrective Action |
| :--- | :--- | :--- | :--- |
| **FC-CB-01** | High Vibration Warning ($7.1\text{ mm/s}$ RMS exceeded) | Bearing inner-race micro-spalling or mechanical misalignment of drive-pulley Plummer block. | Isolate mechanical energy, inspect bearing condition via shock pulse method, realign shaft using laser alignment tool to within $0.05\text{ mm}$. |
| **FC-CB-02** | High Temperature Trip ($84^\circ\text{C}$ surface temp exceeded) | Lack of lubrication, failed bearing cage, or excessive friction from dragging skirt rubber. | Perform LOTO, grease bearing housing, inspect and adjust skirt rubber clearance to $3\text{ mm}$ above belt surface. If bearing failure is confirmed, replace bearing assembly. |
| **FC-CB-03** | Motor Overload Trip ($54\text{ A}$ current spike) | Material jam at discharge chute or mechanical seizure of tail pulley due to material accumulation. | Clear blockage at discharge chute safely. Inspect tail pulley for foreign object entrapment. Rotate tail pulley by hand (with LOTO applied) to verify free movement. |
| **FC-CB-04** | Belt Misalignment Fault (Side-travel limit switch tripped) | Uneven material loading, seized idler roll, or stretched belt edge. | Inspect idler roll rotation; replace seized idlers. Adjust training idlers. Verify feed chute loading symmetry. |
| **FC-CB-05** | Drive Contactor Failure (Failure to close on start command) | Internal coil burnout or welded auxiliary contacts in `VPW-P-00016` (Attack contactor). | Isolate electrical supply at MCC-B-14, test coil resistance, and replace `VPW-P-00016` (Attack contactor) following electrical isolation protocol. |
| **FC-CB-06** | Sensor Signal Loss (`VPW-P-00028` Artist sensor failure) | Sensor misaligned, cable severed by mechanical vibration, or internal optical lens fouled with dust. | Clean sensor face with lint-free cloth and IPA. Check wiring continuity to PLC I/O rack. If internal fault exists, replace `VPW-P-00028` (Artist sensor). |

---

### 5. CONSUMABLE AND SPARE PARTS LIST

5.1 Technicians shall exclusively use plant-approved inventory part numbers listed below. Substitution of unapproved equivalents is strictly prohibited.

* `VPW-P-00016` – Attack contactor
* `VPW-P-00025` – Avoid seal
* `VPW-P-00028` – Artist sensor
* `VPW-P-00029` – Drop seal
* `VPW-P-00035` – Avoid belt
* `VPW-P-00040` – Mention contactor
* `VPW-P-00044` – Several sensor
* `VPW-P-00047` – Own seal

---

### 6. TORQUE SPECIFICATIONS

6.1 All threaded fasteners associated with asset class `CONV-BELT` must be torqued using calibrated torque wrenches in accordance with the following schedule:
* **Drive Motor Mounting Bolts (M16 Property Class 8.8)**: $195\text{ Nm}$ ($\pm 5\text{ Nm}$).
* **Pillow Block Foundation Bolts (M20 Property Class 10.9)**: $385\text{ Nm}$ ($\pm 10\text{ Nm}$).
* **Pulley Locking Assembly Screws (M12 Property Class 12.9)**: $115\text{ Nm}$ ($\pm 3\text{ Nm}$).
* **Snub Pulley Brackets (M12 Property Class 8.8)**: $85\text{ Nm}$ ($\pm 3\text{ Nm}$).
* **Electrical Terminal Blocks (Power Control Circuit)**: $2.5\text{ Nm}$ ($\pm 0.2\text{ Nm}$).

---

### 7. SAFETY-CRITICAL CORRECTIVE ACTIONS AND PERMIT REQUIREMENTS

7.1 The following corrective actions are classified as **safety-critical** due to the severe risk of stored energy release, electrical shock, or rotating machinery entrapment.
7.2 Execution of any safety-critical action requires:
   * Mandatory completion of a Plant Permit to Work (PTW).
   * Execution of physical Lockout/Tagout (LOTO) and zero-energy verification.
   * Standby verification by an authorized departmental safety warden.

7.3 **Explicit List of Safety-Critical Corrective Actions**:
   1. **Replacement or Splice Repair of `VPW-P-00035` (Avoid belt)**: Requires mechanical tensioner relaxation, gravity take-up locking pin engagement, and electrical isolation.
   2. **Replacement of Drive Motor or Pulley Bearings**: Requires heavy lifting equipment, rigging permits, and mechanical brake lock-out.
   3. **Replacement of Electrical Power Contactors `VPW-P-00016` (Attack contactor) and `VPW-P-00040` (Mention contactor)**: Requires live-side electrical isolation at the main motor control center (MCC-B-14) with mandatory 415V arc-flash personal protective equipment (PPE Level 2 minimum).
   4. **Adjustment or Replacement of Gravity Take-Up Counterweight Wire Ropes**: Requires mechanical drop-prevention rigging and secondary physical blocking of the counterweight assembly prior to hardware manipulation.
