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


class TestPhase42463BiologicalSexSemantics(unittest.TestCase):
    """Regression tests for Phase 4.2.4.6.3 biological sex terminology safety correction."""

    def test_01_explicit_biological_sex_male_accepted(self):
        d = extract_patient_demographics("Age: 45 years\nBiological Sex: Male")
        self.assertEqual(d["age_years"], 45.0)
        self.assertEqual(d["biological_sex"], "male")
        self.assertEqual(d["raw_sex_field"], "Biological Sex")
        self.assertEqual(d["raw_sex_value"], "Male")
        self.assertFalse(d["sex_ambiguous"])

        pdf_bytes = _make_pdf_from_lines([
            "Age: 45 years",
            "Biological Sex: Male",
            "Hemoglobin: 15.0 g/dL",
            "eGFR: 82 mL/min/1.73m2",
        ])
        code, res = web_app.process_document_upload(pdf_bytes, "bio_male.pdf", "application/pdf", {})
        self.assertEqual(code, 200)
        self.assertEqual(res["ingestion_diagnostics"], [])
        self.assertEqual(res["extracted_patient_context"]["biological_sex"], "male")
        hb_f = next(f for f in res["clinical_report"]["findings"] if f["metric_id"] == "hemoglobin")
        egfr_f = next(f for f in res["clinical_report"]["findings"] if f["metric_id"] == "egfr")
        self.assertEqual(hb_f["status"], "Normal")
        self.assertEqual(egfr_f["clinical_category"], "G2")

    def test_02_clear_lab_sex_female_accepted(self):
        d = extract_patient_demographics("Age: 45 years\nSex: Female")
        self.assertEqual(d["age_years"], 45.0)
        self.assertEqual(d["biological_sex"], "female")
        self.assertEqual(d["raw_sex_field"], "Sex")
        self.assertEqual(d["raw_sex_value"], "Female")
        self.assertFalse(d["sex_ambiguous"])

        pdf_bytes = _make_pdf_from_lines([
            "Age: 45 years",
            "Sex: Female",
            "Hemoglobin: 13.5 g/dL",
            "eGFR: 82 mL/min/1.73m2",
        ])
        code, res = web_app.process_document_upload(
            pdf_bytes, "sex_female.pdf", "application/pdf", {"pregnancy_status": "NOT_PREGNANT"}
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["ingestion_diagnostics"], [])
        self.assertEqual(res["extracted_patient_context"]["biological_sex"], "female")
        hb_f = next(f for f in res["clinical_report"]["findings"] if f["metric_id"] == "hemoglobin")
        self.assertEqual(hb_f["status"], "Normal")

    def test_03_generic_gender_male_ambiguous_remains_unknown_and_sex_dependent_inconclusive(self):
        d = extract_patient_demographics("Age: 45 years\nGender: Male")
        self.assertEqual(d["age_years"], 45.0)
        self.assertIsNone(d["biological_sex"])
        self.assertTrue(d["sex_ambiguous"])
        self.assertEqual(d["raw_sex_field"], "Gender")
        self.assertEqual(d["raw_sex_value"], "Male")
        self.assertEqual(d["sex_source_location"]["source_field"], "Gender")
        self.assertEqual(d["sex_source_location"]["source_value"], "Male")
        self.assertIn("UNKNOWN", d["sex_ambiguity_reason"])

        # PDF upload with Gender: Male and no UI biological sex
        pdf_bytes = _make_pdf_from_lines([
            "Age: 45 years",
            "Gender: Male",
            "Hemoglobin: 15.0 g/dL",
            "eGFR: 82 mL/min/1.73m2",
            "Fasting Blood Glucose: 92 mg/dL",
        ])
        code, res = web_app.process_document_upload(pdf_bytes, "gender_ambiguous.pdf", "application/pdf", {})
        self.assertEqual(code, 200)
        self.assertEqual(res["ingestion_diagnostics"], [])
        self.assertEqual(res["extracted_observation_count"], 3)
        self.assertIsNone(res["extracted_patient_context"]["biological_sex"])
        self.assertEqual(res["extracted_patient_context"]["raw_sex_field"], "Gender")
        self.assertEqual(res["extracted_patient_context"]["raw_sex_value"], "Male")

        rep = res["clinical_report"]
        hb_f = next(f for f in rep["findings"] if f["metric_id"] == "hemoglobin")
        egfr_f = next(f for f in rep["findings"] if f["metric_id"] == "egfr")
        glu_f = next(f for f in rep["findings"] if f["metric_id"] == "glucose_fasting")
        self.assertEqual(hb_f["status"], "Inconclusive")
        self.assertEqual(egfr_f["status"], "Inconclusive")
        # Non-sex-dependent glucose still evaluates with valid adult age
        self.assertEqual(glu_f["status"], "Normal")
        self.assertNotIn("CONTEXT CONFLICT", rep["clinical_narrative"])
        self.assertIn("Gender", rep["clinical_narrative"])

        # /analyze text endpoint parity
        c_an, r_an = _post_analyze({
            "query": "Age: 45 years\nGender: Male\nHemoglobin: 15.0 g/dL\neGFR: 82 mL/min/1.73m2"
        })
        self.assertEqual(c_an, 200)
        self.assertFalse(any(f["status"] == "Unknown Metric" for f in r_an["findings"]))
        self.assertTrue(all(f["status"] == "Inconclusive" for f in r_an["findings"]))

    def test_04_missing_biological_sex_keeps_sex_dependent_inconclusive_and_preserves_age(self):
        pdf_bytes = _make_pdf_from_lines([
            "Age: 45 years",
            "Hemoglobin: 15.0 g/dL",
            "eGFR: 82 mL/min/1.73m2",
        ])
        code, res = web_app.process_document_upload(pdf_bytes, "missing_sex.pdf", "application/pdf", {})
        self.assertEqual(code, 200)
        self.assertEqual(res["extracted_patient_context"]["age_years"], 45.0)
        self.assertIsNone(res["extracted_patient_context"]["biological_sex"])
        self.assertTrue(all(f["status"] == "Inconclusive" for f in res["clinical_report"]["findings"]))

    def test_05_conflicting_ui_and_document_biological_sex(self):
        pdf_bytes = _make_pdf_from_lines([
            "Age: 45 years",
            "Sex: Male",
            "Hemoglobin: 15.0 g/dL",
            "eGFR: 82 mL/min/1.73m2",
        ])
        code, res = web_app.process_document_upload(
            pdf_bytes,
            "conflict_sex.pdf",
            "application/pdf",
            {"age_years": "45", "gender": "female"},
        )
        self.assertEqual(code, 200)
        self.assertIn("CONTEXT CONFLICT", res["clinical_report"]["clinical_narrative"])
        self.assertTrue(all(f["status"] == "Inconclusive" for f in res["clinical_report"]["findings"]))


if __name__ == "__main__":
    unittest.main()
