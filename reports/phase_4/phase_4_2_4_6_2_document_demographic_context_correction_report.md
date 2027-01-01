# Phase 4.2.4.6.2 — Patient Demographic Context Extraction & Presentation Correction Report

**Date:** 2026-12-24  
**Scope:** Document demographic extraction (`Age`, `Biological Sex`), `PatientContext` precedence & conflict handling across `/analyze` and `/analyze-document`, ingestion diagnostics isolation, and non-diagnostic presentation wording review.

---

## 1. Root Causes Identified

1. **Demographic Lines Treated as `UNKNOWN_BIOMARKER`:**
   - `METADATA_LABELS_PATTERN` in `clinical_engine/pipeline/parser.py` did not include `age`, `patient age`, `biological sex`, `sex`, or `gender`.
   - Consequently, lines such as `Age: 45 years` and `Biological Sex: Male` in uploaded PDFs or pasted report text were parsed as biomarker observations with `raw_value=45` / `None`, generating `UNKNOWN_BIOMARKER` diagnostics and inflating `raw_observations` counts, while `PatientContext` remained `age_years=None` / `gender=None` (causing `eGFR` and `uACR` to evaluate as `INCONCLUSIVE`).

2. **Missing Document Demographic Propagation:**
   - `ExtractionResult` (both Pydantic and fallback dataclass in `clinical_engine/domain/schemas.py`) lacked a dedicated `extracted_patient_context` field, so `CompositeReportExtractor`, `PDFTextExtractor`, and `ImageOCRExtractor` had no structured channel to pass extracted demographics to `/analyze-document` (`website/app.py`) or `/analyze` (`clinical_engine/pipeline/engine.py`).

3. **Presentation Wording Clarity:**
   - `cholesterol_total` displayed `Reference Range: 100 - 200 mg/dL` instead of distinguishing the desirable target (`Desirable Target: < 200 mg/dL`) from a universal biological limit, and `website/script.js` labeled elevated Total Cholesterol identically to other high findings rather than `Above Desirable Target`.
   - `risk_description` in `engine.py` did not explicitly frame the numeric score as a rule-based summary, and `website/index.html` summary chips needed clear labels (`Detected`, `Normal`, `Flagged`, `Critical`).

---

## 2. Changes Implemented

### 2.1 Demographic Extraction & Ingestion Isolation
- **`clinical_engine/domain/schemas.py`**:
  - Added `extracted_patient_context: Optional[Dict[str, Any]] = None` to both the Pydantic and fallback dataclass definitions of `ExtractionResult`.
- **`clinical_engine/pipeline/parser.py`**:
  - Extended `METADATA_LABELS_PATTERN` with `age`, `patient\s*age`, `biological\s*sex`, `sex`, and `gender`.
  - Added `extract_patient_demographics(text)` supporting:
    - Age forms: `Age: 45 years`, `Age: 45 Y`, `Patient Age: 45`, `45 years old`, enforcing the existing `18–120` adult validation bounds and detecting within-document conflicts. Unrelated numbers are never inferred as age; out-of-range/missing ages remain `UNKNOWN`.
    - Biological sex forms: `Biological Sex: Male|Female`, `Sex: Male|Female`, `Gender: Male|Female`, without inferring sex from patient names or unrelated text.
    - Preserves source line numbers and raw text provenance.
  - Updated `CompositeReportExtractor.extract_result` to attach `extracted_patient_context` and `ClinicalReportParser.parse_text` to skip demographic metadata lines so they never enter biomarker observation lists or trigger `UNKNOWN_BIOMARKER`.
- **`clinical_engine/pipeline/pdf_extractor.py` & `clinical_engine/pipeline/ocr_extractor.py`**:
  - Propagated `extracted_patient_context` into the returned `ExtractionResult` (guarding `all_page_texts` entries with `isinstance(raw_p_txt, str)` after successful page extraction so partial-page failures do not raise `TypeError`).

