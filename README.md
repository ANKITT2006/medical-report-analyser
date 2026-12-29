# MediPulse AI — Medical Report Analyser

A schema-driven clinical decision-support prototype that extracts laboratory observations from medical reports, normalizes biomarker names and units against a canonical clinical database, and evaluates available clinical reference intervals, diagnostic thresholds, and longitudinal kidney-health evidence.

> **Disclaimer:** MediPulse AI is an educational and demonstrational prototype designed to support health literacy and accessibility. It is not a substitute for professional medical advice, diagnosis, or treatment. Clinical results must be interpreted by a qualified healthcare professional.

---

## 1. Project Overview

Medical laboratory reports frequently contain inconsistent biomarker names, abbreviations, measurement units, and reporting formats. These differences make it difficult for individuals to understand and compare their results.

**MediPulse AI** provides a structured processing pipeline that converts uploaded medical reports or pasted laboratory text into normalized clinical observations.

The system uses:

- Document format detection and text extraction.
- OCR-based extraction for supported image and scanned-document workflows.
- Biomarker alias and unit normalization.
- A canonical SQLite clinical knowledge database.
- Deterministic reference-interval and diagnostic-threshold evaluation.
- Context-aware clinical interpretation.
- Explicit extraction and ingestion diagnostics.
- Longitudinal kidney-health evidence tracking.

The system is designed to preserve uncertainty. Missing, ambiguous, unsupported, or insufficiently contextualized observations are not automatically classified as normal or abnormal.

---

## 2. Implemented Clinical Coverage

MediPulse AI currently contains **31 canonical biomarkers**, with **35 accepted LOINC mappings** recorded in the latest integration audit.

Clinical reference data, aliases, thresholds, protocols, and metadata are maintained under `datasets/reference_data/` and loaded into the SQLite clinical knowledge database.

### 2.1 Clinical Panels

| Clinical Panel | Coverage |
|---|---|
| Complete Blood Count (CBC) | Hemoglobin, RBC, WBC, Platelets, Hematocrit, MCV, MCH, MCHC |
| Lipid & Cardiovascular Profile | Total Cholesterol, LDL, HDL, Triglycerides |
| Glycemic & Diabetes Profile | Fasting Plasma Glucose, Random Plasma Glucose, HbA1c |
| Kidney Function Test (KFT) | Serum Creatinine, Blood Urea, BUN, eGFR, Serum Uric Acid |
| Liver Function Test (LFT) | ALT, AST, ALP, Total Bilirubin, Serum Albumin |
| Thyroid Function Profile | TSH, Free T4 |
| Extended Kidney & Iron Assessment | Ferritin, CRP, AGP, uACR |

The extended assessment includes additional measurements used for context-aware interpretation and kidney-health evaluation.

### 2.2 Kidney Function and Longitudinal Assessment

The kidney-health module includes:

- eGFR categories G1–G5.
- Urine Albumin-to-Creatinine Ratio (uACR) categories A1–A3.
- Support for applicable uACR measurement units.
- Longitudinal eGFR and uACR observation histories.
- Pseudonymous case workspaces.
- Observation deduplication.
- Date-based persistence evaluation.
- Chronicity assessment using a strictly greater-than-90-day interval.

**Important:** A single abnormal kidney measurement does not independently establish chronic kidney disease. Longitudinal evidence must satisfy the applicable clinical requirements, and the system must preserve inconclusive outcomes when evidence is insufficient.

### 2.3 Ferritin and Inflammation Context

Ferritin interpretation uses contextual information involving:

- Ferritin measurements.
- C-reactive protein (CRP).
- Alpha-1-acid glycoprotein (AGP).
- Applicable demographic and health-status context.

Inflammation status and health status are not silently inferred when required context is unavailable. Unsupported or incomplete context can result in an inconclusive evaluation.

### 2.4 Clinical Safety and Coverage Limitations

MediPulse AI has important limitations:

