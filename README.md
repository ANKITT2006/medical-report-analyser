# MediPulse AI — Medical Report Analyser

A schema-driven clinical decision support prototype that extracts laboratory observations from uploaded documents or pasted lab text, normalizes units and biomarker aliases against a canonical SQLite clinical database, and evaluates adult reference intervals and diagnostic thresholds.

> **Disclaimer:** MediPulse AI is an educational and demonstrational prototype designed for health literacy and accessibility. It is **not** a substitute for professional medical advice, diagnosis, or clinical treatment. Always consult a licensed healthcare professional.

---

## Project Overview

Medical lab reports often use abbreviations and heterogeneous units (e.g., MCV, MCH, HbA1c, eGFR, `mmol/L` vs `mg/dL`). **MediPulse AI** routes pasted text and uploaded documents through deterministic format detection, PDF/OCR/text extraction, unit normalization, and database-backed clinical evaluation, surfacing explicit **Extraction & Ingestion Diagnostics** for any observations that cannot be safely evaluated.

---

## Implemented Clinical Coverage (27 Canonical Biomarkers, 6 Panels)

MediPulse AI currently supports **27 LOINC 2.83-verified biomarkers** across **6 clinical panels** (`datasets/reference_data/`):

1. **Complete Blood Count (CBC — 8 biomarkers):** Hemoglobin, Red Blood Cell Count (RBC), White Blood Cell Count (WBC), Platelet Count, Hematocrit, MCV, MCH, MCHC
2. **Lipid & Cardiovascular Profile (4 biomarkers):** Total Cholesterol, LDL Cholesterol, HDL Cholesterol, Triglycerides
3. **Glycemic & Diabetes Profile (3 biomarkers):** Fasting Plasma Glucose, Random Plasma Glucose, Hemoglobin A1c (HbA1c)
4. **Kidney Function Test (KFT — 5 biomarkers):** Serum Creatinine, Blood Urea, Blood Urea Nitrogen (BUN), Estimated Glomerular Filtration Rate (eGFR), Serum Uric Acid
5. **Liver Function Test (LFT — 5 biomarkers):** Alanine Aminotransferase (ALT / SGPT), Aspartate Aminotransferase (AST / SGOT), Alkaline Phosphatase (ALP), Total Bilirubin, Serum Albumin
6. **Thyroid Function Profile (2 biomarkers):** Thyroid-Stimulating Hormone (TSH), Free Thyroxine (Free T4)

### Known Clinical Coverage Limitations
- **Deferred / Unsupported Biomarkers:** Direct Bilirubin, Free T3, and Ferritin are **not** currently implemented in the canonical dataset. Unrecognized biomarkers are reported as `UNKNOWN_BIOMARKER` / `Inconclusive` and never labeled normal.
- **Adult-Only Reference Intervals & Input Validation:**
  - **Clinical Reference Interval Coverage:** All 33 canonical reference intervals cover `NOT_PREGNANT` adults aged 18 and above (`age >= 18`), per the canonical metadata. Pediatric (`< 18`) and pregnancy-specific reference intervals are not included; unsupported demographics evaluate as `Inconclusive`.
  - **Application Age Input Validation:** The frontend and API validate optional numeric patient age (`age_years`) within **18–120 years** as an input boundary.
- **eGFR Age Coverage:** The canonical `egfr` reference interval currently covers ages **18–39** only; adults aged `40+` evaluate as `Inconclusive` until expanded.
- **Sex-Stratified Biomarkers:** `hemoglobin`, `hematocrit`, `rbc`, `creatinine`, `uric_acid`, and `hdl` require explicit `male` or `female` biological sex context; missing sex context evaluates as `Inconclusive`.

---

## Supported Document Formats & Ingestion Pipeline

- **Supported Upload Formats (`POST /analyze-document`, max 10 MB):**
  - `TXT` (plain text)
  - `CSV` (comma-separated values)
  - `TSV` (tab-separated values)
  - `PDF` (digital text/table extraction via `pdfplumber`, with local RapidOCR fallback via `pypdfium2` for scanned pages)
  - `PNG` and `JPEG` (local CPU-only RapidOCR via ONNX Runtime, subject to a `>= 0.85` confidence gate)
