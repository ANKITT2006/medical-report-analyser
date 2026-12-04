# MediPulse AI — Phase 4.2.4 eGFR & Ferritin Clinical Coverage Audit and Design

**Audit Date:** 2026-12-03  
**Audit Mode:** Read-Only Clinical Informatics Audit & Architecture Design (Zero Code, Dataset, Database, or Git Modifications)  
**Final Verdict:** **PASS WITH LIMITATIONS** (Audit complete; implementation requires targeted schema/engine design and licensing governance)

---

## 1. Executive Summary

- **eGFR (`LOINC 33914-3`):** Currently restricted to `age_years` `18–39` (`90–130 mL/min/1.73m^2`) in `datasets/reference_data/kft_reference.json`, causing all adults aged `40+` to halt as `INCONCLUSIVE` (`AGE_OUT_OF_BOUNDS`). Extending `metric_reference_intervals` to `40+` with `90–130` would be clinically incorrect because GFR declines physiologically with age (`~0.75–1.0 mL/min/1.73m^2/year` after age 40), and KDIGO 2024 classifies kidney function using **CGA staging (`G1–G5`, `A1–A3`, `>= 3 months` chronicity)** rather than age-stratified normal reference intervals. Although `kft_reference.json` already stores `G1–G5` in `risk_classification_thresholds`, `DiagnosticEngine` does not currently evaluate `metric_risk_thresholds`.
- **Ferritin (`LOINC 2276-4`):** WHO 2020 (`ISBN 978-92-4-000012-4`) defines **clinical decision thresholds** (not universal laboratory reference intervals) stratified by age, sex (for overload risk), first-trimester pregnancy, and **infection/inflammation status** (`CRP > 5 mg/L` or `AGP > 1 g/L`). Current `DiagnosticThreshold` and `PatientContext` schemas lack sex/age/pregnancy/inflammation applicability fields, and `CRP`/`AGP`/`uACR` are not yet in `lab_metrics`.
- **Licensing:** WHO 2020 is `CC BY-NC-SA 3.0 IGO` (non-commercial, share-alike adaptation permitted); KDIGO 2024 is `CC BY-NC-ND 4.0` (non-commercial, no derivatives without written permission). Commercial redistribution or derivative distribution of MedlinePlus/A.D.A.M., ABIM, or KDIGO requires written permission.

---

## 2. eGFR Findings (Task 1)

### 2.1 Why Current Implementation Only Supports Ages 18–39
- `datasets/reference_data/kft_reference.json` (lines 295–309) defines a single `laboratory_reference_intervals` entry for `egfr`: `age_min_years=18`, `age_max_years=39`, `min_normal=90.0`, `max_normal=130.0`, `gender="all"`, `pregnancy_status="NOT_PREGNANT"`.
- `DeterministicClinicalSelector` (`clinical_engine/pipeline/selector.py`) halts with `AGE_OUT_OF_BOUNDS` whenever `patient.age_years > 39`.

### 2.2 Reference Interval vs. Incomplete Clinical Interpretation Model
- The `18–39` (`90–130 mL/min/1.73m^2`) entry is a healthy young-adult baseline benchmark, **not** a universal adult laboratory reference interval.
- As documented in `kft_reference.json` line 306 and KDIGO 2024, GFR physiologically declines by `~0.75–1.0 mL/min/1.73m^2` per year after age 40; an eGFR of `60–89 mL/min/1.73m^2` in adults `>= 65` years is an expected age-related finding and does **not** indicate CKD in the absence of albuminuria or structural kidney damage.
- Therefore, the `18–39` limitation reflects an **incomplete clinical interpretation model** (treating a staged physiological estimate as a binary normal/abnormal interval).

### 2.3 KDIGO 2024 G1–G5 Categories, Albuminuria (uACR), and 3-Month Chronicity
- **GFR Categories (`G1–G5`, `mL/min/1.73m^2`):**
  - `G1`: `>= 90` (Normal or high; CKD only if kidney damage markers present `>= 3 months`)
  - `G2`: `60–89` (Mildly decreased; CKD only if kidney damage markers present `>= 3 months`)
  - `G3a`: `45–59` (Mildly to moderately decreased)
  - `G3b`: `30–44` (Moderately to severely decreased)
  - `G4`: `15–29` (Severely decreased)
  - `G5`: `< 15` (Kidney failure)
