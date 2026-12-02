# MediPulse AI — Phase 4.2.2 Post-Implementation Clinical Evidence & Safety Audit

**Audit Date:** 2026-12-02  
**Audit Mode:** Read-Only Post-Implementation Audit (Zero Source Code or Production DB Modifications)  
**Final Verdict:** **PASS WITH LIMITATIONS**

---

## 1. Executive Summary

This post-implementation audit evaluates the clinical evidence, provenance, copyright/reuse terms, protocol execution safety, SQLite database idempotency, and regression test coverage introduced in Phase 4.2.2 (`lft_reference.json`, `thyroid_reference.json`, `repository.py`, `seed_clinical_data.py`, `validate_phase_2.py`, `test_phase_4_2_2_clinical_expansion.py`).

- **Clinical & Technical Soundness:** All 7 new biomarkers (`alt_sgpt`, `ast_sgot`, `alp`, `bilirubin_total`, `albumin`, `tsh`, `free_t4`) carry verified LOINC 2.83 codes, zero fabricated diagnostic thresholds or critical limits, and idempotent database seeding (`PRAGMA integrity_check = ok`).
- **Key Limitations Requiring Attention:**
  1. **Unresolved Source Reuse Permissions:** Numeric intervals sourced from MedlinePlus Medical Encyclopedia (`A.D.A.M.`, © Ebix, Inc.) and `ABIM Laboratory Test Reference Ranges` are copyright-protected without an open redistribution/AI-system license.
  2. **ALP Interval Discrepancy:** `lft_reference.json` uses `20–130 U/L` (from MedlinePlus combined *Liver function tests* `003436.htm`), whereas the analyte-specific MedlinePlus *ALP - blood test* article (`003470.htm`, updated May 2025) lists `40–129 IU/L`.
  3. **Imprecise `publication_year` Metadata:** All 7 new biomarkers record `publication_year: 2024` rather than verified article/edition dates (e.g., MedlinePlus `003470.htm` May 2025; ABIM January 2026).
  4. **Test Coverage Gaps:** Missing unit-conversion tests (`ALP` `IU/L`/`ukat/L`, `AST` `ukat/L`, `ALT` `IU/L`), `AST`-triggered and `LOW TSH`-triggered protocol tests, repeat-seeding idempotency tests, and missing-demographic tests.

---

## 2. Investigation A — ALP Interval Provenance (`20–130 U/L` vs `40–129 IU/L`)

- **Selected Interval in `datasets/reference_data/lft_reference.json`:** `20.0 – 130.0 U/L` (`NOT_PREGNANT` General Adult, 18–120).
- **Exact Supporting Source:** NLM MedlinePlus Medical Encyclopedia — *Liver function tests* (`https://medlineplus.gov/ency/article/003436.htm`), which lists `20 to 130 U/L` (`0.33 to 2.17 ukat/L`) in its combined panel summary.
- **Comparison with Individual MedlinePlus ALP Article:** The standalone MedlinePlus Medical Encyclopedia entry *ALP - blood test* (`https://medlineplus.gov/ency/article/003470.htm`, updated May 2025) lists **`40 to 129 IU/L`** (`0.68 to 2.19 ukat/L`, noting older revisions cited `44 to 147 IU/L` and that values vary by laboratory, age, and pregnancy).
- **Assessment:** The `20–130 U/L` interval is genuinely traceable to `003436.htm` and `interval_context_note` discloses the `40–129 IU/L` variation, so it is **not** fabricated. However, `003470.htm` (May 2025) is the newer, analyte-specific source; this discrepancy should be resolved or explicitly reconciled if standardizing on analyte-specific entries.

---

## 3. Investigation B — Per-Biomarker Provenance Verification

