# MediPulse AI — Phase 4.1 Clinical Coverage Gap Audit

**Audit Date:** 2026-11-29  
**Audit Mode:** Read-Only Architectural, Clinical Data & QA Audit (Zero Code/Data Modifications)  
**Repository Root:** `medical-report-analyser/`

---

## 1. Executive Summary

A comprehensive audit of the MediPulse AI clinical database (`data/clinical_knowledge.db`), canonical reference datasets (`datasets/reference_data/*.json`, `datasets/metadata/dataset_metadata.json`), ingestion/normalization pipeline (`clinical_engine/pipeline/`), web API (`website/app.py`), frontend UI (`website/index.html`, `website/script.js`), and documentation (`README.md`) confirms the following core findings:

- **Confirmed Canonical Coverage:** Exactly **20 canonical biomarkers** across **4 clinical panels** (`CBC`: 8, `LIPID_PROFILE`: 4, `DIABETES_PROFILE`: 3, `KFT`: 5) are registered, LOINC 2.83-verified, and backed by **26** reference intervals, **22** diagnostic thresholds, **12** critical limits, **9** treatment targets, **28** risk tiers, **21** unit conversions, **83** aliases, and **6** clinical protocols.
- **Documentation & UI Overstatement Gap:** `README.md` advertises **40+ clinical parameters** across **6 panels** (including **Liver Function**, **Thyroid**, and **CBC Ferritin**), **1-click pre-loaded clinical cases**, and **standalone client-side execution**. None of these exist in the current implementation.
- **Orphaned Clinical Protocols:** `clinical_protocols` contains `PROTO-HEPATIC-INJURY-01` and `PROTO-THYROID-DYSREG-01`, but **0** liver or thyroid biomarkers exist in `lab_metrics`, making both protocols unreachable.
- **Critical Frontend-to-Backend Age-Context Defect:** `website/index.html` sends categorical strings (`"adult"`, `"senior"`, `"young"`) from `#patient-age`, whereas `website/app.py::_parse_age_value` only parses numeric strings and converts `"adult"`/`"senior"`/`"young"` to `None`. Consequently, age-stratified biomarkers (`egfr`, restricted to `18–39`) evaluate as `INCONCLUSIVE` when submitted from the web UI.
- **Demographic & Pregnancy Coverage Gaps:** All 26 reference intervals are restricted to `NOT_PREGNANT` adults (`age >= 18`). Pediatric (<18), pregnant, and 40+ `egfr` evaluations safely return `INCONCLUSIVE` due to missing intervals.

---

## 2. Actual Canonical Biomarker Inventory (Confirmed Findings)

All 20 biomarkers registered in `data/clinical_knowledge.db` (`lab_metrics`) and `datasets/metadata/dataset_metadata.json`:

