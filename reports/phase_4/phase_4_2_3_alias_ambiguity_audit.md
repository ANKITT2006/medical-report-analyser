# MediPulse AI — Phase 4.2.3 Alias Ambiguity Audit (`"TC"` & Peer Additions)

**Audit Date:** 2026-12-03  
**Audit Mode:** Read-Only Clinical Informatics & Architecture Audit (Zero Code, Data, or Git Modifications)  
**Target:** `"tc"` alias added to `cholesterol_total` in Phase 4.2.3, plus all peer Phase 4.2.3 alias additions

---

## 1. Executive Summary

- **Finding on `"TC"`:** `"TC"` is **ambiguous** in real-world laboratory reports. While it commonly denotes **Total Cholesterol** (`cholesterol_total`, `LOINC 2093-3`) in Lipid Profile reports, it also widely denotes **Total Count** (Total Leukocyte Count / `wbc`, `LOINC 6690-2`, often paired with `DC` = Differential Count) in Complete Blood Count (CBC) reports.
- **Resolver Context Limitation:** `CanonicalBiomarkerResolver.resolve(raw_label)` (`clinical_engine/pipeline/normalizer.py`) and `SQLClinicalRepository` (`clinical_engine/storage/repository.py`) are **context-free**: they receive only `raw_label: str` and have no access to panel headers, specimen type, sibling observations, or incoming units.
- **Safety Impact:** Existing unit validation (`ObservationNormalizer` and `DiagnosticEngine`) **prevents numerical misclassification** of `TC: 7500 /uL` as `7500 mg/dL` cholesterol (halting as `UNSUPPORTED_UNIT` / `MetricStatus.INCONCLUSIVE`), **but does not prevent semantic misidentification** (`metric_id="cholesterol_total"`, `canonical_biomarker_name="Total Cholesterol"`, `loinc_code="2093-3"`, and cholesterol reference-range text in the inconclusive output).
- **Recommendation:** **Remove `"tc"` as a global context-free alias** from `datasets/reference_data/lipid_reference.json` (while retaining unambiguous `"t. chol"` and `"t.chol"`), or implement a dedicated, regression-tested contextual resolver before supporting `"TC"`.

---

## 2. Detailed Investigation of `"TC"`

### 2.1 Does `"TC"` commonly represent Total Cholesterol?
**Yes.** In Lipid & Cardiovascular Profile reports, `TC` is a standard shorthand for **Total Cholesterol** (`cholesterol_total`, `LOINC 2093-3`), typically reported in `mg/dL` or `mmol/L` alongside `TG`, `HDL`, and `LDL`.

### 2.2 Can `"TC"` represent Total Count in CBC / laboratory reports?
**Yes.** In CBC / Hematology reports (particularly in South Asian, Indian, and general hospital pathology formats), `TC` is a standard abbreviation for **Total Count** (Total Leukocyte / White Blood Cell Count, `wbc`, `LOINC 6690-2`), commonly paired with `DC` (Differential Count) and reported in `/uL`, `/mm3`, `/cumm`, `K/uL`, `10*3/uL`, or `10*9/L`.

### 2.3 Does `CanonicalBiomarkerResolver` have access to panel, specimen, or surrounding label context?
**No.** Inspected implementation:
- `CanonicalBiomarkerResolver.resolve(self, raw_label: str)` (`clinical_engine/pipeline/normalizer.py` lines 61–128) accepts only `raw_label: str` and queries `lab_metrics` and `metric_aliases` using `LOWER(alias) = ?`. It has no access to:
  - Panel or section headers (e.g., `LIPID PROFILE` vs. `COMPLETE BLOOD COUNT`),
  - Specimen metadata (`Serum/Plasma` vs. `Whole Blood`),
  - Sibling observations in the same report (e.g., `LDL`/`HDL`/`TG` vs. `Hemoglobin`/`Platelets`/`DC`), or
  - The observation's `raw_unit`.
- `SQLClinicalRepository.get_metric_reference` (lines 284–294) and `get_contextual_metric_reference` (lines 469–479) (`clinical_engine/storage/repository.py`) likewise perform context-free `LOWER(alias) = ?` lookups on `metric_aliases`.

### 2.4 Can `"TC"` safely resolve to `cholesterol_total` without contextual information?
**No.** Without panel, sibling, or unit context, `"TC"` cannot be deterministically disambiguated between `cholesterol_total` (Lipid Profile) and `wbc` (CBC Total Count). Mapping `"TC"` globally to `cholesterol_total` violates the same ambiguity-safety principle already enforced for `"Cr"` (Serum Creatinine vs. Chromium / Urine Creatinine) and generic `"Glucose"` (Fasting vs. Random).