| `metric_id` | Interval (`NOT_PREGNANT`, `18+`) | LOINC (2.83) | Recorded Source & URL | Verified Source Findings & Discrepancies |
| :--- | :---: | :---: | :--- | :--- |
| `alt_sgpt` | `4.0 – 36.0 U/L` | `1742-6` | NLM MedlinePlus (`003473.htm`, `year: 2024`) | Matches MedlinePlus *ALT blood test* (`4–36 U/L`, `0.07–0.60 ukat/L`). `publication_year` is generic (`2024`). |
| `ast_sgot` | `8.0 – 33.0 U/L` | `1920-8` | NLM MedlinePlus (`003472.htm`, `year: 2024`) | Matches MedlinePlus *AST blood test* (`8–33 U/L`, `0.13–0.55 ukat/L`). `publication_year` is generic (`2024`). |
| `alp` | `20.0 – 130.0 U/L` | `6768-6` | NLM MedlinePlus (`003436.htm`, `year: 2024`) | Matches `003436.htm` (*Liver function tests*); differs from `003470.htm` (*ALP - blood test*, May 2025: `40–129 IU/L`). |
| `bilirubin_total` | `0.1 – 1.2 mg/dL` | `1975-2` | NLM MedlinePlus (`003479.htm`, `year: 2024`) | Matches MedlinePlus *Bilirubin blood test* (`0.1–1.2 mg/dL`, `1.71–20.5 umol/L`). `publication_year` is generic (`2024`). |
| `albumin` | `3.4 – 5.4 g/dL` | `1751-7` | NLM MedlinePlus (`003436.htm`, `year: 2024`) | Matches MedlinePlus *Liver function tests* (`3.4–5.4 g/dL`, `34–54 g/L`). Dedicated article `003480.htm` / `lab-tests/albumin-blood-test/` also exists. |
| `tsh` | `0.4 – 4.8 uIU/mL` | `3016-3` | NLM MedlinePlus (`003684.htm`, `year: 2024`) | Matches MedlinePlus *TSH test* (`0.4–4.8 uU/mL`). `publication_year` is generic (`2024`). |
| `free_t4` | `0.8 – 1.8 ng/dL` | `3024-7` | ABIM (`laboratory-reference-ranges.pdf`, `year: 2024`) | Matches ABIM *Laboratory Test Reference Ranges* (`0.8–1.8 ng/dL`). ABIM publishes dated editions (e.g., *January 2026*); `2024` is imprecise. |

---

## 4. Investigation C — Source Terms & Programmatic Reuse Permissions

| Source | Copyright Holder | Reuse Terms & Restrictions | Programmatic Clinical Dataset Reuse Status |
| :--- | :--- | :--- | :--- |
| **LOINC 2.83** (`loinc.org/license`) | Regenstrief Institute, Inc. | Free for commercial and non-commercial clinical software/EHR systems with copyright/trademark attribution. | **PERMITTED** (with Regenstrief attribution). |
| **MedlinePlus Medical Encyclopedia** (`medlineplus.gov/ency/article/*.htm`) | **A.D.A.M., Inc.** (Ebix, Inc.) — *third-party licensed content, NOT U.S. government public domain* | Viewing permitted for personal, noncommercial use only. Duplication, republication, derivative works, automated scraping, and use in AI systems are **prohibited without prior written consent**. | **UNRESOLVED / RESTRICTED** for redistribution or commercial/public AI deployment. |
| **ABIM Laboratory Test Reference Ranges** (`abim.org`) | American Board of Internal Medicine (ABIM) | Protected under U.S. Copyright Act; provided for personal/educational exam reference. No open license for software dataset redistribution without written permission. | **UNRESOLVED / RESTRICTED** for redistribution without written permission. |

**Recommendation:** Keep these datasets strictly as educational/local-prototype reference baselines, and obtain written permission or replace intervals with open-licensed/laboratory-supplied reference tables before any public or commercial distribution.

---

## 5. Investigation D — Protocol Execution Safety Trace

Executed `DiagnosticEngine.analyze_report(..., gender="female", age=32)` against a controlled SQLite copy (`audit_temp_422.db`):

1. **Isolated Elevated ALT (`ALT: 72 U/L`):**
   - `status="success"`, `health_score=88`, `risk_level="Medium"`, `findings[0].status=ELEVATED`, `diagnostic_alerts=[]`, `critical_alert_info=None`.
   - `protocols_applied`: `["PROTO-HEPATIC-INJURY-01"]`.
   - **Safety Assessment:** Does **not** issue an autonomous diagnosis (`diagnostic_alerts=[]`, `escalation_flag=False`) and poses clinician questions (`"Would you recommend a diagnostic hepatic ultrasound...?"`). However, a single isolated mild ALT elevation triggers `PROTO-HEPATIC-INJURY-01` (`"Hepatocellular Stress & Transaminase Elevation"`) without requiring AST/ALP/bilirubin correlation or repeat confirmation.
