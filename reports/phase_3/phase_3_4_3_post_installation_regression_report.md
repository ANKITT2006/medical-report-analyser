# MEDIPULSE AI — STEP 3.4.3 POST-INSTALLATION REGRESSION REPORT
## RAPIDOCR & ONNX RUNTIME COMPATIBILITY & CPU-ONLY EXECUTION VERIFICATION

**Date**: 2026-11-28  
**Project**: MediPulse AI — Medical Report Analyzer  
**Project Root**: `C:\Users\Ankit's_YOGA\Desktop\report_analyser\medical-report-analyser\`  
**Phase**: Phase 3 — Data Ingestion & Unit Normalization Pipeline  
**Subphase**: 3.4.3 — Post-Installation Regression & Local CPU-Only OCR Verification  

---

## 1. INSTALLED ENVIRONMENT VERIFIED

Active interpreter: `C:\Users\Ankit's_YOGA\AppData\Local\Programs\Python\Python313\python.exe`

| Package | Verified Version | Status |
| :--- | :--- | :--- |
| `Python` | `3.13.7` | Active project interpreter |
| `rapidocr` | `3.10.0` | Installed & verified |
| `onnxruntime` | `1.32.0` | Installed & verified |
| `opencv-python-headless` | `5.1.0.95` | Installed & verified (no `opencv-python` conflict) |
| `numpy` | `2.4.2` | Unchanged |
| `Pillow` | `13.0.0` | Unchanged |
| `pdfplumber` | `0.11.10` | Unchanged |

### Dependency Health (`python -m pip check`)
- **Output**: `No broken requirements found.`
- **Exit Code**: `0`

---

## 2. EXISTING REGRESSION SUITE & PHASE 2 VALIDATOR

### 2.1 Full Unit Test Suite (`python -m unittest discover -v tests`)
- **Total Tests Executed**: **171**
  - `tests/test_canonical_phase_2.py`: 38 tests — **PASS**
  - `tests/test_clinical_engine.py`: 6 tests — **PASS**
  - `tests/test_phase_3_contracts.py`: 16 tests — **PASS**
  - `tests/test_phase_3_document_detector.py`: 14 tests — **PASS**
  - `tests/test_phase_3_extractors.py`: 39 tests — **PASS**
  - `tests/test_phase_3_normalization.py`: 43 tests — **PASS**
  - `tests/test_phase_3_pdf_extractor.py`: 15 tests — **PASS**
- **Failures**: `0`
- **Errors**: `0`
- **Execution Time**: `1.036s`
- **Exit Code**: `0`

### 2.2 Phase 2 Canonical Schema & Reference Validator (`python scripts/validate_phase_2.py`)
- **Total Canonical Biomarkers Cataloged**: `20 / 20`
- **Total Unique LOINC Codes (LOINC 2.83)**: `20 / 20`
- **Total Reference Intervals Validated**: `26`
- **Total Diagnostic Cutoffs Validated**: `22`
- **Total Critical Limits Validated**: `12`
- **Total Treatment Targets Documented**: `9`
- **Total Risk Classification Tiers**: `28`
- **Total Errors Found**: `0`
- **Total Warnings**: `0`
- **Exit Code**: `0`

---

## 3. LOCAL CPU-ONLY ONNX RUNTIME SESSION VERIFICATION

While `onnxruntime.get_available_providers()` lists `['AzureExecutionProvider', 'CPUExecutionProvider']`, actual inference sessions created by `RapidOCR` were explicitly constrained to CPU-only execution (`use_dml=False`, `use_cuda=False`, `use_cann=False`, `use_coreml=False`) and inspected via `.session.session.get_providers()` after running inference inside the network-isolated sandbox:

| RapidOCR Model Stage | Local ONNX Model File | Actual Session Providers (`get_providers()`) |
| :--- | :--- | :--- |
| Text Detection (`text_det`) | `PP-OCRv6_det_small.onnx` | `['CPUExecutionProvider']` |
| Text Orientation (`text_cls`) | `ch_ppocr_mobile_v2.0_cls_mobile.onnx` | `['CPUExecutionProvider']` |
| Text Recognition (`text_rec`) | `PP-OCRv6_rec_small.onnx` | `['CPUExecutionProvider']` |

- **AzureExecutionProvider / Remote Providers**: **Not used** in any session.
- **Network Calls**: **None** (executed inside the network-isolated sandbox using bundled local models only).

### Offline OCR Smoke Test
- **Input**: In-memory 700x120 RGB Pillow image containing `"MEDICAL DOCUMENT OCR TEST"`.
- **Recognized Text (`res.txts`)**: `('MEDICAL DOCUMENT OCR TEST',)`
- **Confidence Score (`res.scores`)**: `(0.98017,)`
- **Exit Code**: `0`

---

## 4. CONCLUSION & RESTRICTIONS COMPLIANCE

- **Compatibility Issues**: **None (0)**.
- **Restrictions Honored**: No packages were installed/upgraded, no source code or tests were modified, OCR extraction has not been implemented yet, and no Git operations were performed.