| # | `metric_id` | Canonical Name | Category | Standard Unit | LOINC (2.83) | Aliases | Intervals | Cutoffs | Critical Limits | Targets | Risk Tiers | Conversions |
| :-: | :--- | :--- | :--- | :--- | :--- | :-: | :-: | :-: | :-: | :-: | :-: | :-: |
| 1 | `hemoglobin` | Hemoglobin | `CBC` | `g/dL` | `718-7` | 4 | 2 (`male`/`female`) | 2 | 1 (`LAB_PANIC`) | 0 | 0 | 2 (`g/L`, `mmol/L`) |
| 2 | `rbc` | Red Blood Cell Count | `CBC` | `M/uL` | `789-8` | 5 | 2 (`male`/`female`) | 0 | 0 | 0 | 0 | 1 (`x10^12/L`) |
| 3 | `wbc` | White Blood Cell Count | `CBC` | `/uL` | `6690-2` | 6 | 1 (`all`) | 1 | 1 (`SURVEY_MEDIAN`) | 0 | 0 | 2 (`x10^3/uL`, `x10^9/L`) |
| 4 | `platelets` | Platelet Count | `CBC` | `/uL` | `777-3` | 4 | 1 (`all`) | 1 | 1 (`LAB_PANIC`) | 0 | 0 | 2 (`x10^3/uL`, `x10^9/L`) |
| 5 | `mcv` | Mean Corpuscular Volume | `CBC` | `fL` | `787-2` | 3 | 1 (`all`) | 2 | 0 | 0 | 0 | 0 |
| 6 | `mch` | Mean Corpuscular Hemoglobin | `CBC` | `pg` | `785-6` | 2 | 1 (`all`) | 0 | 0 | 0 | 0 | 0 |
| 7 | `mchc` | Mean Corpuscular Hemoglobin Concentration | `CBC` | `g/dL` | `28540-3` | 3 | 1 (`all`) | 1 | 0 | 0 | 0 | 1 (`g/L`) |
| 8 | `hematocrit` | Hematocrit | `CBC` | `%` | `4544-3` | 5 | 2 (`male`/`female`) | 1 | 1 (`SURVEY_MEDIAN`) | 0 | 0 | 1 (`L/L`) |
| 9 | `cholesterol_total` | Total Cholesterol | `LIPID_PROFILE` | `mg/dL` | `2093-3` | 4 | 1 (`all`) | 1 | 0 | 1 | 3 | 1 (`mmol/L`) |
| 10 | `ldl` | Low-Density Lipoprotein Cholesterol | `LIPID_PROFILE` | `mg/dL` | `13457-7` | 5 | 1 (`all`) | 1 | 0 | 1 | 5 | 1 (`mmol/L`) |
| 11 | `hdl` | High-Density Lipoprotein Cholesterol | `LIPID_PROFILE` | `mg/dL` | `2085-9` | 5 | 2 (`male`/`female`) | 2 | 0 | 1 | 3 | 1 (`mmol/L`) |
| 12 | `triglycerides` | Triglycerides | `LIPID_PROFILE` | `mg/dL` | `2571-8` | 4 | 1 (`all`) | 2 | 1 (`CLINICAL_ALERT`) | 1 | 4 | 1 (`mmol/L`) |
| 13 | `glucose_fasting` | Fasting Plasma Glucose | `DIABETES_PROFILE` | `mg/dL` | `1558-6` | 5 | 1 (`all`) | 2 | 1 (`SURVEY_MEDIAN`) | 1 | 3 | 1 (`mmol/L`) |
| 14 | `glucose_random` | Random Plasma Glucose | `DIABETES_PROFILE` | `mg/dL` | `2345-7` | 5 | 1 (`all`) | 1 | 1 (`SURVEY_MEDIAN`) | 1 | 0 | 1 (`mmol/L`) |
| 15 | `hba1c` | Hemoglobin A1c (Glycated Hemoglobin) | `DIABETES_PROFILE` | `%` | `4548-4` | 5 | 1 (`all`) | 2 | 0 | 1 | 3 | 1 (`mmol/mol`) |
| 16 | `creatinine` | Serum Creatinine | `KFT` | `mg/dL` | `2160-0` | 4 | 2 (`male`/`female`) | 1 | 1 (`LAB_PANIC`) | 0 | 0 | 1 (`umol/L`) |
| 17 | `urea` | Blood Urea (Serum Urea) | `KFT` | `mg/dL` | `22703-3` | 3 | 1 (`all`) | 0 | 1 (`LAB_PANIC`) | 0 | 0 | 1 (`mmol/L`) |
| 18 | `bun` | Blood Urea Nitrogen | `KFT` | `mg/dL` | `3094-0` | 4 | 1 (`all`) | 0 | 1 (`LAB_PANIC`) | 0 | 1 | 1 (`mmol/L`) |
| 19 | `egfr` | Estimated Glomerular Filtration Rate | `KFT` | `mL/min/1.73m^2` | `33914-3` | 4 | 1 (`all`, `18–39`) | 1 | 1 (`CLINICAL_ALERT`) | 1 | 6 | 1 (`mL/min`) |
| 20 | `uric_acid` | Serum Uric Acid | `KFT` | `mg/dL` | `3084-1` | 3 | 2 (`male`/`female`) | 1 | 1 (`CLINICAL_ALERT`) | 1 | 0 | 1 (`umol/L`) |

---

## 3. Clinical Panel Coverage Matrix

