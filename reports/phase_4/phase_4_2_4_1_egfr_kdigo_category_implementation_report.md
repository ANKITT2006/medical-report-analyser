# MediPulse AI — Phase 4.2.4.1 eGFR KDIGO Category-Based Evaluation Report

**Report Date:** 2026-12-05  
**Scope:** KDIGO 2024 G1–G5 eGFR Category Evaluation for Non-Pregnant Adults Aged 18–120, Context Validation, Frontend Display, Clinical Safety Hardening, and Regression Testing  
**Final Verdict:** **PASS WITH LIMITATIONS**

---

## 1. Existing Implementation Findings

- `datasets/reference_data/kft_reference.json` already stored all six KDIGO 2024 GFR categories (`G1`–`G5`) in `risk_classification_thresholds` (`metric_risk_thresholds` in SQLite), **but** `DiagnosticEngine` never queried `metric_risk_thresholds` and `DeterministicClinicalSelector` halted with `AGE_OUT_OF_BOUNDS` for `age_years >= 40` due to the single `18–39` (`90–130 mL/min/1.73m^2`) young-adult baseline interval.
- **Boundary Gap Identified:** `G2`–`G5` `upper_bound` values in `kft_reference.json` (`89.9`, `59.9`, `44.9`, `29.9`, `14.9`) left `0.1`-wide gaps (`89.95`, `59.95`, etc.) if evaluated as closed intervals. Category evaluation now matches half-open KDIGO intervals (`>= 90`, `>= 60 and < 90`, `>= 45 and < 60`, `>= 30 and < 45`, `>= 15 and < 30`, `< 15`) ordered by `lower_bound DESC`.
- **Parser & `/analyze` Gaps Identified & Fixed:**
  - `ClinicalReportParser.OBSERVATION_PATTERN` (`clinical_engine/pipeline/parser.py`) omitted `.` and Unicode superscripts (`²³⁰¹⁴⁵⁶⁷⁸⁹`) and `μ`, causing `mL/min/1.73m²` to truncate at `.` during legacy `/analyze` parsing.
  - `website/app.py` (`POST /analyze`) previously omitted `pregnancy_status` and `is_pregnant` when calling `engine.analyze_report(...)`, whereas `/analyze-document` already forwarded them.

---

## 2. G1–G5 Implementation (`clinical_engine/pipeline/engine.py`)

- Added `DiagnosticEngine._evaluate_egfr_kdigo_category(...)` using canonical `RiskTier` records from `SQLClinicalRepository.get_risk_tiers("egfr")`:
  - `G1`: `>= 90` (`Normal`, `is_abnormal=False`, `clinical_category="G1"`)
  - `G2`: `>= 60 and < 90` (`Mildly Decreased` via `MetricStatus.MILDLY_DECREASED`, `is_abnormal=False`, `clinical_category="G2"`, `reference_range_text="KDIGO G2: Mildly Decreased GFR (60-89 mL/min/1.73m^2)"`)
  - `G3a`: `>= 45 and < 60` (`Low`, `is_abnormal=True`, `clinical_category="G3a"`)
  - `G3b`: `>= 30 and < 45` (`Low`, `is_abnormal=True`, `clinical_category="G3b"`)
  - `G4`: `>= 15 and < 30` (`Low`, `is_abnormal=True`, `clinical_category="G4"`)
  - `G5`: `< 15` (`Critical Low`, `is_abnormal=True`, `is_critical=True`, `clinical_category="G5"`, preserving `CLINICAL_PRACTICE_ALERT_THRESHOLD`)
- Unified evaluation for **all** supported non-pregnant adults aged `18–120` (avoiding any contradiction between ages `18–39` and `40+` without applying `90–130` as a universal normal range and without creating new age-specific normal reference intervals).
- Preserved unit validation (`mL/min/1.73m^2` and `mL/min` via `UnitLexicalNormalizer` + `metric_unit_conversions`), rejecting unsupported units and negative/non-numeric values as `Inconclusive`.

---

## 3. Schema & Database Changes

- **`clinical_engine/domain/schemas.py`:** Added `MetricStatus.MILDLY_DECREASED = "Mildly Decreased"` and optional `clinical_category: Optional[str] = None` to `ClinicalFinding` (both Pydantic `BaseModel` and dataclass fallback).
- **`clinical_engine/storage/repository.py`:** Added `resolve_metric_id(...)`, `get_risk_tiers(...)`, and `get_critical_limits(...)`.
- **Database (`data/clinical_knowledge.db`):** No reference intervals, diagnostic thresholds, critical limits, risk tiers, conversions, or protocols were altered (`27` metrics, `125` aliases, `33` intervals, `28` risk tiers).

---

## 4. Age & Pregnancy Context Handling

- **Missing age (`age_years=None`):** Halts as `Inconclusive` (`MISSING_PATIENT_AGE`).
- **Unsupported age (`< 18` or `> 120`):** Rejected at API (`400 AGE_OUT_OF_SUPPORTED_RANGE`) and `Inconclusive` (`AGE_OUT_OF_BOUNDS`) at engine level.
- **Pregnant (`is_pregnant=True`):** Halts as `Inconclusive` (`GESTATIONAL_METHODOLOGY_CONTRAINDICATED`).
- **Missing pregnancy context (`female` with `is_pregnant=None`, or `biological_sex=None` with `is_pregnant=None`):** Halts as `Inconclusive` (`UNRESOLVED_PREGNANCY_STATUS` / unstated sex & pregnancy status); pregnancy status is never inferred from age or unrelated fields.
- **`website/app.py` (`POST /analyze`):** Now forwards `pregnancy_status`, `is_pregnant`, `gestational_age_weeks`, and `gestational_trimester` consistently with `POST /analyze-document`.

