# Lockout/Tagout and Energy Isolation Standard

**VINDHYA PRECISION WORKS**  
**STANDARD OPERATING PROCEDURE: MAINTENANCE & ENGINEERING**  
**DOCUMENT ID:** VPW-SOP-ME-014  
**REVISION:** 04  
**EFFECTIVE DATE:** 01 November 2024  
**SUBJECT:** CONTROL OF HAZARDOUS ENERGY (LOCKOUT / TAGOUT)  

---

### 1.0 PURPOSE AND FIELD OF APPLICATION

1.1. This standard defines the mandatory technical and procedural requirements for isolating all hazardous energy sources—including electrical, mechanical, hydraulic, pneumatic, chemical, and thermal—prior to any servicing, modification, inspection, or maintenance activity at Vindhya Precision Works (VPW).

1.2. This procedure applies unconditionally to all production bays, CNC machining centers, stamping cells, automated transfer lines, and utility generation plant rooms across the VPW facility.

---

### 2.0 AUTHORISED PERSONNEL AND AUTOMATION RESTRICTIONS

2.1. **Authorisation Threshold:** Only technicians who hold an active *VPW Level-2 Hazardous Energy Authorisation Card* and have completed module LOTO-TR-204 within the past 365 calendar days are classified as "Authorised Technicians." Only Authorised Technicians are permitted to apply or remove energy isolation locks, lockouts, and tags.

2.2. **Affected Personnel:** Personnel who operate machinery or work in areas where servicing under lockout is being performed are classified as "Affected Personnel." Affected Personnel shall never apply, manipulate, bypass, or remove a lockout device.

2.3. **Prohibition on Automated Systems:** No maintenance task involving energy isolation, zero-energy state verification, or system de-energisation shall be initiated, executed, or signed off on the basis of an automated notification, algorithmic alarm, Computerised Maintenance Management System (CMMS) dispatch, or Industrial Internet of Things (IIoT) predictive maintenance recommendation. 

2.4. **Competent Person Sign-Off:** Every energy control sequence derived from or prompted by an automated system must be independently evaluated, physically walked down, and approved on paper (Form VPW-LOTO-F01) by a designated Competent Person—defined specifically as an active VPW Maintenance Shift Supervisor or Mechanical/Electrical Lead Engineer—prior to the attachment of any isolation hardware.

---

### 3.0 THE SIX-STEP ENERGY ISOLATION SEQUENCE

The sequence specified below must be executed strictly in numerical order from Step 1 through Step 6 without omission or transposition of any phase.

3.1. **Step 1: Preparation and Notification**  
3.1.1. The Authorised Technician must identify all energy types, source locations, magnitudes, hazards, and specific shut-off devices by reviewing the Machine-Specific Energy Control Sheet (MSECS) mounted at the cell perimeter.  
3.1.2. The Authorised Technician must verbally notify the Shop Floor Duty Supervisor and all Affected Personnel in the zone that the machine is being scheduled for shutdown and isolation.

3.2. **Step 2: Machine Shutdown**  
3.2.1. The machine must be brought to an orderly stop using standard operational stop controls (e.g., cycle-stop pushbutton, HMI terminal stop sequence).  
3.2.2. Emergency Stop (E-Stop) palm buttons and safety interlock doors must never be used as the primary means of shutdown for maintenance isolation.

3.3. **Step 3: Machine Isolation**  
3.3.1. Every energy-isolating device identified in the MSECS must be physically actuated to the non-conducting, non-flowing, or fully open/closed safe position.  
3.3.2. Electrical disconnect switches must be thrown to the "OFF" position; ball/gate valves for fluids and air must be turned fully to the closed or vent position.

3.4. **Step 4: Lock and Tag Application**  
3.4.1. The Authorised Technician must apply a dedicated VPW red personal safety lock directly to the operating handle or lockout hasp of each energy-isolating device.  
3.4.2. Every padlock must be accompanied by a standardized vinyl danger tag bearing the technician’s full name, employee badge number, direct department phone extension, and the date and time of application.

3.5. **Step 5: Stored-Energy Dissipation and Restraint**  
3.5.1. All latent, retained, or secondary energy must be relieved, vented, drained, or mechanically restrained in compliance with Section 4.0 of this standard.

3.6. **Step 6: Isolation Verification (Zero-Energy Test)**  
3.6.1. Prior to commencing work, the Authorised Technician must physically verify that the machine cannot be restarted.  
3.6.2. Clear the operating zone of all persons and tools.  
3.6.3. Depress or actuate all local start buttons, foot switches, and HMI run commands. Verify zero response.  
3.6.4. Return all operated operating controls to the "OFF" or "NEUTRAL" position after testing to prevent immediate startup when power is eventually restored.

---

### 4.0 STORED-ENERGY VERIFICATION PROTOCOLS

Following Step 4 (Lock Application) and before any work begins, the Authorised Technician must measure and verify the complete absence of stored energy according to the following system-specific standards:

4.1. **Hydraulic Systems**  
4.1.1. De-energise the hydraulic power unit (HPU) main pump motor.  
4.1.2. Manually open the designated manual accumulator dump valve and hold it open for not less than 45 seconds.  
4.1.3. Observe the circuit line pressure gauge and the accumulator pressure gauge. Verified residual pressure must read strictly **0.0 bar (0.0 psi)**. Gauges reading above 0.0 bar require investigation for line clogs or failed check valves.  
4.1.4. Vertically acting rams, gravity platens, and counterbalance cylinders must be lowered to their dead mechanical stop, or physically locked in place using engineered, safety-rated mechanical drop-stops or platen lock pins painted safety yellow.