| Clinical Panel | Advertised in `README.md` / UI | Canonical Biomarkers Implemented | Coverage Status | Missing / Advertised-Only Biomarkers |
| :--- | :--- | :---: | :--- | :--- |
| **Complete Blood Count (CBC)** | `Hemoglobin, RBC, WBC, Platelets, Hematocrit, MCV, MCH, Ferritin` | 8 (`hemoglobin`, `rbc`, `wbc`, `platelets`, `mcv`, `mch`, `mchc`, `hematocrit`) | **Partial** | `Ferritin` (advertised in `README.md` line 18, absent from `cbc_reference.json` and DB); `RDW`, `MPV`, and WBC differential (`Neutrophils`, `Lymphocytes`, `Monocytes`, `Eosinophils`, `Basophils`) absent. |
| **Lipid & Cardiovascular Profile** | `Total Cholesterol, HDL, LDL, Triglycerides` | 4 (`cholesterol_total`, `ldl`, `hdl`, `triglycerides`) | **Core Complete** | `VLDL`, `Non-HDL Cholesterol`, `Total/HDL Ratio`, `Apolipoprotein B` absent. |
| **Diabetes / Metabolic Profile** | `Fasting Blood Sugar, HbA1c` | 3 (`glucose_fasting`, `glucose_random`, `hba1c`) | **Core Complete** | `2-Hour OGTT / Postprandial Glucose`, `Fasting Insulin`, `HOMA-IR` absent. |
| **Kidney Function (KFT/RFT)** | `Serum Creatinine, BUN, eGFR, Uric Acid` | 5 (`creatinine`, `urea`, `bun`, `egfr`, `uric_acid`) | **Core Complete** | `Urine Albumin-to-Creatinine Ratio (uACR)` and `Electrolytes` (`Na+`, `K+`, `Cl-`, `HCO3-`) absent. |
| **Liver Function (LFT)** | `ALT / SGPT, AST / SGOT, Total Bilirubin` (`README.md` line 22; `website/index.html` lines 254, 582) | **0** | **Not Implemented** | `ALT (SGPT)`, `AST (SGOT)`, `ALP`, `Total Bilirubin`, `Direct Bilirubin`, `Albumin`, `Total Protein`, `GGT` all missing despite `PROTO-HEPATIC-INJURY-01` existing in DB. |
| **Thyroid Function** | `TSH` (`README.md` line 23) | **0** | **Not Implemented** | `TSH`, `Free T4`, `Free T3`, `Total T4`, `Total T3` all missing despite `PROTO-THYROID-DYSREG-01` existing in DB. |

---

## 4. Frontend / Backend / Documentation Mapping Inconsistencies (Confirmed)

1. **Biomarker Count Overstatement (`README.md` line 17):** Claims *"40+ clinical parameters"*, whereas `lab_metrics` contains **20** biomarkers.
2. **Unsupported Panel Selector (`website/index.html` line 254 & line 582):** `#report-category` includes `<option value="liver">Liver Function (LFT)</option>` and the Features card claims *"liver enzymes"*, while the backend has **0** liver biomarkers. Additionally, `#report-category` is sent to `/analyze` and `/analyze-document` (`website/script.js` lines 225, 235) and ignored by `website/app.py`.
3. **Age Parameter Mismatch (`website/index.html` lines 241–243 vs `website/app.py` lines 71–81):** Frontend `#patient-age` submits `"adult"`, `"senior"`, or `"young"`. Backend `_parse_age_value` attempts `float(raw_age)` and returns `None` for non-numeric strings. As a result, `age_years` is always `None` from the UI, causing age-stratified `egfr` (`18–39`) to fail age verification (`INCONCLUSIVE`).
4. **Missing 1-Click Sample Cases (`README.md` lines 25–29 & `website/index.html` line 328):** `README.md` advertises 4 one-click pre-loaded clinical cases and `website/index.html` line 328 instructs users to *"Select a sample case"*, but no sample case buttons or handlers exist in `website/index.html` or `website/script.js`.
5. **Obsolete Standalone Claim (`README.md` lines 75–79):** Claims *"The frontend runs fully standalone client-side out of the box"*, which is false after Step 3.4.4 removed `executeClientSideTokenizer()`.
6. **Outdated `README.md` Project Structure (lines 85–96):** Omits `clinical_engine/`, `datasets/`, `tests/`, `scripts/`, `data/`, `docs/`, `reports/`, and `requirements.txt`.

---

## 5. Missing Clinical Reference Data & Evaluation Gaps (Confirmed)