- **Extraction & Ingestion Diagnostics:** Uncertain OCR tables, low-confidence OCR detections, missing units, unsupported units, and unrecognized biomarkers are surfaced separately in the **Extraction & Ingestion Diagnostics** panel and never enter clinical scoring.
- **Inconclusive Safety:** When zero biomarkers can be clinically evaluated, `health_score` is `null` (rendered as `--` in the UI) with `risk_level: "Inconclusive"` and no reassuring clinical narrative or generic recommendations.

---

## Architecture & API Endpoints

- **Backend Requirement:** The Python backend (`website/app.py`) is **required** for all clinical analysis. The frontend does not perform standalone client-side biomarker scoring or offline diagnosis.
- **API Endpoints (`http://127.0.0.1:5000`):**
  - `GET /health` — Backend and SQLite database health status (`registered_biomarkers`, `active_clinical_protocols`).
  - `GET /metrics` — Lists the 20 canonical biomarkers registered in `data/clinical_knowledge.db`.
  - `POST /analyze` — Evaluates pasted report text (`query`, `gender`, optional numeric `age_years` `18–120`).
  - `POST /analyze-document` — Accepts single-file `multipart/form-data` uploads (`file`, `gender`, optional numeric `age_years` `18–120`) through `DocumentFormatDetector` → Extractor → `ObservationNormalizer` → `DiagnosticEngine`.

---

## Tech Stack

- **Frontend:** HTML5, CSS3, Vanilla JavaScript (`website/index.html`, `website/style.css`, `website/script.js`), served via Vite 8
- **Backend & Clinical Engine:** Python 3.13 (`http.server`, `clinical_engine/`), SQLite (`data/clinical_knowledge.db`)
- **Document Processing:** `pdfplumber`, `pdfminer.six`, `pypdfium2`, `Pillow`, `rapidocr`, `onnxruntime` (`CPUExecutionProvider`), `opencv-python-headless`

---

## Quick Start & Installation

### Prerequisites
- **Python:** 3.13 (with virtual environment `.venv`)
- **Node.js:** v18.0.0 or later & **npm**

### 1. Clone the Repository
```bash
git clone https://github.com/ANKITT2006/medical-report-analyser.git
cd medical-report-analyser
```

### 2. Install Python & Frontend Dependencies
```bash
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
npm install
```

### 3. Start the Python Backend (Required)
```bash
python website/app.py
```
Backend API listens on `http://127.0.0.1:5000`.

### 4. Start the Frontend Dev Server
```bash
npm run dev
```
Open `http://127.0.0.1:5173/` in your browser.

### 5. Run Verification Commands
```bash
python -m unittest discover -v tests
python scripts/validate_phase_2.py
python -m pip check
```

---

## Project Structure

```text
medical-report-analyser/
├── clinical_engine/
│   ├── domain/          # Canonical schemas and clinical enums
│   ├── pipeline/        # Document detector, extractors (text/PDF/OCR), normalizer, engine
│   └── storage/         # SQLite repository & canonical dataset adapter
├── website/
│   ├── index.html       # Web UI
│   ├── style.css        # Styling & dark/light theme
│   ├── script.js        # FormData upload, API integration & diagnostics rendering
│   └── app.py           # Python HTTP API server (/health, /metrics, /analyze, /analyze-document)
├── datasets/
│   ├── metadata/        # Dataset metadata & LOINC 2.83 provenance
│   ├── reference_data/  # Canonical CBC, Lipid, Diabetes, and KFT reference JSONs
│   └── schema/          # Draft 2020-12 JSON schemas
├── data/                # Runtime SQLite database (clinical_knowledge.db)
├── docs/                # Clinical & dataset specification documentation
├── scripts/             # Database seeding & Phase 2 schema/data validator
├── tests/               # Automated unit, integration & clinical safety tests
├── reports/             # Phase 1–4 audit and implementation reports
├── requirements.txt     # Pinned Python runtime dependencies
└── package.json         # Vite frontend configuration
```
