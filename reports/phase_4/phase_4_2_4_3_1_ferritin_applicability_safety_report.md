# MediPulse AI — Phase 4.2.4.3.1 Ferritin Clinical Applicability Safety Correction Report

**Report Date:** 2026-12-07  
**Scope:** Separation of `menstrual_status` and `health_status` from Inflammation Status, WHO 2020 Ferritin Threshold Applicability Correction, `> 500 ug/L` Deferral Safety, API Alignment, and Regression Testing  
**Final Verdict:** **PASS WITH LIMITATIONS**

---

## 1. Menstrual-Status Implementation

- **Controlled Enum (`clinical_engine/domain/schemas.py`):** Added `MenstrualStatus` (`MENSTRUATING`, `NOT_MENSTRUATING`, `UNKNOWN`, `NOT_APPLICABLE`).
- **Schema & Database:** Added nullable `menstrual_status` to `DiagnosticThreshold`, `PatientContext` (defaulting missing/empty to `"UNKNOWN"`), `DiagnosticThresholdDefinition` (`datasets/schema/reference_data.schema.json`), `CanonicalReferenceAdapter` (`clinical_engine/storage/adapter.py`), and idempotent SQLite migration (`SQLClinicalRepository._migrate_diagnostic_thresholds_schema`).
- **Safety Guarantees:**
  - Never inferred from age, biological sex, or pregnancy status.
  - Biological male with `MENSTRUATING` or `NOT_MENSTRUATING` halts as `Inconclusive` (contradictory context).
  - Female overload cutoffs require explicit `menstrual_status`: `> 150 ug/L` applies only to `MENSTRUATING` females; `> 200 ug/L` applies to `NOT_MENSTRUATING` females and males; females with `menstrual_status="UNKNOWN"` halt as `Inconclusive`.

---

## 2. Health-Status Implementation & `> 500 ug/L` Deferral

- **Controlled Enum (`clinical_engine/domain/schemas.py`):** Added `HealthStatus` (`APPARENTLY_HEALTHY`, `NON_HEALTHY`, `UNKNOWN`).
- **Separation from Inflammation Status:**
  - `DiagnosticEngine._resolve_inflammation_context` no longer conflates `CRP`/`AGP` with overall health status.
  - Normal `CRP <= 5 mg/L` and `AGP <= 1 g/L` derive `inflammation_status="ABSENT"`, **never** `health_status="APPARENTLY_HEALTHY"`.
  - Elevated `CRP > 5 mg/L` or `AGP > 1 g/L` derive `inflammation_status="PRESENT"`, **never** `health_status="NON_HEALTHY"`.
  - Missing `health_status` remains `"UNKNOWN"`.
- **`> 500 ug/L` Deferral:** The WHO 2020 `> 500 ug/L` non-healthy adult threshold is applied **only** when `health_status="NON_HEALTHY"` (`age >= 20`) is explicitly established. When `health_status="UNKNOWN"`, `> 500 ug/L` evaluation is deferred (`Inconclusive`) rather than misclassifying inflammation alone as non-healthy applicability.

---

## 3. Corrected WHO 2020 Threshold Applicability (`datasets/reference_data/iron_inflammation_reference.json`)

| Condition / Risk | Cutoff | Sex | Age (yrs) | Pregnancy | Inflammation | Menstrual Status | Health Status |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Iron Deficiency (Healthy, No Inflammation) | `< 15.0 ug/L` | `all` | `18–120` | `NOT_PREGNANT` | `ABSENT` | `ALL` | `APPARENTLY_HEALTHY` |
| Iron Deficiency (Inflammation Present) | `< 70.0 ug/L` | `all` | `18–120` | `NOT_PREGNANT` | `PRESENT` | `ALL` | `ALL` |
| Iron Overload Risk (Menstruating Female) | `> 150.0 ug/L` | `female` | `18–120` | `NOT_PREGNANT` | `ABSENT` | `MENSTRUATING` | `APPARENTLY_HEALTHY` |
| Iron Overload Risk (Non-Menstruating Female) | `> 200.0 ug/L` | `female` | `18–120` | `NOT_PREGNANT` | `ABSENT` | `NOT_MENSTRUATING` | `APPARENTLY_HEALTHY` |
| Iron Overload Risk (Male) | `> 200.0 ug/L` | `male` | `18–120` | `NOT_PREGNANT` | `ABSENT` | `ALL` | `APPARENTLY_HEALTHY` |
| Iron Overload Risk (Non-Healthy Adult) | `> 500.0 ug/L` | `all` | `20–120` | `NOT_PREGNANT` | `ALL` | `ALL` | `NON_HEALTHY` |