### 2.2 PatientContext Precedence & Conflict Handling
- **`website/app.py` (`process_document_upload` / `POST /analyze-document`)** and **`clinical_engine/pipeline/engine.py` (`analyze_report` / `POST /analyze`)**:
  - Implemented strict precedence:
    1. Explicit user-entered `PatientContext` (`age_years`, `gender`).
    2. Explicitly extracted document context when the user-entered field is missing.
    3. `INCONCLUSIVE` when required context is missing, invalid (`age < 18` or `age > 120`), or conflicting between UI input and document-extracted demographics.
  - Added `[CONTEXT CONFLICT]` guard: conflicting UI vs. document age or biological sex is never silently overridden; affected findings are marked `INCONCLUSIVE` and the conflict is surfaced in `clinical_narrative`.
  - Exposed `"extracted_patient_context": doc_ctx` in `/analyze-document` JSON responses while keeping biomarker extraction counts strictly separate from demographic context.

### 2.3 Presentation Wording Review (Zero CSS/Layout Changes)
- **`clinical_engine/pipeline/engine.py`**:
  - Updated `cholesterol_total` `reference_range_text` to `Desirable Target: < 200 mg/dL` with a non-diagnostic `clinical_note` distinguishing desirable targets from universal biological limits.
  - Updated `risk_description` framing to `Rule-Based Summary: ...`.
- **`website/script.js`**:
  - Updated `cholesterol_total` `displayStatus` to `'Above Desirable Target'`.
- **`website/index.html`**:
  - Updated summary counter labels to `Detected`, `Normal`, `Flagged`, and `Critical` without modifying CSS, colors, layout, spacing, or typography.

---

## 3. Regression Tests Added

- Created **`tests/test_phase_4_2_4_6_2_demographic_context.py`** (`4` tests):
  1. `test_01_age_and_biological_sex_extraction_forms` — Verifies `Age: 45 years`, `Age: 45 Y`, `Patient Age: 45`, `45 years old`, `Biological Sex`, `Sex`, `Gender`, out-of-range age rejection, and no inference from unrelated numbers/names.
  2. `test_02_synthetic_pdf_extracts_age_and_sex_without_unknown_biomarker_and_evaluates_kidney` — Verifies a synthetic PDF with `Age: 45 years` and `Biological Sex: Male` produces zero `UNKNOWN_BIOMARKER` warnings, populates `extracted_patient_context`, and evaluates `eGFR` (`82`, `G2`) and `uACR` (`18 mg/g`, `A1`).
  3. `test_03_missing_invalid_and_conflicting_demographics_remain_inconclusive` — Verifies missing age, missing sex, invalid age (`12`), conflicting UI vs. PDF age, and conflicting UI vs. PDF biological sex remain `INCONCLUSIVE` and surface `[CONTEXT CONFLICT]`.
  4. `test_04_analyze_text_parity_and_presentation_wording` — Verifies `/analyze` text parity, `Desirable Target: < 200 mg/dL` for `cholesterol_total`, `Rule-Based Summary` framing, and `website/index.html` counter labels.

---

## 4. Validation Results (Post-Final Edit)

| Check | Command | Result |
|---|---|---|
| Targeted regression tests | `.\.venv\Scripts\python.exe -m unittest -v tests.test_phase_4_2_4_6_2_demographic_context tests.test_end_to_end_finding_corrections` | **7 / 7 OK** (`0.264s`) |
| PDF extractor tests | `.\.venv\Scripts\python.exe -m unittest -v tests.test_phase_3_pdf_extractor` | **15 / 15 OK** (`1.900s`) |
| Full backend test suite | `.\.venv\Scripts\python.exe -m unittest discover -v tests` | **305 / 305 OK** (`50.234s`) |
| Phase 2 reference data validator | `.\.venv\Scripts\python.exe scripts/validate_phase_2.py` | **PASS** (`31 / 31` biomarkers, `0` errors, `0` warnings) |
| Python dependency check | `.\.venv\Scripts\python.exe -m pip check` | **PASS** (`No broken requirements found.`) |
| Frontend production build | `npx vite build website` | **PASS** (`5 modules transformed`, `website/dist/index.html 44.49 kB`, `website/dist/assets/index-C7aEcHAJ.css 28.83 kB`, `website/dist/assets/index-CSGFmFbD.js 26.25 kB`, `188ms`) |

---

## 5. Verdict

**PASS** — Patient age and biological sex are extracted from uploaded reports and pasted text without generating `UNKNOWN_BIOMARKER` warnings, propagated into `PatientContext` with strict user-precedence and conflict-safety guarantees, and all 305 backend tests, Phase 2 validation, `pip check`, and Vite production build pass.
