# MediPulse AI — Phase 4.2.4.5 Implementation Report
## Longitudinal Kidney Evidence & Chronicity Tracking

**Phase:** 4.2.4.5  
**Status:** Complete  
**Final Verdict:** **PASS WITH LIMITATIONS**

---

## 1. Executive Summary

Phase 4.2.4.5 extends MediPulse AI with **Longitudinal Kidney Evidence & Chronicity Tracking** to organize and evaluate repeated **eGFR (`G1–G5`)** and **uACR (`A1–A3`)** observations over time within explicitly isolated, pseudonymous case workspaces.

Key capabilities:
- **Exact Three-Calendar-Month Evaluation:** Evaluates persistence across exact calendar months (including month-end clamping and leap years) rather than a fixed 90-day approximation.
- **Non-Diagnostic Chronicity States:** Distinguishes all 7 controlled states (`NO_QUALIFYING_ABNORMAL_LAB_EVIDENCE_IN_AVAILABLE_HISTORY`, `SINGLE_ABNORMAL_MEASUREMENT`, `REPEATED_ABNORMAL_MEASUREMENTS_BEFORE_THREE_MONTHS`, `LONGITUDINAL_ABNORMAL_LAB_EVIDENCE_SPANNING_AT_LEAST_THREE_MONTHS`, `INSUFFICIENT_DATE_INFORMATION`, `INSUFFICIENT_COMPARABLE_MEASUREMENTS`, `CONFLICTING_OR_AMBIGUOUS_HISTORY`) without diagnosing CKD.
- **Pseudonymous Case Isolation:** Enforces explicit `case_id` + SHA-256-hashed `X-Case-Token` workspace boundaries with zero PII/demographic auto-merging.

---

## 2. Existing Architecture Inspected

Inspected completed Phases 4.2.4.1–4.2.4.4.3 across:
- `clinical_engine/domain/schemas.py`
- `clinical_engine/storage/repository.py`
- `clinical_engine/pipeline/normalizer.py`, `clinical_engine/pipeline/engine.py`
- `website/app.py`, `website/index.html`, `website/script.js`
- `tests/test_phase_4_2_4_1_egfr_kdigo.py`, `tests/test_phase_4_2_4_4_uacr_clinical.py`

---

## 3. Clinical Evidence and Source Verification