4.2. **Pneumatic Systems**  
4.2.1. Rotate the dedicated lockout air slide/ball valve on the supply drop to the closed and exhaust position.  
4.2.2. Verify the audible discharge of exhaust air through the integrated muffler.  
4.2.3. Manually pull the ring on the downstream receiver tank safety relief valve to confirm the vessel is vented.  
4.2.4. Verify that the secondary line pressure gauge reads precisely **0.0 psi**.  
4.2.5. Rodless air cylinders, pneumatic grippers, or air balance arms must be manually moved through their stroke to ensure no trapped pocket pressure remains on either side of the piston.

4.3. **Electrical Systems**  
4.3.1. Technicians verifying electrical zero-energy must hold a current *VPW High-Voltage/Low-Voltage Qualified Electrical Specialist (QES)* endorsement.  
4.3.2. A calibrated multimeter (CAT III 1000V / CAT IV 600V minimum rating) must be tested on a known live power source (such as a calibrated proving unit) immediately before testing the isolated disconnect.  
4.3.3. Test phase-to-phase and phase-to-ground across all load terminals inside the disconnect enclosure. Residual voltage must measure strictly **0.00 Volts AC and DC** (a threshold of < 3.0V DC is permissible only for electrostatic bleeder circuits during the timed 5-minute capacitor dissipation window).  
4.3.4. Immediately re-test the multimeter against the known live source to verify that the meter did not fail during the dead test.  
4.3.5. Variable Frequency Drives (VFDs) and DC drive buses must be allowed to sit unpowered for a minimum of **10 continuous minutes** to permit capacitor discharge; technicians must then probe the drive’s internal DC bus terminals (labeled DC+ and DC-) to verify voltage is strictly below **5.0 Volts DC** before contact.

---

### 5.0 LOCK APPLICATION AND REMOVAL RULES

5.1. **Individual Ownership Rule:** Each Authorised Technician shall possess their own individually keyed padlock, issued with exactly one physical key. Master keys, duplicate keys, and combination locks are strictly prohibited from being used for individual personal protection.

5.2. **Personal Removal Mandate:** Under normal operating conditions, an applied lockout padlock and tag shall be removed *only* by the Authorised Technician who applied it, immediately after tools are cleared, guards are replaced, and the work is complete.

5.3. **Designated Absentee Lock Removal Exception:** If an Authorised Technician has departed the VPW facility leaving their personal lock attached to an isolator, that lock may be removed *only* under the strict execution of the single designated emergency exception detailed in clauses 5.3.1 through 5.3.6. No other exception is recognized or permitted.

5.3.1. The immediate Shift Supervisor must personally conduct a physical search of the plant to confirm that the technician is not present on VPW property.  
5.3.2. The Shift Supervisor must contact the technician via their personal contact telephone number on file to confirm they have departed the plant site and to inform them of the pending lock removal.  
5.3.3. The Shift Supervisor, together with the VPW Plant Health and Safety Manager (or the designated Plant Operations Lead if the Safety Manager is off-site), must walk the affected equipment to visually confirm that all personnel are clear and that mechanical integrity is completely restored.  
5.3.4. Authorisation Form VPW-LOTO-F02 (*Emergency/Absentee Lock Severance Authorisation*) must be physically signed by both the **VPW Plant Health and Safety Manager** and the **VPW Head of Maintenance Engineering**. No verbal, electronic, or single-signature approvals are valid.  
5.3.5. The lock must be cut or mechanically removed using designated hydraulic bolt cutters kept in the Safety Department vault, under the direct supervision of both signatories.  
5.3.6. Before the absent technician resumes any work on the VPW site during their subsequent shift, the Shift Supervisor must physically present the severed lock to the technician, explain the reason for removal, and obtain the technician's counter-signature on Form VPW-LOTO-F02.

---

### 6.0 GROUP LOCKOUT PROCEDURE

Where servicing requires more than one Authorised Technician, or crosses multiple shifts and engineering trades, the VPW Group Lockout Protocol must be initiated.

6.1. **Designation of Lead Authorised Technician:** A single Lead Authorised Technician (LAT) shall be designated for the intervention. The LAT assumes primary responsibility for coordinating the isolation sequence from Step 1 through Step 6.

6.2. **Application of Master Locks:**  
6.2.1. The LAT must place individual, identically keyed Master Red Padlocks onto each energy-isolating device listed on the MSECS.  
6.2.2. The single key to every applied Master Red Padlock must be deposited inside a heavy-gauge steel VPW Group Lockout Box (Model GLB-08).

6.3. **Application of Personal Locks to the Group Box:**  
6.3.1. Once the master keys are enclosed inside the GLB-08 box, the LAT must close the box latch and attach their personal lock and tag to the box's multi-lock master hasp.  
6.3.2. Every individual Authorised Technician participating in the maintenance task must visually verify the isolation points with the LAT, and then secure their own personal lock and personal tag directly onto the multi-lock master hasp of the GLB-08 box before touching the machine.  
6.3.3. Under no circumstances may any technician commence work without their own personal padlock engaged on the group lockout box.

6.4. **Release of the Group Lockout:**  
6.4.1. As each technician completes their assignment, they must remove their own personal lock from the GLB-08 box.  
6.4.2. The LAT shall be the last person to remove their lock from the GLB-08 box.  
6.4.3. The LAT shall not remove their lock or open the GLB-08 box until all other locks have been cleared, the work envelope has been physically inspected, all protective guards have been reinstalled, and all Affected Personnel have moved clear of the re-energisation perimeter.

---

**APPROVED BY:**  
*Arvind Subramaniam* – Lead Maintenance Engineer, Vindhya Precision Works  
*Meera Tandon* – Environmental Health & Safety Manager, Vindhya Precision Works  
*Rajeshwar Rao* – Director of Plant Operations, Vindhya Precision Works
