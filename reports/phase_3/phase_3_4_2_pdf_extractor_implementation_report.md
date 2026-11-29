# MEDIPULSE AI — STEP 3.4.3
## IMAGE OCR & SCANNED PDF EXTRACTION IMPLEMENTATION

The following dependencies are installed and verified:

- rapidocr==3.10.0
- onnxruntime==1.32.0
- opencv-python-headless==5.1.0.95
- Pillow==13.0.0
- pdfplumber==0.11.10
- pypdfium2==5.15.2

The actual OCR model sessions were verified to use CPUExecutionProvider only.

Implement Step 3.4.3 now.

Project root:

`C:\Users\Ankit's_YOGA\Desktop\report_analyser\medical-report-analyser\`

## 1. Inspect existing architecture

Inspect:

- `clinical_engine/pipeline/document_detector.py`
- `clinical_engine/pipeline/pdf_extractor.py`
- `clinical_engine/pipeline/parser.py`
- `clinical_engine/domain/schemas.py`
- `clinical_engine/pipeline/normalizer.py`
- Existing document extraction tests.

Reuse existing contracts and architecture.

Do not duplicate schemas, detectors, parsers or normalization logic.

## 2. Implement the OCR extractor

Create:

`clinical_engine/pipeline/ocr_extractor.py`

Implement an `ImageOCRExtractor` using the installed RapidOCR package.

Requirements:

- Accept validated image content through existing document contracts.
- Use Pillow for image decoding and preprocessing.
- Correct EXIF orientation.
- Handle RGB, grayscale and supported image modes safely.
- Use the already-installed local RapidOCR models.
- Explicitly configure CPUExecutionProvider.
- Verify the actual ONNX sessions use CPUExecutionProvider only.
- Do not use AzureExecutionProvider or remote OCR services.
- Do not make network calls.
- Preserve raw recognized text.
- Preserve OCR detection confidence scores in the range [0.0, 1.0].
- Preserve source filename and document ID.
- Keep diagnostics separate from observations.

## 3. OCR confidence gate

Define a configurable setting:

`MIN_OCR_CONFIDENCE = 0.85`

This is a provisional technical extraction-quality threshold, NOT a clinical threshold or guarantee of OCR correctness.

Requirements:

- Preserve the actual OCR confidence score.
- Observations below the configured threshold must never be represented as successfully parsed, trusted numeric observations.
- Low-confidence output must produce an explicit `LOW_OCR_CONFIDENCE` diagnostic.
- Preserve the raw OCR text and source location in the extraction result.
- Never silently correct ambiguous characters such as O/0, l/1, or u/µ.
- Do not invent confidence values.
- If the confidence cannot be mapped reliably to the observation, do not mark that observation trusted.

For observations composed from multiple OCR lines, use the lowest confidence among all source lines contributing to that observation.

Do not average confidence values to conceal a weak source line.

Document that 0.85 is provisional and requires future calibration against representative real-world documents.

## 4. Route OCR through Phase 3.2

Use the existing `CompositeReportExtractor`.

Requirements:

- Preserve recognized line order.
- Preserve page and line locations.
- Preserve exact raw text.
- Attach `extraction_method="RAPIDOCR"`.
- Attach actual extraction confidence to observations.
- Keep OCR diagnostics separate from extracted observations.
- Do not create artificial biomarker observations from headings, footers, logos or unrelated text.
- If table structure cannot be reliably reconstructed from OCR bounding boxes, preserve text and emit a diagnostic instead of inventing rows or columns.

## 5. Integrate scanned PDF page OCR

Modify `clinical_engine/pipeline/pdf_extractor.py` only where necessary.

When a PDF page is detected as scanned/image-only:

1. Render that specific page using the already-installed pypdfium2 package.
2. Keep the rendering memory-bounded.
3. Pass the rendered image to the OCR extractor.
4. Preserve the original PDF page number.
5. Merge OCR observations and diagnostics with the existing PDF extraction result.
6. Preserve successful digital text extraction from other pages.
7. Return `PARTIAL_SUCCESS` when some pages succeed and others fail.
8. Never silently return `SUCCESS_EMPTY` when a page requires OCR but OCR fails.

Do not re-OCR pages that already contain usable digital text.

## 6. Image and OCR safety

- Reuse the existing 10 MB upload limit.
- Reuse the existing 40-million-pixel image limit.
- Reject malformed or unsupported image data.
- Handle decompression-bomb warnings and errors.
- Process pages/images individually to avoid excessive memory consumption.
- Do not save original patient documents unnecessarily.
- Do not log extracted patient information.
- Do not send files or text to external services.

## 7. Required tests

Add focused tests covering:

1. PNG OCR extraction.
2. JPEG OCR extraction.
3. EXIF orientation handling.
4. Grayscale image handling.
5. Actual confidence preservation.
6. Low-confidence rejection and diagnostics.
7. Multiple-line confidence aggregation.
8. Ambiguous OCR character preservation.
9. Parser integration through Phase 3.2.
10. Source-location preservation.
11. Scanned PDF page rendering and OCR integration.
12. Correct original PDF page numbering.
13. Mixed digital-text and scanned-page PDF.
14. Partial success when one OCR page fails.
15. OCR engine initialization failure.
16. CPU-only execution provider enforcement.
17. No network or remote OCR dependency.
18. No invented observations or units.

Use generic technical text fixtures and controlled mocks where needed. Do not create fabricated patient reports or medical reference values.

## 8. Verification

Run:

`python -m unittest discover -v tests`

Run:

`python scripts/validate_phase_2.py`

Run:

`python -m pip check`

Verify actual ONNX session providers after OCR inference.

Report actual:
- Test count.
- Failures.
- Errors.
- Exit codes.
- OCR confidence test results.
- CPU execution provider evidence.

## 9. Deliverable

Create:

`reports/phase_3_4_3_ocr_implementation_report.md`

Include:
- OCR architecture.
- Image preprocessing.
- Scanned PDF integration.
- Confidence-gating behavior.
- Source-location handling.
- Error and diagnostic handling.
- Files created and modified.
- Test results.
- Known limitations.
- Remaining work.

## STRICT RESTRICTIONS

- Do not install or upgrade dependencies.
- Do not download models.
- Do not use external OCR APIs.
- Do not modify frontend or backend routes.
- Do not modify Phase 2 reference data, thresholds or conversion factors.
- Do not modify Phase 3.3 normalization logic.
- Do not change Phase 3.4.1 detector behavior.
- Do not perform Git operations.
- Do not start Step 3.4.4.

Complete OCR extraction and scanned-PDF integration only.# MEDIPULSE AI — STEP 3.4.2 IMPLEMENTATION REPORT
## PDF TEXT EXTRACTION & PAGE-LEVEL SOURCE TRACKING

**Date**: 2026-11-26  
**Project**: MediPulse AI — Medical Report Analyzer  
**Project Root**: `C:\Users\Ankit's_YOGA\Desktop\report_analyser\medical-report-analyser\`  
**Phase**: Phase 3 — Data Ingestion & Unit Normalization Pipeline  
**Subphase**: 3.4.2 — PDF Text Extraction & Page-Level Source Tracking  