1. **Zero Pediatric Reference Intervals (`age < 18`):** All 26 `metric_reference_intervals` rows begin at `age_min_years = 18.0`. Any pediatric patient evaluates as `INCONCLUSIVE`.
2. **Zero Pregnancy Reference Intervals (`PREGNANT`):** All 26 intervals have `pregnancy_status = 'NOT_PREGNANT'`. Pregnant patients evaluate as `INCONCLUSIVE` across all 20 biomarkers.
3. **eGFR Age Gap (`age >= 40`):** `egfr` has only a single interval (`18.0–39.0` years), leaving adults aged `40+` without an applicable reference interval.
4. **Sex-Stratified `gender='all'` Inconclusiveness:** Six biomarkers (`hemoglobin`, `hematocrit`, `rbc`, `creatinine`, `uric_acid`, `hdl`) require explicit `male` or `female` context; requests with `gender='all'` or omitted gender return `INCONCLUSIVE`.
5. **Orphaned Clinical Protocols (`clinical_protocols`):** `PROTO-HEPATIC-INJURY-01` and `PROTO-THYROID-DYSREG-01` exist in SQLite (`clinical_protocols`), but have 0 linked biomarkers in `lab_metrics`.
6. **Missing Critical Limits:** Eight biomarkers (`rbc`, `mcv`, `mch`, `mchc`, `cholesterol_total`, `ldl`, `hdl`, `hba1c`) have `0` critical limits. Four others (`wbc`, `hematocrit`, `glucose_fasting`, `glucose_random`) only have `CONSENSUS_PANIC_SURVEY_MEDIAN` entries, which safely suppress automated critical alerts.

---

## 6. Alias & Unit Normalization Gaps (Confirmed)

### 6.1 Unit Normalization Coverage
- `UnitLexicalNormalizer` defines **82** `CONTROLLED_UNIT_MAP` entries and **5** case-sensitive `CASE_SENSITIVE_UNIT_MAP` entries (`M/uL` family).
- `ALLOWED_CONVERSION_HANDLERS` supports `LINEAR_SCALE` and `HBA1C_IFCC_TO_NGSP`.
- **Identified Unit Gaps:**
  - `mcv` (`fL`) and `mch` (`pg`) have no alternative unit mappings.
  - `wbc` and `platelets` support `x10^3/uL` and `x10^9/L`, but common lab report variants such as `K/uL`, `10*3/uL`, `10*9/L`, `/mm3`, and `cells/mm3` are not in `CONTROLLED_UNIT_MAP` or `metric_unit_conversions`.
  - `egfr` only maps `mL/min/1.73m^2` and `mL/min`; variants like `mL/min/1.73 m2` or `mL/min/1.73m²` (superscript `²`) may fail lexical matching.

### 6.2 Biomarker Alias Coverage
- 83 aliases exist across 20 biomarkers (2 to 6 per biomarker).
- **Identified Alias Gaps:**
  - Generic `"Glucose"` / `"Blood Glucose"` / `"Blood Sugar"` intentionally does not resolve (ambiguous between `glucose_fasting` and `glucose_random`), resulting in `UNKNOWN_BIOMARKER` unless prefixed with `Fasting` or `Random`.
  - Missing common shorthand aliases: `cholesterol_total` (`TC`, `T. Chol`), `ldl` (`LDL-Cholesterol`, `Direct LDL`), `hdl` (`HDL-Cholesterol`), `creatinine` (`Cr`, `SCr`, `Creat`), `platelets` (`PLT Count`, `Thrombocyte Count`), `hemoglobin` (`HGB Count`, `Hb%`).

---

## 7. Clinical Safety Risks (Confirmed vs. Potential)

| Risk ID | Type | Description | Current Mitigation / Impact |
| :-: | :--- | :--- | :--- |
| **R1** | Confirmed | **Silent Age Dropping from Web UI:** `#patient-age` sends `"adult"`/`"senior"`/`"young"` which `_parse_age_value` turns into `None`. | `egfr` returns `INCONCLUSIVE` rather than misclassifying, but users cannot get `egfr` evaluated via the UI dropdown. |
| **R2** | Confirmed | **Advertised Liver/Thyroid Rejection Surprise:** Users selecting `Liver Function (LFT)` in the UI or following `README.md` get `UNKNOWN_BIOMARKER` for ALT/AST/Bilirubin/TSH. | Safe (`UNKNOWN_BIOMARKER`, never marked normal), but degrades user trust due to UI/doc mismatch. |
| **R3** | Confirmed | **Unmapped Common Lab Unit Variants (`K/uL`, `/mm3`, `10*9/L`):** Valid CBC reports using `K/uL` are rejected as `UNSUPPORTED_UNIT`. | Safe (`UNSUPPORTED_UNIT`, never evaluated numerically), but reduces real-world report ingestion rate. |
| **R4** | Confirmed | **No Critical Alerts for Extreme `hba1c`, `ldl`, or `rbc`:** 0 critical limits defined for these 8 markers. | Evaluated as `Abnormal` (`High`/`Low`), not `Critical`. |