2. **Isolated Elevated TSH (`TSH: 8.5 uIU/mL`) & Isolated Low TSH (`TSH: 0.1 uIU/mL`):**
   - Both return `status="success"`, `health_score=88`, `risk_level="Medium"`, `diagnostic_alerts=[]`, `protocols_applied=["PROTO-THYROID-DYSREG-01"]`.
   - **Safety Assessment:** Non-diagnostic (`diagnostic_alerts=[]`). Note that `physician_escalations` statically asks `"Should free T4 and free T3 levels be evaluated..."` even when `free_t4` was already included and normal in the same report.
3. **Isolated Elevated ALP (`ALP: 180 U/L`):**
   - `status="success"`, `health_score=88`, `risk_level="Medium"`, `protocols_applied=[]`, generic preventative screening prompt only.

---

## 6. Investigation E — Database Integrity & Double-Seeding Verification

Executed `seed_database(temp_db)` **twice** in sequence on `audit_temp_422.db` and inspected all 11 SQLite tables:

- **Run 1 Counts:** `lab_metrics=27`, `metric_aliases=117`, `metric_reference_intervals=33`, `metric_critical_limits=12`, `metric_diagnostic_thresholds=22`, `metric_treatment_targets=9`, `metric_risk_thresholds=28`, `metric_unit_conversions=31`, `metric_clinical_context=27`, `clinical_protocols=6`, `condition_metric_mappings=15`.
- **Run 2 Counts:** **100% identical across all 11 tables** (`IDENTICAL_AFTER_RESEED: True`).
- **`PRAGMA integrity_check`:** `ok`.
- **Implementation Review (`repository.py::ingest_canonical_reference_panels`):** Deletes child rows scoped strictly to `WHERE metric_id = ?` for each ingested metric inside the transaction before re-inserting, so unrelated metrics and `clinical_protocols` / `condition_metric_mappings` are neither deleted nor duplicated.

---

## 7. Investigation F — Regression Test Coverage Audit (`tests/test_phase_4_2_2_clinical_expansion.py`)

- **Currently Covered (7 tests):** All 27 metric registrations (`test_01`), 7 aliases (`test_02`), 6 unit conversions (`test_03`), ALT -> `PROTO-HEPATIC-INJURY-01` (`test_04`), TSH -> `PROTO-THYROID-DYSREG-01` (`test_05`), deferred `Direct Bilirubin` & `Free T3` (`test_06`), pregnancy inconclusiveness (`test_07`).
- **Identified Coverage Gaps:**
  1. Untested unit conversions: `ALP` (`IU/L`, `ukat/L`), `AST` (`ukat/L`), `ALT` (`IU/L`).
  2. Untested protocol triggers: `AST`-triggered `PROTO-HEPATIC-INJURY-01`, `LOW TSH`-triggered `PROTO-THYROID-DYSREG-01`, and `ALP`/`bilirubin_total`/`albumin` out-of-range evaluations.
  3. No automated repeat-seeding idempotency test in `tests/`.
  4. No Phase 4.2.2 test verifying LFT/Thyroid behavior when `gender` or `age_years` is omitted (`None`).
  5. No dedicated provenance/URL/year validation test for `lft_reference.json` and `thyroid_reference.json`.

---

## 8. Final Verdict

**PASS WITH LIMITATIONS**

The Phase 4.2.2 expansion is technically sound, schema-valid, idempotently seeded, and free of fabricated thresholds or autonomous diagnoses. However, **source reuse permissions** for A.D.A.M./MedlinePlus and ABIM intervals remain unresolved for public/commercial redistribution, the **ALP interval discrepancy** (`003436.htm` vs `003470.htm`) and generic `publication_year: 2024` metadata should be reconciled, and the **5 regression test gaps** above should be closed in a follow-up hardening pass.