- **Albuminuria Categories (`A1–A3`, urine ACR):**
  - `A1`: `< 30 mg/g` (`< 3 mg/mmol`) — Normal to mildly increased
  - `A2`: `30–300 mg/g` (`3–30 mg/mmol`) — Moderately increased
  - `A3`: `> 300 mg/g` (`> 30 mg/mmol`) — Severely increased
  - *Why uACR is required:* Combined `CGA` staging (Cause + G + A) is mandatory to determine CKD status in `G1–G2` and to stratify progression, cardiovascular risk, and specialist referral in `G3a–G5`. `uACR` is currently absent from `lab_metrics`.
- **3-Month Chronicity Requirement:** KDIGO 2024 requires abnormalities of kidney structure or function to persist for **`>= 3 months`** to diagnose CKD, distinguishing CKD from Acute Kidney Injury (AKI), Acute Kidney Disease (AKD), or transient hemodynamic/volume shifts.

### 2.4 Can Single eGFR Be Interpreted Without Diagnosing CKD?
- **Not by extending `metric_reference_intervals`**, because inventing 40+ normal bounds is unsupported and applying `90–130` to older adults would falsely flag normal aging (`60–89`) as abnormal.
- **Yes, via a separate clinical interpretation model:** Classifying an adult (`>= 18`, `NOT_PREGNANT`) eGFR into its descriptive **KDIGO GFR category (`G1–G5`)** as a non-diagnostic functional band, paired with mandatory `>= 3 months` repeat-confirmation and `uACR` guidance, allows safe interpretation for ages `40+` without diagnosing CKD from a single result and while preserving `G5 (< 15)` `CLINICAL_PRACTICE_ALERT_THRESHOLD`.

---

## 3. Ferritin Findings (Task 2)

**Primary Authoritative Source:** World Health Organization (WHO), *WHO guideline on use of ferritin concentrations to assess iron status in individuals and populations* (2020), ISBN `978-92-4-000012-4`, https://www.who.int/publications/i/item/9789240000124.

### 3.1 LOINC & Units
- **LOINC (2.83):** `2276-4` — *Ferritin [Mass/volume] in Serum or Plasma* (Component: `Ferritin`, Property: `MCnc`, System: `Ser/Plas`, Scale: `Qn`).
- **Standard Units:** `ng/mL` or `ug/L` (`1 ng/mL = 1 ug/L`; `µg/L` / `μg/L` lexically normalize to `ug/L`).

### 3.2 WHO 2020 Decision Thresholds & Population Applicability

| Population Group | Iron Deficiency (Healthy / No Inflammation) | Iron Deficiency (Infection / Inflammation Present) | Iron Overload Risk |
| :--- | :---: | :---: | :---: |
| Infants & young children (`0–23 mo`, `24–59 mo`, `< 5 yr`) | `< 12 ug/L` | `< 30 ug/L` | Not specified in adult overload tiers |
| Children (`5 to < 10 yr`), adolescents, adults (`20–59 yr`), older adults (`60+ yr`) | `< 15 ug/L` | `< 70 ug/L` | Females: `> 150 ug/L` (healthy); Males: `> 200 ug/L` (healthy); Non-healthy adults: `> 500 ug/L` |
| Pregnant women (1st trimester) | `< 15 ug/L` | *No universal WHO cutoff established across all trimesters due to hemodilution & inflammation shifts* | — |

### 3.3 Inflammation / Infection & CRP / AGP Requirements
- Ferritin is an **acute-phase reactant** that increases during acute or chronic inflammation, infection, liver disease, or malignancy, potentially masking true iron deficiency.
- WHO 2020 recommends concurrent measurement of **C-reactive protein (`CRP`, acute, typically `> 5 mg/L`)** and **alpha-1 acid glycoprotein (`AGP`, subacute/chronic, typically `> 1 g/L`)**, applying raised cutoffs (`< 30` / `< 70 ug/L`), exclusion, or regression correction (BRINDA / Thurnham).
- **Critical Distinction:** WHO thresholds (`< 15`, `< 70`, `> 150`, `> 200`, `> 500 ug/L`) are **clinical/public-health decision thresholds**, **not** universal laboratory reference intervals (which are assay- and population-dependent).

---

## 4. Clinical Source Licensing Assessment (Task 3)