---

## 8. Evidence Summary

- **Database & Schema Inspection (`data/clinical_knowledge.db`):** `lab_metrics` (20), `metric_aliases` (83), `metric_reference_intervals` (26), `metric_critical_limits` (12), `metric_diagnostic_thresholds` (22), `metric_treatment_targets` (9), `metric_risk_thresholds` (28), `metric_unit_conversions` (21), `clinical_protocols` (6 including `PROTO-HEPATIC-INJURY-01` and `PROTO-THYROID-DYSREG-01`).
- **Metadata (`datasets/metadata/dataset_metadata.json`):** `total_biomarkers_cataloged: 20`, `verified_loinc_codes_count: 20`, `supported_categories`: `CBC` (8), `LIPID_PROFILE` (4), `DIABETES_PROFILE` (3), `KFT` (5).
- **Frontend & Docs:** `README.md` lines 17–29, 75–96; `website/index.html` lines 241–254, 328, 582; `website/app.py` lines 71–81; `website/script.js` lines 200, 225, 235.

---

## 9. Prioritized Recommendations (Proposed — Not Implemented)

1. **P0 — Fix Frontend/Backend Age Input Mismatch:** Replace categorical `#patient-age` strings (`"adult"`, `"senior"`, `"young"`) with a numeric age input (or explicit numeric bounds) so age-stratified evaluation works end-to-end.
2. **P0 — Reconcile `README.md` & Frontend Panel Selector:** Remove unimplemented `Liver Function (LFT)`, `TSH`, `Ferritin`, `40+` claims, and `1-Click Pre-loaded Clinical Cases` claims until those biomarkers are authoritatively added, or clearly label them as planned.
3. **P1 — Expand Liver Function (LFT) & Thyroid Datasets (Phase 4.2):** Add authoritative LOINC-verified reference datasets for **LFT** (`ALT`, `AST`, `ALP`, `Total Bilirubin`, `Direct Bilirubin`, `Albumin`) and **Thyroid** (`TSH`, `Free T4`, `Free T3`) to activate `PROTO-HEPATIC-INJURY-01` and `PROTO-THYROID-DYSREG-01`.
4. **P1 — Expand Lexical Unit Variants & Aliases:** Add `K/uL`, `10*3/uL`, `10*9/L`, `/mm3`, `mL/min/1.73m²` to `UnitLexicalNormalizer` and common lab shorthand aliases (`TC`, `Cr`, `SCr`, `LDL-Cholesterol`, `HDL-Cholesterol`).
5. **P2 — Expand `egfr` Reference Coverage (40+) & Add `Ferritin`:** Add authoritative `egfr` age-stratified benchmarks for adults 40+ (KDIGO 2024) and add `Ferritin` to `cbc_reference.json` (WHO 2020 Ferritin guidelines).

---

## 10. Proposed Phase 4.2 Implementation Scope

1. **Authoritative Clinical Expansion (Datasets + Schema Validation):**
   - Create `datasets/reference_data/lft_reference.json` (`ALT`, `AST`, `ALP`, `Total Bilirubin`, `Albumin`) and `datasets/reference_data/thyroid_reference.json` (`TSH`, `Free T4`), each with verified LOINC 2.83 codes, primary clinical citations, `NOT_PREGNANT` adult intervals, and SI/conventional unit conversions.
   - Update `datasets/metadata/dataset_metadata.json`, `scripts/seed_clinical_data.py`, and `scripts/validate_phase_2.py`.
2. **Frontend/Backend Contract Alignment:**
   - Replace categorical `#patient-age` with numeric age input (`min=18`, `max=120`) in `website/index.html` and `website/script.js`.
   - Align `#report-category` options with implemented panels and add genuine 1-click technical sample presets if desired.
3. **Normalization & Alias Expansion:**
   - Add verified unit lexical mappings (`K/uL`, `10*9/L`, `/mm3`, `mL/min/1.73m²`) and biomarker shorthand aliases with regression tests.
4. **Documentation Alignment:**
   - Update `README.md` to accurately reflect implemented biomarker counts, panels, backend requirements, and the Phase 3/4 repository structure.
