import io
import json
import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from clinical_engine.pipeline.parser import extract_patient_demographics
from tests.test_phase_3_pdf_extractor import _build_technical_pdf
from website import app as web_app


def _post_analyze(payload: dict):
    handler = object.__new__(web_app.MedicalReportHandler)
    raw = json.dumps(payload).encode("utf-8")
    handler.path = "/analyze"
    handler.headers = {"Content-Length": str(len(raw)), "Content-Type": "application/json"}
    handler.rfile = io.BytesIO(raw)
    handler.wfile = io.BytesIO()
    status_holder = {"code": None}
    handler.send_response = lambda code, msg=None: status_holder.__setitem__("code", code)
    handler.send_header = lambda k, v: None
    handler.end_headers = lambda: None
    handler.do_POST()
    return status_holder["code"], json.loads(handler.wfile.getvalue().decode("utf-8"))


def _make_pdf_from_lines(lines: list) -> bytes:
    cmds = ["BT", "/F1 11 Tf", "50 750 Td", "14 TL"]
    for idx, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx == 0:
            cmds.append(f"({escaped}) Tj")
        else:
            cmds.append(f"T* ({escaped}) Tj")
    cmds.append("ET")
    return _build_technical_pdf(["\n".join(cmds).encode("latin-1")])


class TestPhase42462DemographicContext(unittest.TestCase):
    """Tests for Phase 4.2.4.6.2 PDF/text demographic extraction, precedence, conflicts, and presentation."""

    def test_01_age_and_biological_sex_extraction_forms(self):
        for age_line, exp_age in (
            ("Age: 45 years", 45.0),
            ("Age: 45 Y", 45.0),
            ("Patient Age: 45", 45.0),
            ("45 years old", 45.0),
        ):
            d = extract_patient_demographics(age_line)
            self.assertEqual(d["age_years"], exp_age, age_line)
            self.assertIsNotNone(d["age_source_location"])

        # Out-of-bounds or unrelated numbers never inferred as valid adult age
        d_low = extract_patient_demographics("Age: 12 years")
        self.assertIsNone(d_low["age_years"])
        self.assertIsNotNone(d_low["age_invalid_reason"])

        d_unrel = extract_patient_demographics("Patient Name: John Doe\nRoom 45\nHemoglobin: 14.5 g/dL")
        self.assertIsNone(d_unrel["age_years"])
        self.assertIsNone(d_unrel["biological_sex"])

        for sex_line, exp_sex in (
            ("Biological Sex: Male", "male"),
            ("Sex: Female", "female"),
        ):
            d_s = extract_patient_demographics(sex_line)
            self.assertEqual(d_s["biological_sex"], exp_sex, sex_line)
            self.assertFalse(d_s["sex_ambiguous"], sex_line)
            self.assertIsNotNone(d_s["sex_source_location"])

        d_g = extract_patient_demographics("Gender: Male")
        self.assertIsNone(d_g["biological_sex"])
        self.assertTrue(d_g["sex_ambiguous"])
        self.assertEqual(d_g["raw_sex_field"], "Gender")
        self.assertEqual(d_g["raw_sex_value"], "Male")

    def test_02_synthetic_pdf_extracts_age_and_sex_without_unknown_biomarker_and_evaluates_kidney(self):
        pdf_bytes = _make_pdf_from_lines([
            "Patient Name: Jane Doe",
            "Age: 45 years",
            "Biological Sex: Male",
            "eGFR: 82 mL/min/1.73m2",
            "uACR: 18 mg/g",
        ])
        code, res = web_app.process_document_upload(pdf_bytes, "renal_demo.pdf", "application/pdf", {})
        self.assertEqual(code, 200)
        # Age and Biological Sex must NOT generate UNKNOWN_BIOMARKER diagnostics
        self.assertEqual(res["extracted_observation_count"], 2)
        self.assertEqual(res["eligible_observation_count"], 2)
        self.assertEqual(res["ingestion_diagnostics"], [])
        self.assertEqual(res["extracted_patient_context"]["age_years"], 45.0)
        self.assertEqual(res["extracted_patient_context"]["biological_sex"], "male")

        rep = res["clinical_report"]
        egfr_f = next(f for f in rep["findings"] if f["metric_id"] == "egfr")
        uacr_f = next(f for f in rep["findings"] if f["metric_id"] == "uacr")
        self.assertEqual(egfr_f["clinical_category"], "G2")
        self.assertEqual(egfr_f["status"], "Mildly Decreased")
        self.assertEqual(uacr_f["clinical_category"], "A1")
        self.assertEqual(uacr_f["status"], "Normal")

    def test_03_missing_invalid_and_conflicting_demographics_remain_inconclusive(self):
        # Missing age in PDF & UI -> eGFR and uACR remain Inconclusive
        pdf_no_age = _make_pdf_from_lines(["Biological Sex: Male", "eGFR: 82 mL/min/1.73m2", "uACR: 18 mg/g"])
        c1, r1 = web_app.process_document_upload(pdf_no_age, "no_age.pdf", "application/pdf", {})
        self.assertEqual(c1, 200)
        self.assertTrue(all(f["status"] == "Inconclusive" for f in r1["clinical_report"]["findings"]))

        # Invalid age (12 years) -> eGFR and uACR remain Inconclusive
        pdf_bad_age = _make_pdf_from_lines(["Age: 12 years", "Biological Sex: Male", "eGFR: 82 mL/min/1.73m2", "uACR: 18 mg/g"])
        c2, r2 = web_app.process_document_upload(pdf_bad_age, "bad_age.pdf", "application/pdf", {})
        self.assertEqual(c2, 200)
        self.assertTrue(all(f["status"] == "Inconclusive" for f in r2["clinical_report"]["findings"]))

        # Missing biological sex -> eGFR and uACR remain Inconclusive
        pdf_no_sex = _make_pdf_from_lines(["Age: 45 years", "eGFR: 82 mL/min/1.73m2", "uACR: 18 mg/g"])
        c3, r3 = web_app.process_document_upload(pdf_no_sex, "no_sex.pdf", "application/pdf", {})
        self.assertEqual(c3, 200)
        self.assertTrue(all(f["status"] == "Inconclusive" for f in r3["clinical_report"]["findings"]))

        # Conflicting UI vs PDF age (UI 35 vs PDF 45) -> never silently override, context conflict flagged
        pdf_valid = _make_pdf_from_lines(["Age: 45 years", "Biological Sex: Male", "eGFR: 82 mL/min/1.73m2", "uACR: 18 mg/g"])
        c4, r4 = web_app.process_document_upload(pdf_valid, "conflict_age.pdf", "application/pdf", {"age_years": "35", "gender": "male"})
        self.assertEqual(c4, 200)
        self.assertIn("CONTEXT CONFLICT", r4["clinical_report"]["clinical_narrative"])
        self.assertTrue(all(f["status"] == "Inconclusive" for f in r4["clinical_report"]["findings"]))

        # Conflicting UI vs PDF biological sex (UI female vs PDF male) -> never silently override
        c5, r5 = web_app.process_document_upload(pdf_valid, "conflict_sex.pdf", "application/pdf", {"age_years": "45", "gender": "female"})
        self.assertEqual(c5, 200)
        self.assertIn("CONTEXT CONFLICT", r5["clinical_report"]["clinical_narrative"])
        self.assertTrue(all(f["status"] == "Inconclusive" for f in r5["clinical_report"]["findings"]))

    def test_04_analyze_text_parity_and_presentation_wording(self):
        # /analyze with embedded Age & Sex in text and no explicit payload age/gender
        c_an, r_an = _post_analyze({
            "query": "Age: 45 years\nBiological Sex: Male\neGFR: 82 mL/min/1.73m2\nuACR: 18 mg/g\nTotal Cholesterol: 215 mg/dL"
        })
        self.assertEqual(c_an, 200)
        # Age/Sex must not appear as Unknown Metric
        self.assertFalse(any(f["status"] == "Unknown Metric" for f in r_an["findings"]))
        egfr_f = next(f for f in r_an["findings"] if f["metric_id"] == "egfr")
        uacr_f = next(f for f in r_an["findings"] if f["metric_id"] == "uacr")
        tc_f = next(f for f in r_an["findings"] if f["metric_id"] == "cholesterol_total")
        self.assertEqual(egfr_f["clinical_category"], "G2")
        self.assertEqual(uacr_f["clinical_category"], "A1")
        self.assertIn("Desirable Target: < 200 mg/dL", tc_f["reference_range_text"])
        self.assertIn("Not a universal biological reference limit", tc_f["clinical_note"])
        self.assertIn("Rule-Based Summary", r_an["risk_description"])


if __name__ == "__main__":
    unittest.main()