| Source | Ownership | License / Terms | Internal Educational Use | Non-Commercial Redistribution | Commercial Redistribution | Adapted Datasets (JSON / SQLite Rules) |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| **MedlinePlus / A.D.A.M. Medical Encyclopedia** | A.D.A.M., Inc. / Ebix (licensed to NLM) | Proprietary; NLM/A.D.A.M. terms prohibit redistribution | Local educational/prototype only | **Not permitted** without written permission | **Not permitted** without written permission | **Not permitted** without written permission |
| **ABIM Lab Reference Ranges** | American Board of Internal Medicine | Proprietary copyright | Local educational/prototype only | **Not permitted** without written permission | **Not permitted** without written permission | **Not permitted** without written permission |
| **KDIGO 2024 CKD Guideline** | KDIGO / Elsevier / ISN | **CC BY-NC-ND 4.0** | Permitted (with attribution) | Permitted **verbatim only** (with attribution) | **Prohibited** without written permission (`KDIGOCommunications@kdigo.org`) | **Restricted (`ND`)** — derivative dataset transformation requires written permission |
| **WHO 2020 Ferritin Guideline** | World Health Organization | **CC BY-NC-SA 3.0 IGO** | Permitted (with attribution) | Permitted (with attribution + ShareAlike) | **Prohibited** without written permission from WHO | **Permitted for non-commercial use** under attribution + ShareAlike (`CC BY-NC-SA 3.0 IGO`) |
| **LOINC 2.83** | Regenstrief Institute | LOINC License | Permitted | Permitted (with copyright notice, no unauthorized clinical-data redistribution) | Permitted under LOINC License terms (no fee-based resale of LOINC itself) | Permitted for mapping metadata with attribution |

---

## 5. Required Demographic & Contextual Information

| Biomarker | Required Context | Current Gap |
| :--- | :--- | :--- |
| **eGFR (`33914-3`)** | `age_years >= 18`, `pregnancy_status = NOT_PREGNANT`, `uACR` (for `G1–G2` / `CGA` staging), `>= 3 months` repeat history (for CKD chronicity) | `age_years >= 40` halts as `AGE_OUT_OF_BOUNDS`; `uACR` not in `lab_metrics`; no longitudinal repeat history in `PatientContext` |
| **Ferritin (`2276-4`)** | `age_years` (app currently enforces `18–120`), `biological_sex` (for `> 150` vs `> 200 ug/L`), `pregnancy_status` (1st trimester vs 2nd/3rd), **inflammation context** (`CRP` / `AGP` or `inflammation_status`) | `PatientContext` has no `inflammation_status` / `CRP` / `AGP`; `CRP` and `AGP` are not in `lab_metrics`; pediatric (`< 18`) is rejected at API boundary (`AGE_OUT_OF_SUPPORTED_RANGE`) |

---

## 6. Architecture Gap Analysis (Task 4)

Inspected `clinical_engine/domain/schemas.py`, `clinical_engine/pipeline/selector.py`, `clinical_engine/pipeline/engine.py`, and `clinical_engine/storage/repository.py`:

1. **Clinical Interpretation Categories:** `RiskTier` (`metric_risk_thresholds`) exists in schema and SQLite (and already holds KDIGO `G1–G5` for `egfr`), **but `DiagnosticEngine` never queries or evaluates `RiskTier`**, and `DeterministicClinicalSelector` halts before category evaluation if no `ReferenceInterval` matches.
2. **Population-Specific Clinical Thresholds:** `DiagnosticThreshold` (`schemas.py` lines 323–333) lacks `gender`, `age_min_years`, `age_max_years`, `pregnancy_status`, and `inflammation_status` applicability fields. Thus WHO sex-specific overload (`> 150` female vs `> 200` male) and inflammation-adjusted deficiency (`< 15` vs `< 70`) cutoffs cannot be represented cleanly.
3. **Inflammation Context:** `PatientContext` (`schemas.py` lines 391–401) lacks `inflammation_status` / `crp_mg_l` / `agp_g_l`.
4. **Repeat-Measurement Requirements:** `DiagnosticThreshold.requires_repeat_confirmation: bool` and `ClinicalContext.longitudinal_requirements` exist and are surfaced in `engine.py`, though `requires_repeat_confirmation` lacks an explicit structured timeframe (e.g., `>= 3 months` vs `separate_day`).
5. **Reference Interval & Diagnostic Threshold Provenance:** `ReferenceInterval.source_reference` and metric-level `provenance` exist; `DiagnosticThreshold.source_guideline` exists (optionally add `source_url` / `publication_year` if per-threshold tracking is needed).
6. **Explicit Inconclusive Results:** Supported for `ReferenceInterval` in `DeterministicClinicalSelector`, **but missing** for `DiagnosticThreshold` applicability gates.