---

## 1. EXECUTIVE SUMMARY

Step 3.4.2 has been implemented in `clinical_engine/pipeline/pdf_extractor.py` (`PDFTextExtractor`) using `pdfplumber==0.11.10`. It accepts validated PDF payloads via `RawDocumentInput`, verifies format/size through Phase 3.4.1 `DocumentFormatDetector`, extracts digital tables and layout-preserving text page-by-page, routes content through Phase 3.2 `CompositeReportExtractor`, preserves 1-based `SourceLocation.page_number` and line/row coordinates, deduplicates overlapping text/table observations per page, and enforces explicit diagnostics for scanned, encrypted, corrupted, blank, and >50-page PDFs.

All **171 unit tests** (156 existing + 15 `TestPhase3PDFExtractor` tests) pass with 0 failures and 0 errors, `scripts/validate_phase_2.py` exits with code 0, and `pip check` reports no broken requirements.

---

## 2. FILES CREATED & INSPECTED

### Files Created
- `clinical_engine/pipeline/pdf_extractor.py` — `PDFTextExtractor`, `MAX_PDF_PAGES = 50`, `MIN_TEXT_CHARS_FOR_NON_SCANNED = 20`.
- `tests/test_phase_3_pdf_extractor.py` — 15 focused tests using in-memory technical PDF fixtures and controlled mocks.
- `reports/phase_3_4_2_pdf_extractor_implementation_report.md` — This implementation report.

