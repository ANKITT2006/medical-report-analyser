# Phase 4.2.4.6.3 — Biological Sex Terminology Safety Correction Report

**Date:** 2026-12-24  
**Scope:** Prevent automatic interpretation of generic `"Gender"` fields as biological sex during document/text demographic extraction while preserving original source fields/values and keeping ambiguous biological sex `UNKNOWN` (`INCONCLUSIVE` for sex-dependent evaluations).

---

## 1. Root Cause

In Phase 4.2.4.6.2, `_SEX_LABEL_RE` and `tab_sex` in `clinical_engine/pipeline/parser.py` matched `(?:biological\s+sex|sex|gender)\s*[:=\-]\s*(male|female|m|f)\b`. Because `"Gender"` can represent gender identity rather than biological sex, automatically mapping `Gender: Male` or `Gender: Female` into `PatientContext.biological_sex` risked applying sex-stratified clinical reference intervals or thresholds without confirmed biological sex.

---

## 2. Changes Implemented

### 2.1 Parser Biological Sex Extraction (`clinical_engine/pipeline/parser.py`)
- Updated `extract_patient_demographics(text)` with explicit semantic separation:
  - **`Biological Sex`** (`Biological Sex: Male`, `Biological Sex: Female`, `M`/`F`, and delimited tabular variants): accepted as explicit biological sex (`"male"` / `"female"`).
  - **`Sex`** (`Sex: Female`, `Sex: Male`, `M`/`F`, and delimited tabular variants): accepted only when the value is an unambiguous biological laboratory reference value (`male`/`female`/`m`/`f`) without non-biological qualifiers (`identity`, `preferred`, `social`). Ambiguous values (e.g., `Other`, `Non-binary`, `X`) leave `biological_sex = None` (`UNKNOWN`) and set `sex_ambiguous = True`.
  - **`Gender`** (`Gender: Male`, `Gender: Female`, `Gender Identity: ...`, etc.): never automatically interpreted as biological sex. `METADATA_LABELS_PATTERN` continues to exclude `gender` lines from biomarker extraction (preventing false `UNKNOWN_BIOMARKER` diagnostics), while `extract_patient_demographics` keeps `biological_sex = None` (`UNKNOWN`), sets `sex_ambiguous = True` and `sex_ambiguity_reason`, and preserves:
    - `raw_sex_field` (e.g., `"Gender"`)
    - `raw_sex_value` (e.g., `"Male"`)
    - `sex_source_location` (`line_number`, `raw_text`, `source_field`, `source_value`)
- Preserved existing `18–120` age extraction and within-document / UI-vs-document conflict detection (`age_conflict`, `sex_conflict`).

### 2.2 Engine & API Provenance (`clinical_engine/pipeline/engine.py`, `website/app.py`)
- Updated `analyze_report` (`POST /analyze`) and `process_document_upload` (`POST /analyze-document`) so that when `doc_ctx["sex_ambiguity_reason"]` is present and no explicit user biological sex was supplied:
  - `PatientContext.biological_sex` remains `None` (`UNKNOWN`).
  - Sex-dependent clinical evaluations remain `INCONCLUSIVE`.
  - `sex_ambiguity_reason` is appended to `clinical_narrative` as an informational context note without triggering `[CONTEXT CONFLICT]`.
  - Non-sex-dependent evaluations (e.g., Fasting Blood Glucose with valid adult age) continue to evaluate normally.

### 2.3 Regression Tests (`tests/test_phase_4_2_4_6_3_biological_sex_semantics.py`, `tests/test_phase_4_2_4_6_2_demographic_context.py`)
- Created `tests/test_phase_4_2_4_6_3_biological_sex_semantics.py` with 5 tests:
  1. `test_01_explicit_biological_sex_male_accepted`
  2. `test_02_clear_lab_sex_female_accepted`
  3. `test_03_generic_gender_male_ambiguous_remains_unknown_and_sex_dependent_inconclusive`
  4. `test_04_missing_biological_sex_keeps_sex_dependent_inconclusive_and_preserves_age`
  5. `test_05_conflicting_ui_and_document_biological_sex`
- Updated `test_01_age_and_biological_sex_extraction_forms` in `tests/test_phase_4_2_4_6_2_demographic_context.py` so `Gender: Male` asserts `biological_sex is None`, `sex_ambiguous is True`, and preserved `raw_sex_field`/`raw_sex_value`.

---

## 3. Validation Results

| Check | Command | Result |
|---|---|---|
| Targeted tests | `.\.venv\Scripts\python.exe -m unittest -v tests.test_phase_4_2_4_6_3_biological_sex_semantics tests.test_phase_4_2_4_6_2_demographic_context` | **9 / 9 OK** (`0.279s`) |
| Full backend test suite | `.\.venv\Scripts\python.exe -m unittest discover -v tests` | **310 / 310 OK** (`50.962s`) |
| Frontend production build | `npx vite build website` | **PASS** (`vite v8.3.0`, `5 modules transformed`, `website/dist/index.html 44.49 kB`, `website/dist/assets/index-C7aEcHAJ.css 28.83 kB`, `website/dist/assets/index-CSGFmFbD.js 26.25 kB`, `220ms`) |

---

## 4. Verdict

**PASS** — Generic `Gender` fields are no longer automatically interpreted as biological sex; original source fields/values are preserved, ambiguous/missing biological sex keeps `PatientContext.biological_sex` as `UNKNOWN` (`INCONCLUSIVE` for sex-dependent evaluations), and all 310 backend tests and the frontend build pass.