- **Adult-only reference intervals:** Pediatric and pregnancy-specific reference intervals are not generally available.
- **Age validation:** The application accepts numeric patient ages from 18 to 120 years.
- **Biological sex:** Sex-dependent evaluations require explicit and unambiguous biological-sex information where applicable.
- **Gender terminology:** A generic `Gender` field is not automatically interpreted as biological sex.
- **eGFR:** The original canonical reference-interval coverage is limited to ages 18–39. The eGFR category evaluator has separate contextual requirements.
- **Ferritin:** Interpretation can remain inconclusive when required health or menstrual-status context is missing.
- **uACR:** Unsupported LOINC codes and unsupported measurement contexts are not automatically accepted.
- **Unknown biomarkers:** Unrecognized measurements are reported as unknown or inconclusive rather than being assigned an invented interpretation.
- **Clinical evidence:** The presence of a reference threshold does not establish a diagnosis.

Clinical reference intervals, thresholds, and decision rules must be interpreted within their documented source, licensing, and applicability limitations.

---

## 3. Supported Document Formats and Ingestion

The document-processing pipeline is designed to accept laboratory information through uploaded files and pasted text.

### 3.1 Intended Upload Formats

| Format | Processing Method |
|---|---|
| TXT | Plain-text extraction |
| CSV | Structured text extraction |
| TSV | Tab-separated text extraction |
| Digital PDF | PDF text and table extraction |
| Scanned PDF | Page rendering followed by OCR |
| JPG / JPEG | Image OCR |
| PNG | Image OCR |

The upload API uses `POST /analyze-document`. The documented upload-size limit is 10 MB.

**Verification note:** Format support in the implementation must be distinguished from successful end-to-end acceptance testing. Scanned PDF, image, multipage PDF, CSV, and TSV workflows must be individually verified before claiming complete format compatibility.

### 3.2 Document Processing Pipeline

1. File validation.
2. File-format detection.
3. Text extraction or OCR.
4. Extracted-text parsing.
5. Patient-context extraction.
6. Biomarker identification.
7. Unit and alias normalization.
8. Clinical database lookup.
9. Clinical evaluation.
10. Result generation and diagnostics.

### 3.3 Extraction and Ingestion Diagnostics

The application can report issues such as:

- Unrecognized biomarkers.
- Missing measurement units.
- Unsupported units.
- Low-confidence OCR detections.
- Uncertain table extraction.
- Missing patient context.
- Invalid or incomplete observations.

Observations that cannot be safely normalized or evaluated must not silently enter clinical scoring.

### 3.4 Inconclusive Result Handling

When no biomarkers can be clinically evaluated:

- `health_score` remains `null`.
- The interface displays `--` where applicable.
- `risk_level` is reported as `Inconclusive`.
- The application does not generate reassuring clinical conclusions from missing data.

---

## 4. System Architecture

MediPulse AI follows a modular architecture with a JavaScript frontend, Python backend, deterministic clinical engine, and SQLite clinical knowledge database.

### 4.1 High-Level Architecture

```mermaid
flowchart TD
    U["User"] --> F["Frontend Interface"]
    F --> API["Python Backend API"]

    API --> D["Document Processing Layer"]
    API --> T["Pasted Text Processing"]

    D --> V["File Validation & Format Detection"]
    V --> E["Text Extraction / OCR"]
    E --> P["Observation Parser"]

    T --> P

    P --> N["Observation Normalizer"]
    N --> DB["SQLite Clinical Knowledge Database"]

    DB --> C["Clinical Evaluation Engine"]
    C --> R["Clinical Results & Diagnostics"]

    R --> F
    F --> U
```

### 4.2 Clinical Evaluation Pipeline

```mermaid
flowchart TD
    A["Uploaded Report / Pasted Text"] --> B["Extract Observations"]
    B --> C["Identify Biomarker Aliases"]
    C --> D["Normalize Units"]
    D --> E{"Valid Observation?"}

    E -->|No| X["Extraction Diagnostics / Inconclusive"]
    E -->|Yes| F["Retrieve Clinical Rules"]

    F --> G["Check Patient Context"]
    G --> H{"Sufficient Context?"}

    H -->|No| I["Inconclusive Evaluation"]
    H -->|Yes| J["Evaluate Reference Intervals & Thresholds"]

    J --> K["Generate Clinical Findings"]
    K --> L["Frontend Result Presentation"]
```

### 4.3 Longitudinal Kidney Assessment