---

## 5. Frontend Presentation (`website/script.js`, `website/style.css`)

- `mapBackendResponseToClientModel` maps `clinicalCategory: f.clinical_category || null` and sets `displayStatus = 'KDIGO G2: Mildly Decreased GFR'` with `statusClass = 'badge-neutral'` whenever `f.clinical_category === 'G2'` or `f.status === 'Mildly Decreased'`, ensuring `G2` is never displayed simply as `"Normal"`.
- `renderBiomarkersTable` renders `<span class="badge badge-neutral">KDIGO Category: ${escapeHtml(m.clinicalCategory)}</span>` and `<span class="badge ${m.statusClass}">${escapeHtml(m.displayStatus || m.status)}</span>` strictly inside the individual biomarker row, separated from `health_score`, `risk_level`, and `diagnostic_alerts`.
- Uses neutral slate styling (`.badge-neutral`), with **no** KDIGO risk-grid colors, **no** CGA risk classifications, and **no** claim that `G1`/`G2` proves healthy kidney function.

---

## 6. Clinical Safety Behavior

- `G1` describes the GFR category only without labeling CKD or proving healthy kidney function; `G2` is explicitly presented as `Mildly Decreased` (`KDIGO G2: Mildly Decreased GFR`) without labeling CKD or presenting as plain `"Normal"`.
- `G3a`–`G5` describe reduced GFR without autonomously diagnosing CKD and state that `>= 3 months` chronicity must be established.
- All `G1`–`G5` findings state that a single eGFR measurement cannot establish or exclude CKD and that `uACR` and other kidney-damage markers are required for complete KDIGO GFR/albuminuria classification (`A1`–`A3` are never inferred).
- `G5 (< 15)` preserves `CLINICAL_PRACTICE_ALERT_THRESHOLD` (`is_critical=True`, `risk_level="High"`).
- Single non-critical eGFR observations (`G1`–`G4`) preserve `health_score=None` and `risk_level="Inconclusive"`.

---

## 7. Regression Tests & Actual Validation Outputs

- **New Test Suite (`tests/test_phase_4_2_4_1_egfr_kdigo.py`):** 7 test methods (`test_01`–`test_07`) covering all 6 KDIGO categories, exact boundaries (`90`, `60`, `45`, `30`, `15` and `±0.01`/`±0.1`), ages `32`/`40`/`65`/`90`, `G2` `"Mildly Decreased"` / `"KDIGO G2: Mildly Decreased GFR"` API & frontend presentation, missing age, missing pregnancy context, pregnant status, invalid units/values, `G5` critical alert, single-eGFR scoring safety, and 6-panel + `/analyze-document` integration.
- **Updated Phase 4.2.1 Test (`tests/test_phase_4_2_1_contract_alignment.py`):** Updated `test_05` for age `45` eGFR `G1` evaluation.
- **Full Unittest Suite** (`.\.venv\Scripts\python.exe -m unittest discover -v tests`):
  - **Ran 261 tests in 49.699s — OK** (`failures=0`, `errors=0`, exit code `0`).
- **Phase 2 Clinical Validator** (`.\.venv\Scripts\python.exe scripts/validate_phase_2.py`):
  - **27 / 27 canonical biomarkers, 27 / 27 LOINC 2.83 codes, 33 reference intervals, 22 diagnostic cutoffs, 12 critical limits, 9 treatment targets, 28 risk tiers — 0 errors, 0 warnings** (exit code `0`).
- **Repeated Seeding & SQLite Integrity Check** (`scripts/seed_clinical_data.py` × 2 + `PRAGMA integrity_check`):
  - `integrity: ok` (`27` metrics, `125` aliases, `28` risk tiers, exit code `0`).
- **Dependency Check** (`.\.venv\Scripts\python.exe -m pip check`):
  - `No broken requirements found.` (exit code `0`).
- **Frontend Production Build** (`npx vite build website`):
  - `5 modules transformed`, `built in 402ms` (`website/dist/index.html` `40.74 kB`, exit code `0`).

---

## 8. Remaining Limitations & Licensing Restrictions

1. **Albuminuria (`uACR`) Not Implemented:** Complete KDIGO CGA staging (`G × A`) and combined CKD risk-grid classification remain deferred until `uACR` is added.
2. **Longitudinal Chronicity Not Tracked:** Single-report ingestion cannot verify `>= 3 months` persistence; repeat assessment remains required.
3. **KDIGO 2024 Licensing (`CC BY-NC-ND 4.0`):** KDIGO 2024 is licensed under `CC BY-NC-ND 4.0` (copyright KDIGO / Elsevier / ISN). Attribution is preserved, and usage is restricted to local educational/prototype evaluation; public, commercial, or derivative redistribution requires written permission from KDIGO (`KDIGOCommunications@kdigo.org`).
