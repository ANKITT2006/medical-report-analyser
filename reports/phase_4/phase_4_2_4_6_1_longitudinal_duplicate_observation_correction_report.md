# MediPulse AI — Phase 4.2.4.6.1 Longitudinal Duplicate Observation Correction Report

**Phase:** 4.2.4.6.1  
**Status:** Complete  
**Final Verdict:** **PASS**

---

## 1. Root Cause Analysis

In `clinical_engine/storage/repository.py` (`SQLClinicalRepository.add_longitudinal_kidney_observation`), duplicate detection previously gated both fingerprint determinism and lookup on `source_document_ref`:
1. When `source_document_ref` was absent (such as repeated saves from `website/script.js`'s `saveCurrentKidneyFindingsToCase()`), `dedup_fingerprint` was hashed from `obs_id` (a fresh random `uuid4()` on every call) rather than the observation content.
2. The `SELECT ... WHERE case_id = ? AND dedup_fingerprint = ?` check only executed `if src_doc_ref:`.
3. Consequently, submitting the same report findings (`eGFR 56`, `uACR 52 mg/g` on `2026-11-02`) 3 times produced `8` total rows (`3` copies each of the `2026-11-02` observations) instead of `4`.

---

## 2. Changes Implemented

1. **`clinical_engine/storage/repository.py` (`add_longitudinal_kidney_observation`):**
   - Replaced the `obs_id`-seeded fallback with a deterministic content-based SHA-256 fingerprint over `(case_id, metric_id, val, eff_unit, specimen_date, report_date, source_loinc_code, resolved_loinc_code, source_document_ref)` and executed the duplicate lookup unconditionally unless `allow_same_day_distinct` is explicitly `True`.
   - Repeated submissions of the same findings (with or without `source_document_ref`) return `(existing_record, "DUPLICATE_OBSERVATION")` with `duplicate_detected = True`, preventing duplicate insertion and chronicity/trend inflation.
   - Genuinely distinct same-day measurements with distinct `source_document_ref` values (e.g., `"lab-pdf-001"` vs `"lab-pdf-002"`, `"repeat-evening-draw"`) or explicit `allow_same_day_distinct=True` continue to be stored as separate observations.
   - Existing database records are preserved without automatic deletion.
2. **`website/script.js` (`saveCurrentKidneyFindingsToCase`):**
   - Updated the post-save toast message to display `(<N> duplicate skipped)` when `data.duplicate_count > 0`, without altering CSS or layout.
3. **`tests/test_phase_4_2_4_5_longitudinal_kidney.py`:**
   - Added `test_05_repeated_submissions_without_doc_ref_are_idempotent_and_distinct_same_day_preserved` reproducing the exact `2026-08-01` + `3x 2026-11-02` scenario (verifying `4` stored observations instead of `8`, `abnormal_dated_count == 2`, `span_days == 93`) and verifying distinct same-day observations with distinct `source_document_ref` are preserved (`5` total).

---

## 3. Actual Verification & Test Results

- **Targeted Longitudinal & E2E Suites (`tests.test_phase_4_2_4_5_longitudinal_kidney`, `tests.test_end_to_end_finding_corrections`):**
  - `Ran 8 tests in 1.203s — OK`
- **Full Backend `unittest` Suite (`.\.venv\Scripts\python.exe -m unittest discover -v tests`):**
  - `Ran 301 tests in 165.609s — OK` (exit code `0`, `0` failures, `0` errors, `0` skipped)
- **SQLite Integrity Check (`PRAGMA integrity_check`):** `ok`
- **Frontend Production Build (`npx vite build website`):** `5 modules transformed`, `website/dist/index.html 44.50 kB`, `website/dist/assets/index-CaJZet4C.js 26.21 kB`, `built in 494ms`