### Existing Modules Reused (Unmodified)
- `clinical_engine/pipeline/document_detector.py` (`DocumentFormatDetector`)
- `clinical_engine/pipeline/parser.py` (`CompositeReportExtractor`)
- `clinical_engine/domain/schemas.py` (`RawDocumentInput`, `ExtractionResult`, `ExtractionDiagnostic`, `ExtractionStatus`, `SourceLocation`, `RawObservation`, `DocumentFormat`)

---

## 3. ARCHITECTURE & PDFPLUMBER INTEGRATION

### 3.1 Extraction Flow
1. **Input & Format Verification**:
   - `PDFTextExtractor.extract_result(doc_input)` delegates first to `DocumentFormatDetector.detect(doc_input)`.
   - Non-PDF or invalid/oversized payloads fail safely without opening `pdfplumber`.
   - `WARNING` diagnostics (such as `EXTENSION_CONTENT_MISMATCH` or `MIME_CONTENT_MISMATCH`) are carried forward, while the pre-parse `INFO` note `PDF_CANDIDATE_NOT_STRUCTURALLY_VALIDATED` is superseded by actual `pdfplumber.open()` structural parsing.
2. **In-Memory PDF Opening & Guardrails**:
   - Opens `io.BytesIO(raw_bytes)` with `pdfplumber.open(...)`.
   - Rejects 0-page PDFs (`EMPTY_PDF`) and PDFs exceeding `MAX_PDF_PAGES = 50` (`PDF_PAGE_LIMIT_EXCEEDED`, `ExtractionStatus.FAILED`) without silent truncation.
3. **Page-by-Page Table & Layout Extraction (`_extract_single_page`)**:
   - **Tables (`page.extract_tables()`)**: Serializes extracted cells into TSV rows (preserving empty cells without inventing values/units) and routes through `CompositeReportExtractor.extract_result(..., DocumentFormat.TSV)`. Missing-header diagnostics from unrelated non-lab bordered PDF boxes (`MISSING_BIOMARKER_HEADER`, `MISSING_RESULT_COLUMN` when `observations` is empty) are ignored so metadata boxes do not block valid page text; ambiguous headers (`AMBIGUOUS_RESULT_HEADER`) and row errors are preserved.
   - **Layout Text (`page.extract_text(layout=True)`)**: Routes page text through `CompositeReportExtractor.extract_result(..., DocumentFormat.PLAIN_TEXT)`.
   - **Per-Page Deduplication**: Tracks `(raw_label.strip().lower(), raw_value_text.strip(), (raw_unit or "").strip())` per page — preserving exact case-sensitive `raw_unit` identity so SI-prefix-distinct units (`M/uL` vs `m/uL`) never collapse — while deduplicating identical `(label, value, exact_unit)` pairs extracted by both `extract_tables()` and `extract_text(layout=True)` on the same page (with table extraction taking precedence). Cross-page observations are preserved independently.
4. **Source-Location & Clinical Integrity**:
   - Attaches 1-based `SourceLocation.page_number` to every `RawObservation` and `ExtractionDiagnostic` while preserving `line_number`, `row_number`, `column_number`, and `column_name`.
   - Keeps `extraction_confidence = None` on all digital PDF observations (no artificial confidence scores).
   - Never infers missing units, coerces qualitative text, or performs Phase 3.3 normalization / Phase 2 clinical interpretation.