### 2.5 Does existing unit validation prevent incorrect clinical evaluation?
**Numerical evaluation is blocked, but semantic misidentification still occurs:**
1. **When unit is `/uL`, `K/uL`, `10*3/uL`, `10*9/L`, or `/mm3`** (e.g., `TC: 7500 /uL`):
   - `CanonicalBiomarkerResolver` resolves `"TC"` to `cholesterol_total` (`standard_unit="mg/dL"`).
   - `ObservationNormalizer` (`normalizer.py` lines 484–494) and `DiagnosticEngine` (`engine.py` lines 190–204) check `metric_unit_conversions` for `cholesterol_total` (only `mmol/L` is registered). Because `/uL` is incompatible, both paths halt with `UNSUPPORTED_UNIT` / `MetricStatus.INCONCLUSIVE` and reject numerical comparison. No abnormal cholesterol flag or lipid protocol is triggered.
   - **Residual defect:** Before unit validation runs, `NormalizedObservation` and `ClinicalFinding` still tag the observation as `cholesterol_total` / `"Total Cholesterol"` (`LOINC 2093-3`), and `DiagnosticEngine` populates `reference_range_text="0.0 - 200.0 mg/dL"` (cholesterol bounds) with a misleading note that `/uL` is unsupported because the standard unit is `mg/dL`.
2. **When unit is missing** (e.g., `TC: 7500`):
   - Halts safely as `MISSING_UNIT` / `MetricStatus.INCONCLUSIVE`, but still misidentifies the metric as `cholesterol_total`.

---

## 3. Ambiguity Audit of Remaining Phase 4.2.3 Aliases

All other aliases added in Phase 4.2.3 were inspected for cross-panel, chemical-symbol, or specimen collisions:

| Alias | Target `metric_id` | Collision / Ambiguity Assessment | Verdict |
| :--- | :--- | :--- | :--- |
| `t. chol` | `cholesterol_total` | Explicitly includes `Chol` (Cholesterol). No collision across CBC, KFT, Diabetes, LFT, or Thyroid panels. | **Safe (Unambiguous)** |
| `t.chol` | `cholesterol_total` | Whitespace variant of `t. chol`. Explicitly specifies Cholesterol. | **Safe (Unambiguous)** |
| `ldl-cholesterol` | `ldl` | Explicitly specifies `LDL` and `Cholesterol`. | **Safe (Unambiguous)** |
| `hdl-cholesterol` | `hdl` | Explicitly specifies `HDL` and `Cholesterol`. | **Safe (Unambiguous)** |
| `scr` | `creatinine` | Standard clinical chemistry/nephrology abbreviation for Serum Creatinine (`S` = Serum, `Cr` = Creatinine). No collision in laboratory medicine. | **Safe (Unambiguous)** |
| `s. creatinine` | `creatinine` | Explicitly specifies Serum + Creatinine. | **Safe (Unambiguous)** |
| `plt count` | `platelets` | `PLT` is the standard hematology abbreviation for Platelets. | **Safe (Unambiguous)** |
| `thrombocyte count` | `platelets` | `Thrombocyte` is the exact clinical synonym for Platelet. | **Safe (Unambiguous)** |
| `platelet count` *(pre-existing)* | `platelets` | Canonical name of `platelets`. | **Safe (Unambiguous)** |

---

## 4. Recommendations

1. **Recommended Immediate Fix (Consistent with Current Architecture):**
   - **Remove `"tc"`** from `aliases` in `datasets/reference_data/lipid_reference.json` and reseed `data/clinical_knowledge.db`.
   - Retain `"t. chol"` and `"t.chol"` as unambiguous shorthand aliases for `cholesterol_total`.
   - Update `tests/test_phase_4_2_3_alias_and_unit_expansion.py` so `"TC"` is asserted as rejected (`UNKNOWN_BIOMARKER`) in the context-free resolver (matching `"Cr"` and `"Glucose"`), and use `"T. Chol"` / `"Total Cholesterol"` in valid lipid ingestion tests.
2. **Alternative Future Enhancement (If `"TC"` Support Is Required):**
   - Implement a **contextual disambiguation layer** in `ObservationNormalizer` / `CompositeReportExtractor` that inspects report-level panel/sibling context and compatible unit families (`mg/dL` / `mmol/L` + lipid siblings → `cholesterol_total`; `/uL` / `K/uL` / `10*9/L` / `/mm3` + CBC siblings → `wbc`; otherwise `AMBIGUOUS_BIOMARKER`), backed by dedicated ambiguity and cross-panel regression tests.
