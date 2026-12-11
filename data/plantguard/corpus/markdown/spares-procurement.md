# Spare Parts and Procurement Policy

**VINDHYA PRECISION WORKS**  
**STANDARD OPERATING PROCEDURE / INTERNAL POLICY**  
**Document ID:** VPW-SOP-MNT-042  
**Revision:** 4.1  
**Effective Date:** 01 November 2024  
**Department:** Plant Maintenance & Inventory Control  
**Subject:** Spare Parts Management, Inventory Controls, and Procurement Governance  

---

### 1.0 PURPOSE AND SCOPE

1.1 This standard operating procedure governs the classification, inventory level calculation, supplier allocation, purchase authorization, and obsolescence tracking of all mechanical, electrical, electronic, pneumatic, and hydraulic spare parts maintained across Vindhya Precision Works production facilities.

1.2 Compliance with this document is mandatory for all Maintenance Engineers, Stores Personnel, Procurement Officers, and Finance Desk Handlers.

---

### 2.0 CRITICALITY CLASSIFICATION AND MINIMUM STOCK LEVELS

All stocked spare parts shall be assigned a criticality code within the Enterprise Resource Planning (ERP) database by the Maintenance Engineering Lead. The minimum on-hand stock rule must be enforced based on this classification:

2.1 **Class A (Production Critical):**
* Definition: Failure halts a primary assembly or machining cell, with no operational bypass available.
* Minimum Stock Rule: The ERP system must maintain an absolute base stock equal to 100% of maximum single-incident failure quantity plus one additional unit (Formula: $Min = N_{max} + 1$). Under no operational state shall stock drop below 1 unit.

2.2 **Class B (Operational Degraded):**
* Definition: Failure causes reduction of machine speed, partial loss of redundancy, or impacts secondary production lines where an operational bypass or buffer stock exists for at least 16 hours.
* Minimum Stock Rule: Minimum on-hand inventory must equal 14 calendar days of average historical consumption, rounded up to the nearest standard packaging unit.

2.3 **Class C (Non-Critical / Standard Consumable):**
* Definition: Routine fast-wearing components, standard hardware (fasteners, non-critical seals, general terminal blocks), or shop consumables whose failure does not impact machine runtime.
* Minimum Stock Rule: Minimum on-hand inventory must equal 7 calendar days of average consumption or the supplier minimum order quantity (MOQ), whichever is lower.

---

### 3.0 APPROVED SUPPLIER TIERS AND SOURCING RULES

To standardize procurement channels and mitigate component counterfeit risks, all spare parts shall be acquired exclusively through three approved supplier tiers:

3.1 **T1 (OEM or authorised distributor)**  
Primary source for all proprietary tooling, machine tool spindles, factory-calibrated servo drives, and Class A critical spares.

3.2 **T2 (approved alternate)**  
Pre-qualified third-party manufacturers whose components have undergone internal engineering qualification and 500 hours of continuous trial run validation without failure.

3.3 **T3 (local or spot supplier)**  
Vetted regional fabrication and hardware stockists authorized exclusively for off-the-shelf standard consumables, non-rated structural fasteners, and emergency utilities hardware.

3.4 **Lead Time Provisioning:**  
Procurement lead times are not fixed by supplier tier. The lead time for every individual part number is quoted and audited directly in its respective ERP inventory master record, bounded within an enforced parameter range of 2 to 90 days. Procurement officers and inventory controllers shall update this value based on rolling 6-month historical delivery receipts.

---

### 4.0 REORDER POINT (ROP) METHODOLOGY

4.1 The ERP system continuously computes the Reorder Point (ROP) according to the following deterministic formula:

$$\text{ROP} = (D \times L) + SS$$

Where:
* $D$ = Average daily consumption rate (units/day), calculated over the trailing 180 calendar days.
* $L$ = Procurement lead time (calendar days) as registered in the part's ERP inventory record.
* $SS$ = Safety Stock (units), calculated as:

$$SS = Z \times \sqrt{\frac{L}{7}} \times \sigma_d$$

Where:
* $Z$ = Service level factor ($Z = 2.055$ for Class A at 98% availability; $Z = 1.645$ for Class B at 95% availability; $Z = 1.282$ for Class C at 90% availability).
* $\sigma_d$ = Standard deviation of weekly consumption over the trailing 26 weeks.

4.2 **Worked Calculation Example:**
* **Part Description:** Spindle Bearing Set, Precision Class P4
* **SKU Code:** BRG-7014-CT-02
* **Part Criticality:** Class A
* **ERP Registered Lead Time ($L$):** 28 days
* **Average Daily Consumption ($D$):** 0.25 units/day (corresponds to ~1.75 units/week)
* **Weekly Consumption Std. Dev. ($\sigma_d$):** 0.80 units/week
* **Service Level Factor ($Z$):** 2.055 (Class A, 98% confidence)

*Step 1: Calculate Safety Stock ($SS$)*
$$SS = 2.055 \times \sqrt{\frac{28}{7}} \times 0.80 = 2.055 \times 2 \times 0.80 = 3.288 \text{ units}$$
Rounding up per Class A rules gives $SS = 4 \text{ units}$.

*Step 2: Calculate Lead Time Demand ($D \times L$)*
$$D \times L = 0.25 \times 28 = 7 \text{ units}$$

*Step 3: Calculate Reorder Point ($ROP$)*
$$\text{ROP} = 7 + 4 = 11 \text{ units}$$

*System Action:* When current stock plus open incoming purchase orders drops to 11 units, the system flags the part for replenishment.

---

### 5.0 PURCHASE AUTHORISATION THRESHOLDS AND AUTOMATION

The ERP system executes strict purchase order (PO) generation and approval controls. Financial authorization limits are hard-coded into the procurement workflow:

| Order Value Threshold (INR) | Generation Mechanism | Required Authorisation Level |
| :--- | :--- | :--- |
| **Up to ₹200,000** | System may generate and approve automatically | **Reorder System (Automated)** |
| **Above ₹200,000 and up to ₹1,000,000** | Manual PO generation mandatory | **Maintenance Manager** (Single Signature) |
| **Above ₹1,000,000** | Manual PO generation mandatory | **Plant Head** (Countersigned by Finance Controller) |

5.1 **Rule on Automated Purchase Orders:**  
No purchase order exceeding ₹200,000 may be raised automatically under any circumstances. If an automated replenishment calculation yields a total purchase requirement exceeding ₹200,000, the ERP will restrict output to a Purchase Requisition (PR) and block automated PO creation. The requisition must then be reviewed and manually raised by the assigned Procurement Officer, subject to the sign-off tiers detailed above.

5.2 **Order Splitting Prohibition:**  
Splitting single requisitions into multiple line items or consecutive sub-₹200,000 purchase orders within a 30-day window to bypass approval thresholds constitutes an immediate compliance violation.

---

### 6.0 OBSOLESCENCE REVIEW CADENCE

6.1 **Audit Schedule:**  
Obsolescence reviews must be conducted bi-annually on the third business day of June and the third business day of December by an audit panel consisting of the Maintenance Engineering Lead, the Central Stores In-Charge, and the Lead Cost Accountant.

6.2 **Identification Criteria:**  
An inventory item is flagged for formal obsolescence review if it meets both of the following parameters:
* Zero inventory usage recorded in the ERP for a rolling period exceeding 24 months.
* The parent machinery or production asset has been decommissioned, retrofitted, or sold.

6.3 **Disposition Mandate:**  
Within 15 business days following the bi-annual audit review, all verified obsolete components must be tagged and assigned one of three disposal statuses:
1. Return to supplier (T1/T2 buyback programs).
2. Internal scrap and reclaim (auctioned via certified scrap recovery vendors).
3. Complete book-value write-off (requires formal sign-off by the Plant Head and Finance Controller).