- **Guideline:** KDIGO 2024 Clinical Practice Guideline for the Evaluation and Management of Chronic Kidney Disease (*Kidney International*, 105(4S): S117–S314, https://kdigo.org/guidelines/ckd-evaluation-and-management/).
- **Practice Point 1.1.3.1:** Proof of chronicity (minimum 3 months) may be established via historical GFR measurements, historical albuminuria/proteinuria/microscopy, imaging (e.g., reduced kidney size/cortical thickness), pathology (fibrosis/atrophy), medical history, or repeat measurements within/beyond 3 months. MediPulse implements **only** the historical laboratory evidence (`eGFR` and `uACR`).
- **Practice Point 1.1.3.2:** Chronicity must **not** be assumed from a single abnormal eGFR or uACR result, as it may reflect Acute Kidney Injury (AKI) or Acute Kidney Disease (AKD).
- **Licensing:** KDIGO 2024 is published under **CC BY-NC-ND 4.0** (non-commercial, non-derivative educational/prototype scope without written permission).

---

## 4. Data-Model Design

Added two additive, idempotent SQLite tables in `clinical_engine/storage/repository.py`:
- `longitudinal_cases`: `case_id` (PK), `case_label`, `access_token_hash` (SHA-256), `created_at` (UTC ISO-8601).
- `longitudinal_kidney_observations`: `observation_id` (PK), `case_id` (FK `ON DELETE CASCADE`), `metric_id` (`egfr` / `uacr`), `original_value`, `original_unit`, `normalized_value`, `normalized_unit`, `specimen_date` (`YYYY-MM-DD`), `report_date` (`YYYY-MM-DD`), `source_loinc_code`, `resolved_loinc_code`, `loinc_mapping_basis`, `loinc_method_qualifier`, `clinical_category` (`G1–G5` / `A1–A3`), `is_abnormal`, `source_document_ref`, `dedup_fingerprint`, `created_at`.

---

## 5. Case-Isolation Approach

- Uses explicit pseudonymous case workspaces (`POST /cases` issues a `case_id` and `case_token`).
- `verify_case_access` validates `case_id` and `X-Case-Token` via `hmac.compare_digest` on SHA-256 hashes.
- Patient name, DOB, or demographic similarity are never used to merge records; cross-case reads/writes/deletes return `403 UNAUTHORIZED_CASE_ACCESS` or `404 CASE_NOT_FOUND`.
- Raw uploaded medical documents are not persisted in longitudinal tables.

---

## 6. Date and Observation Provenance Rules

- `validate_iso_date` enforces strict `YYYY-MM-DD`, rejects impossible calendar dates (e.g., `2026-02-30`, `2025-02-29`), years `< 1900`, ambiguous timestamp strings, and future dates.
- `report_date` and upload `created_at` timestamps are **never** substituted into `specimen_date`.
- Repeated uploads with identical `(case_id, metric_id, original_value, original_unit, specimen_date, report_date, source_loinc_code, source_document_ref)` are detected as `DUPLICATE_OBSERVATION` without duplicating rows; distinct same-day measurements remain separate observations.
- All `uacr` source vs resolved LOINC provenance (`source_loinc_code`, `resolved_loinc_code`, `loinc_mapping_basis`, `loinc_method_qualifier`) and native `mg/g` / `mg/mmol` units are preserved.

---

## 7. Chronicity Evaluation Logic

Implemented in `clinical_engine/pipeline/longitudinal.py` (`LongitudinalKidneyEvaluator`):
- Evaluates `egfr` (`G3a–G5`, `< 60 mL/min/1.73m²`) and `uacr` (`A2–A3`, `>= 30 mg/g` or `>= 3 mg/mmol`) **independently**.
- Uses `add_calendar_months(start_date, 3)` with month-end clamping (`2026-01-31 -> 2026-04-30`, `2024-02-29 -> 2024-05-29`, `2026-03-01 -> 2026-06-01` vs `2026-05-31`).
- Undated observations yield `INSUFFICIENT_DATE_INFORMATION`; single abnormal results yield `SINGLE_ABNORMAL_MEASUREMENT`; intervening/subsequent normal results yield `CONFLICTING_OR_AMBIGUOUS_HISTORY`.
- When spanning `>= 3` calendar months, emits:
  `"Longitudinal abnormal kidney-marker evidence spanning at least three months is present in the available records. This finding does not independently establish a CKD diagnosis."`

---

## 8. Trend Comparison Logic

- `_compute_descriptive_trend` computes `absolute_change` and `percent_change` only when `>= 2` dated comparable observations exist in the **same unit** (withholding cross-unit `mg/g` vs `mg/mmol` numerical trends and avoiding division by zero when `earliest_value == 0`).
- KDIGO `>20%` eGFR change and ACR doubling thresholds apply to established CKD monitoring and are explicitly documented as outside this phase.

---

## 9. API Changes

Added to `website/app.py`:
- `POST /cases`: Creates a pseudonymous case workspace (`201`).
- `POST /cases/<case_id>/observations`: Validates and stores dated eGFR/uACR observations (`200`, `400`, `403`, `404`).
- `GET /cases/<case_id>/kidney-history`: Returns chronological observations and backend-generated chronicity evaluation (`200`, `403`, `404`).
- `DELETE /cases/<case_id>/observations/<observation_id>`: Deletes a case-owned observation (`200`, `403`, `404`).
- Existing `/analyze` and `/analyze-document` contracts preserved unchanged; internal DB errors return generic `500 Internal server error.`.

---

## 10. Frontend Changes

- `website/index.html`: Added `#longitudinal-kidney-section` with explicit case workspace controls, specimen-date input, and `#longitudinal-empty-state`.
- `website/script.js`: Added `createLongitudinalCase`, `saveCurrentKidneyFindingsToCase`, `loadLongitudinalKidneyHistory`, and `renderLongitudinalKidneyHistory` (100% backend-driven, zero client-side clinical calculations).

---

## 11. Database Changes

- Added `longitudinal_cases` and `longitudinal_kidney_observations` (plus `idx_long_kidney_case_date`) to `SQLClinicalRepository` and `data/clinical_knowledge.db`.
- Existing 31 canonical biomarkers, 35 accepted LOINC mappings, 9 excluded LOINC mappings, intervals, thresholds, and protocols remain completely intact.

---

## 12. Files Created or Modified

| File | Summary |
|---|---|
| `clinical_engine/domain/schemas.py` | Added `LongitudinalChronicityStatus` enum |
| `clinical_engine/pipeline/longitudinal.py` | Created date validator, 3-calendar-month evaluator, descriptive trend calculator, and `LongitudinalKidneyEvaluator` |
| `clinical_engine/storage/repository.py` | Added longitudinal tables, token-authenticated case CRUD, duplicate detection, and chronological query methods |
| `website/app.py` | Added `POST /cases`, `POST /cases/<id>/observations`, `GET /cases/<id>/kidney-history`, `DELETE /cases/<id>/observations/<obs_id>` |
| `website/index.html` | Added Kidney Longitudinal History & Chronicity Evidence UI section |
| `website/script.js` | Added backend-driven longitudinal workspace & history rendering functions + `metricId` mapping |
| `tests/test_phase_4_2_4_5_longitudinal_kidney.py` | Added 4 comprehensive test suites covering dates, calendar boundaries, chronicity states, case isolation, duplicates, API, and frontend hooks |
| `data/clinical_knowledge.db` | Applied additive schema migration and verified repeated seeding |

---

## 13. Tests Added

`tests/test_phase_4_2_4_5_longitudinal_kidney.py` (`4` test suites):
- `test_01_date_validation_and_three_calendar_month_boundaries`
- `test_02_chronicity_evaluator_states_and_independent_markers`
- `test_03_repository_migrations_case_isolation_duplicates_and_same_day`
- `test_04_api_endpoints_and_frontend_integration`

---

## 14. Full Backend Test Results and Runtime

- **Targeted longitudinal + uACR + eGFR suites (`tests.test_phase_4_2_4_5_longitudinal_kidney`, `tests.test_phase_4_2_4_4_uacr_clinical`, `tests.test_phase_4_2_4_1_egfr_kdigo`):** `Ran 16 tests in 2.761s — OK`
- **Full `unittest` suite (`.\.venv\Scripts\python.exe -m unittest discover -v tests`):** **`Ran 297 tests in 146.215s — OK`** (`2m36s`, exit code `0`, `0` failures, `0` errors, `0` skipped)

---

## 15. Validator Results

- `.\.venv\Scripts\python.exe scripts/validate_phase_2.py`: `Total Canonical Biomarkers Cataloged : 31 / 31`, `Total Unique LOINC Codes (LOINC 2.83): 31 / 31`, `0` errors, `0` warnings (exit code `0`).

---

## 16. SQLite Integrity and Migration Results

- Repeated seeding (`scripts/seed_clinical_data.py` × 2): Identical canonical counts (`metrics: 31`, `loinc_mappings: 35`, `excluded_loinc_mappings: 9`, `21` protocol & mapping records).
- Repeated longitudinal schema initialization on temporary DB + `PRAGMA integrity_check` = **`ok`**.

---

## 17. Dependency and Frontend Build Results

- `.\.venv\Scripts\python.exe -m pip check`: **`No broken requirements found.`** (exit code `0`)
- `npx vite build website`: **`5 modules transformed`**, **`website/dist/index.html 43.66 kB`**, **`built in 686ms`** (exit code `0`)

---

## 18. Clinical Limitations

1. Evaluates only historical laboratory evidence (`eGFR` and `uACR`), not imaging, kidney pathology, or full medical history (KDIGO 2024 Practice Point 1.1.3.1).
2. Does not diagnose CKD; clinical correlation is required to rule out AKI/AKD (Practice Point 1.1.3.2).
3. Non-pregnant adults (`18–120` years) only; KDIGO `>20%` eGFR change and ACR doubling thresholds for established CKD monitoring are outside this phase.

---

## 19. Licensing and Source-Reuse Restrictions

- **KDIGO 2024 CKD Guideline:** Licensed under **CC BY-NC-ND 4.0**; local educational/prototype use only unless written permission is obtained from KDIGO.

---

## 20. Unresolved Issues

- None blocking technical correctness, case isolation, temporal safety, or regression validation.

---

## 21. Final Verdict

**PASS WITH LIMITATIONS**

All Phase 4.2.4.5 longitudinal data-model, pseudonymous case-isolation, strict date-validation, exact 3-calendar-month chronicity, descriptive trend, API, frontend, validator, database integrity, and full 297-test suite checks passed cleanly (`146.215s`). The `WITH LIMITATIONS` qualification reflects KDIGO 2024 `CC BY-NC-ND 4.0` licensing and the laboratory-only non-diagnostic scope.