### 3.2 Failure & Diagnostic Handling
| Condition | Diagnostic Code | ExtractionStatus | Notes |
| :--- | :--- | :--- | :--- |
| Encrypted / password-protected PDF | `ENCRYPTED_PDF` | `FAILED` | Catches `PDFPasswordIncorrect`, `PDFEncryptionError` |
| Malformed / corrupted PDF | `CORRUPTED_PDF` | `FAILED` | Catches `PDFSyntaxError`, `OSError`, `ValueError`; no raw bytes leaked |
| 0-page PDF | `EMPTY_PDF` | `FAILED` | Explicit error diagnostic |
| Page count > 50 | `PDF_PAGE_LIMIT_EXCEEDED` | `FAILED` | Rejected without silent truncation |
| Image-only / scanned page (`< 20` chars + embedded images) | `SCANNED_PAGE_OCR_REQUIRED` | `FAILED` (or `PARTIAL_SUCCESS` if other pages succeed) | Never silently returns `SUCCESS_EMPTY` |
| Single page runtime failure | `PDF_PAGE_EXTRACTION_FAILED` | `PARTIAL_SUCCESS` / `FAILED` | Other valid pages continue extracting |
| Blank digital PDF (no images, no text) | `PDF_NO_EXTRACTABLE_TEXT` (`INFO`) | `SUCCESS_EMPTY` | Distinguishes blank digital PDF from scanned PDF |

---

## 4. TEST EVIDENCE & VERIFICATION RESULTS

### 4.1 Step 3.4.2 Unit Tests (`tests/test_phase_3_pdf_extractor.py`)
All 15 tests executed and passed:
1. `test_1_single_page_pdf_extraction` — `ok`
2. `test_2_multi_page_extraction_with_page_numbers` — `ok`
3. `test_3_layout_preserving_text_extraction` — `ok`
4. `test_4_generic_table_extraction` — `ok`
5. `test_5_routing_through_phase_3_2_parser` — `ok`
6. `test_6_duplicate_prevention_between_text_and_table_extraction` — `ok`
7. `test_7_blank_pdf_handling` — `ok`
8. `test_8_image_only_scanned_page_ocr_required_diagnostic` — `ok`
9. `test_9_encrypted_pdf_handling` — `ok`
10. `test_10_corrupted_pdf_handling` — `ok`
11. `test_11_page_limit_enforcement` — `ok`
12. `test_12_partial_extraction_when_one_page_fails` — `ok`
13. `test_13_source_location_preservation` — `ok`
14. `test_14_no_fabricated_observations_or_inferred_units` — `ok`
15. `test_15_unit_safe_deduplication_preserves_M_ul_vs_m_ul` — `ok`

### 4.2 Full Regression Suite (`python -m unittest discover -v tests`)
- **Total Tests Executed**: **171** (156 existing + 15 `TestPhase3PDFExtractor` tests)
- **Failures**: **0**
- **Errors**: **0**
- **Execution Time**: `2.217s`
- **Exit Code**: **0**

### 4.3 Phase 2 Canonical Validator (`python scripts/validate_phase_2.py`)
- **Total Canonical Biomarkers Cataloged**: `20 / 20`
- **Total Unique LOINC Codes (LOINC 2.83)**: `20 / 20`
- **Total Errors Found**: `0`
- **Total Warnings**: `0`
- **Exit Code**: `0`

### 4.4 Dependency Health (`python -m pip check`)
- **Output**: `No broken requirements found.`
- **Exit Code**: `0`

---

## 5. KNOWN LIMITATIONS & REMAINING WORK

- **Scanned PDFs / Images (Step 3.4.3)**: Image-only PDF pages and image uploads (`PNG`/`JPEG`) are flagged (`SCANNED_PAGE_OCR_REQUIRED`) and cannot be OCR-extracted until an OCR engine is approved and implemented in Step 3.4.3.
- **Borderless Multi-Column PDFs**: Borderless tables rely on `pdfplumber.extract_text(layout=True)` preserving >=2 spaces between columns for `ColumnarTableStrategy`.
- **Frontend & Backend Upload Integration (Step 3.4.4)**: `website/script.js` and `website/app.py` remain untouched until Step 3.4.4.