```mermaid
flowchart TD
    A["Create Pseudonymous Case"] --> B["Add Laboratory Report"]
    B --> C["Extract eGFR and uACR"]
    C --> D["Normalize Observations"]
    D --> E["Check Duplicate Fingerprint"]

    E -->|Duplicate| F["Skip Duplicate Observation"]
    E -->|New Observation| G["Persist Observation"]

    F --> H["Retrieve Case History"]
    G --> H

    H --> I["Evaluate eGFR and uACR Categories"]
    I --> J["Check Observation Dates"]
    J --> K{"Chronicity Evidence Sufficient?"}

    K -->|No| L["Insufficient / Inconclusive"]
    K -->|Yes| M["Longitudinal Evidence Spanning More Than 90 Days"]
```

---

## 5. Backend API

The Python backend is required for clinical analysis. The frontend does not independently perform clinical scoring.

**Default local backend:** `http://127.0.0.1:5000`

### 5.1 Core Endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Backend and SQLite database health status |
| GET | `/metrics` | Retrieves registered canonical biomarker information |
| POST | `/analyze` | Analyzes pasted laboratory report text |
| POST | `/analyze-document` | Processes an uploaded laboratory document |
| POST | `/cases` | Creates a pseudonymous longitudinal case workspace |
| GET | `/cases/{case_id}/kidney-history` | Retrieves kidney observation history |

Additional longitudinal operations are implemented through the case-management workflow. Refer to the current backend route definitions for their exact request formats.

### 5.2 Analysis Requests

**Pasted text analysis**

`POST /analyze`

The request supports:

- `query`: Laboratory report text.
- `gender`: Patient demographic input, subject to biological-sex interpretation safeguards.
- `age_years`: Optional numeric age within the accepted application boundary.

**Document analysis**

`POST /analyze-document`

The request uses `multipart/form-data` and supports:

- `file`: Uploaded document.
- `gender`: Patient demographic input.
- `age_years`: Optional numeric age.

The backend processes the uploaded document before passing extracted observations into the clinical engine.

---

## 6. Technology Stack

| Layer | Technologies |
|---|---|
| Frontend | HTML5, CSS3, Vanilla JavaScript |
| Frontend Development Server | Vite |
| Backend | Python 3.13, `http.server` |
| Clinical Engine | Python modular architecture |
| Database | SQLite |
| PDF Processing | pdfplumber, pdfminer.six, PyMuPDF / pypdfium2 |
| Image Processing | Pillow, OpenCV |
| OCR | RapidOCR, ONNX Runtime |
| Data Validation | JSON Schema, custom validation scripts |
| Testing | Python unittest, integration and clinical-safety tests |

---

## 7. Quick Start and Installation

### Prerequisites

- Python 3.13
- Node.js 18 or later
- npm
- Git

### Step 1: Clone the Repository

```bash
git clone https://github.com/ANKITT2006/medical-report-analyser.git

cd medical-report-analyser
```

### Step 2: Create and Activate a Virtual Environment

```bash
python -m venv .venv

.\.venv\Scripts\activate
```

### Step 3: Install Dependencies

```bash
pip install -r requirements.txt

npm install
```

### Step 4: Start the Backend

```bash
python website/app.py
```

The backend listens on:

```text
http://127.0.0.1:5000
```

### Step 5: Start the Frontend

Open another terminal in the project directory:

```bash
npm run dev
```

Open the local frontend:

```text
http://127.0.0.1:5173/
```

**Important:** Both frontend and backend must be running for document uploads and clinical analysis to work.

---

## 8. Testing and Validation

The project includes automated tests for clinical logic, data normalization, API behavior, document processing, and database operations.

### 8.1 Backend Unit and Integration Tests

```bash
python -m unittest discover -v tests
```

### 8.2 Clinical Dataset Validation

```bash
python scripts/validate_phase_2.py
```

### 8.3 Python Dependency Validation

```bash
python -m pip check
```

### 8.4 Frontend Production Build

```bash
npm run build
```

### 8.5 SQLite Integrity Check

Run:

```bash
python -c "import sqlite3; c=sqlite3.connect('data/clinical_knowledge.db'); print(c.execute('PRAGMA integrity_check').fetchone()[0]); c.close()"
```

Expected result:

```text
ok
```

### 8.6 Validation Disclaimer

Passing automated tests demonstrates that the tested software behaviors work under the tested conditions. It does not establish clinical validity, diagnostic accuracy, regulatory compliance, or production security.

---

## 9. Project Structure