---

## 7. Proposed Implementation Design (Smallest Safe Changes)

1. **eGFR Category-Based Evaluation (`CLINICAL_CATEGORY_ONLY` / `RiskTier` Fallback):**
   - Do **not** extend `egfr` `metric_reference_intervals` to `40+` with `90–130` and do **not** invent 40+ normal ranges.
   - Add an explicit evaluation path in `DiagnosticEngine` for `egfr` (`NOT_PREGNANT`, `age_years >= 18`): evaluate `RiskTier` (`G1–G5`) as a **non-diagnostic functional category**, preserve `G5 (< 15)` `CLINICAL_PRACTICE_ALERT_THRESHOLD`, and emit mandatory `requires_repeat_confirmation` (`>= 3 months` chronicity) + `uACR` testing guidance.
2. **Stratified `DiagnosticThreshold` + Inflammation Gate for Ferritin:**
   - Extend `DiagnosticThreshold` (and `metric_diagnostic_thresholds` table) with optional nullable applicability columns: `gender`, `age_min_years`, `age_max_years`, `pregnancy_status`, `inflammation_status` (`NONE` / `PRESENT` / `ANY`), and `confirmation_timeframe`.
   - Extend `PatientContext` with `inflammation_status: Optional[str] = None` (auto-derivable later if `CRP` is added).
   - Register `ferritin` (`LOINC 2276-4`, `ng/mL` with `ug/L` 1:1 lexical equivalence) using WHO 2020 decision thresholds (`< 15 ug/L` healthy adult deficiency; `< 70 ug/L` with inflammation; `> 150` female / `> 200` male / `> 500` non-healthy overload risk), **without** fabricating a universal laboratory reference interval. When `inflammation_status` is unknown, surface an explicit inconclusive/caveated interpretation warning that normal/elevated ferritin cannot exclude iron deficiency without `CRP`/`AGP`.

---

## 8. Deferred Features & Reasons

1. **Pediatric Ferritin (`< 18` years, including `< 12` / `< 30 ug/L` for `< 5` years):** Deferred because MediPulse AI's API and UI contract (`website/app.py`, `website/index.html`) strictly enforces adult patient age `18–120`.
2. **2nd/3rd-Trimester Pregnancy Ferritin Cutoffs:** Deferred because WHO 2020 notes lack of standardized universal ferritin cutoffs across all trimesters due to hemodilution and inflammatory shifts.
3. **Automated CKD Diagnosis / KDIGO CGA Heat-Map Scoring:** Deferred until `uACR` (`A1–A3`) and longitudinal `>= 3 months` observation history are supported.
4. **BRINDA / Thurnham Continuous Ferritin Regression Adjustment:** Deferred until `CRP` and `AGP` quantitative biomarkers are added to `lab_metrics`.

---

## 9. Recommended Implementation Sequence

1. **Phase 4.2.4.1 — eGFR KDIGO Category Evaluation (`40+` Safe Support):** Implement `RiskTier` (`G1–G5`) evaluation in `DiagnosticEngine` for `egfr` (`age >= 18`, `NOT_PREGNANT`), preserving `>= 3 months` chronicity and `uACR` guidance without inventing `40+` normal intervals.
2. **Phase 4.2.4.2 — Stratified `DiagnosticThreshold` & `InflammationContext` Schema:** Add nullable demographic/inflammation applicability fields to `DiagnosticThreshold` and `PatientContext` (backward-compatible migration).
3. **Phase 4.2.4.3 — Ferritin (`2276-4`) + CRP (`1988-5`) / uACR (`14959-1`) Evaluation:** Add Ferritin with WHO 2020 thresholds (respecting `CC BY-NC-SA 3.0 IGO` attribution) and `CRP` / `uACR` contextual markers in subsequent dedicated phases.
4. **Phase 4.2.5 — Licensing Remediation:** Obtain written permissions or replace restricted MedlinePlus/A.D.A.M./ABIM/KDIGO dataset entries before any public/commercial redistribution.