- Elevated ferritin findings emit the mandatory safety notice: *"Elevated ferritin alone cannot establish iron overload or hemochromatosis; additional clinical and laboratory evaluation is required."* (no autonomous diagnoses or treatment recommendations).

---

## 4. API & Frontend Changes (`website/app.py`)

- Added `parse_and_validate_menstrual_status(...)` (`400 INVALID_MENSTRUAL_STATUS`) and `parse_and_validate_health_status(...)` (`400 INVALID_HEALTH_STATUS`) and added `"menstrual_status"` and `"health_status"` to `_ALLOWED_CONTEXT_FIELDS`.
- Both `POST /analyze` and `POST /analyze-document` validate and forward both fields identically, with omitted values remaining `"UNKNOWN"`.
- No self-reported UI controls were added to `website/index.html`.

---

## 5. Regression Tests & Exact Validation Outputs

- **New Test Suite (`tests/test_phase_4_2_4_3_1_ferritin_applicability_safety.py`):** 10 tests (`test_01`–`test_10`) covering menstruating (`> 150`), non-menstruating (`> 200`), male (`> 200`), missing menstrual status (`Inconclusive`), contradictory male/pregnant + menstruating (`Inconclusive`), missing `health_status` / no inference from normal `CRP`/`AGP`, `> 500` deferral when `health_status=UNKNOWN`, low ferritin with established vs. unknown inflammation, elevated ferritin evaluation warning, and API validation + 6-panel/eGFR compatibility.
- **Updated Phase 4.2.4.3 Tests (`tests/test_phase_4_2_4_3_ferritin_clinical.py`):** Updated `test_02`, `test_04`, and `test_07` to supply explicit `menstrual_status` and `health_status`.
- **Full Unittest Suite** (`.\.venv\Scripts\python.exe -m unittest discover -v tests`):
  - **Ran 288 tests in 73.582s — OK** (`failures=0`, `errors=0`, exit code `0`).
- **Phase 2 Clinical Validator** (`.\.venv\Scripts\python.exe scripts/validate_phase_2.py`):
  - **30 / 30 canonical biomarkers, 30 / 30 LOINC 2.83 codes, 33 reference intervals, 30 diagnostic cutoffs, 12 critical limits, 9 treatment targets, 28 risk tiers — 0 errors, 0 warnings** (exit code `0`).
- **Repeated Seeding & SQLite Integrity Check** (`scripts/seed_clinical_data.py` × 2 + `PRAGMA integrity_check`):
  - `integrity: ok`, `30` metrics, `137` aliases, `30` diagnostic thresholds (exit code `0`).
- **Dependency Check** (`.\.venv\Scripts\python.exe -m pip check`):
  - `No broken requirements found.` (exit code `0`).
- **Frontend Production Build** (`npx vite build website`):
  - `5 modules transformed`, `built in 218ms` (`website/dist/index.html` `40.74 kB`, exit code `0`).

---

## 6. Remaining Limitations

1. **No UI Selector for `menstrual_status` or `health_status`:** API callers can supply `menstrual_status` and `health_status` explicitly; web UI submissions without these fields safely keep them `UNKNOWN` and halt Ferritin evaluation as `Inconclusive` rather than guessing.
2. **WHO 2020 Licensing:** Remains governed by `CC BY-NC-SA 3.0 IGO` (non-commercial, ShareAlike attribution required).