```text
medical-report-analyser/
│
├── clinical_engine/
│   ├── domain/
│   │   └── schemas.py
│   │       # Canonical clinical schemas and enums
│   │
│   ├── pipeline/
│   │   ├── detector.py
│   │   │   # Document format detection
│   │   ├── extractors/
│   │   │   # Text, PDF and OCR extraction
│   │   ├── parser.py
│   │   │   # Laboratory observation parsing
│   │   ├── normalizer.py
│   │   │   # Biomarker alias and unit normalization
│   │   ├── selector.py
│   │   │   # Clinical rule selection
│   │   └── engine.py
│   │       # Deterministic clinical evaluation
│   │
│   └── storage/
│       ├── repository.py
│       │   # SQLite data access
│       └── adapter.py
│           # Canonical dataset integration
│
├── website/
│   ├── index.html
│   │   # Application interface
│   ├── style.css
│   │   # UI styling and themes
│   ├── script.js
│   │   # Frontend interactions and API integration
│   └── app.py
│       # Python HTTP backend
│
├── datasets/
│   ├── metadata/
│   │   # Dataset provenance and metadata
│   ├── reference_data/
│   │   # Canonical clinical reference data
│   └── schema/
│       # JSON Schema definitions
│
├── data/
│   └── clinical_knowledge.db
│       # Runtime SQLite clinical database
│
├── scripts/
│   ├── seed_clinical_data.py
│   │   # Database seeding
│   └── validate_phase_2.py
│       # Clinical dataset validation
│
├── tests/
│   # Unit, integration and clinical safety tests
│
├── docs/
│   # Technical and clinical documentation
│
├── reports/
│   # Implementation, audit and validation reports
│
├── requirements.txt
├── package.json
└── README.md
```

*Note: The tree is a logical overview. Exact filenames and subdirectories should be reconciled with the current repository before treating it as an exhaustive file listing.*

---

## 10. Data Sources, Licensing and Limitations

The clinical knowledge base uses structured reference data and clinical evidence sources recorded in the project's dataset metadata and audit reports.

The project has identified licensing and redistribution limitations involving some clinical evidence sources, including KDIGO, WHO, MedlinePlus, A.D.A.M., and ABIM materials.

Before public or commercial deployment:

- Verify the licensing terms for every reference dataset and clinical rule.
- Preserve required source attribution and notices.
- Confirm that redistribution and commercial use are permitted.
- Verify applicable LOINC licensing and attribution requirements.
- Do not assume that publicly accessible clinical information is automatically free for redistribution.

The current prototype should not be represented as a clinically validated or commercially cleared medical device.

---

## 11. Deployment and Readiness

| Usage Category | Current Status |
|---|---|
| Local development prototype | Ready with limitations |
| Controlled educational demonstration | Ready with limitations |
| Public deployment | Blocked pending security and licensing work |
| Commercial deployment | Not ready |
| Autonomous clinical use | Not suitable |

Important work remains before public deployment, including:

- Production authentication and authorization.
- Secure tenant and patient-data isolation.
- HTTPS and secure deployment configuration.
- Database protection and access controls.
- Monitoring, logging, and operational recovery.
- Clinical-data licensing and source verification.
- Appropriate clinical and regulatory review.

---

## 12. Core Design Principles

MediPulse AI follows these principles:

1. **Schema-driven processing:** Clinical observations are evaluated against structured canonical definitions.
2. **Deterministic evaluation:** Clinical rules are evaluated by the backend engine rather than generated as unsupported conclusions.
3. **Traceability:** Dataset sources, mappings, and clinical metadata should remain traceable.
4. **Uncertainty preservation:** Missing or ambiguous information must not be silently assumed.
5. **Clinical safety:** Unknown biomarkers and unsupported contexts remain inconclusive.
6. **Data integrity:** Duplicate longitudinal observations are detected and handled.
7. **Modular architecture:** Extraction, normalization, storage, and evaluation are separate responsibilities.

---

## 13. Future Work

Potential future work, subject to evidence, licensing, and validation requirements:

- Broader verified biomarker and reference-interval coverage.
- Additional document-format acceptance testing.
- Improved extraction of complex laboratory tables.
- Expanded longitudinal clinical evidence.
- Stronger production security and privacy controls.
- Clinical validation and appropriate regulatory assessment.

---

## 14. Repository

**GitHub:**  
https://github.com/ANKITT2006/medical-report-analyser

---

**MediPulse AI — Structured Clinical Information. Clearer Health Understanding.**
