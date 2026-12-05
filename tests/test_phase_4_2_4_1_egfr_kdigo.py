"""
Phase 4.2.4.1 Regression Tests — eGFR KDIGO Category-Based Evaluation.
"""

import io
import json
import os
import sys
import unittest
from email.message import Message

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from clinical_engine.domain.schemas import MetricStatus, PatientContext
from clinical_engine.pipeline.engine import DiagnosticEngine
from clinical_engine.storage.repository import SQLClinicalRepository
import website.app as web_app


def _post_analyze(payload: dict):
    body = json.dumps(payload).encode("utf-8")
    handler = web_app.MedicalReportHandler.__new__(web_app.MedicalReportHandler)
    handler.path = "/analyze"
    handler.command = "POST"
    handler.request_version = "HTTP/1.1"
    handler.headers = Message()
    handler.headers["Content-Type"] = "application/json"
    handler.headers["Content-Length"] = str(len(body))
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    handler._headers_buffer = []
    status_holder = {}
    handler.send_response = lambda code, message=None: status_holder.__setitem__("code", code)
    handler.send_header = lambda k, v: None
    handler.end_headers = lambda: None
    handler.do_POST()
    return status_holder["code"], json.loads(handler.wfile.getvalue().decode("utf-8"))


class TestPhase4241EgfrKdigoCategoryEvaluation(unittest.TestCase):
    """Comprehensive tests for KDIGO G1-G5 eGFR category evaluation and safety gates."""

    @classmethod
    def setUpClass(cls):
        cls.repo = SQLClinicalRepository()
        cls.engine = DiagnosticEngine(cls.repo)

    def test_01_all_six_kdigo_categories_and_exact_boundaries(self):
        boundary_cases = [
            (90.1, "G1", MetricStatus.NORMAL, False, False),
            (90.0, "G1", MetricStatus.NORMAL, False, False),
            (89.99, "G2", MetricStatus.MILDLY_DECREASED, False, False),
            (60.1, "G2", MetricStatus.MILDLY_DECREASED, False, False),
            (60.0, "G2", MetricStatus.MILDLY_DECREASED, False, False),
            (59.99, "G3a", MetricStatus.LOW, True, False),
            (45.1, "G3a", MetricStatus.LOW, True, False),
            (45.0, "G3a", MetricStatus.LOW, True, False),
            (44.99, "G3b", MetricStatus.LOW, True, False),
            (30.1, "G3b", MetricStatus.LOW, True, False),
            (30.0, "G3b", MetricStatus.LOW, True, False),
            (29.99, "G4", MetricStatus.LOW, True, False),
            (15.1, "G4", MetricStatus.LOW, True, False),
            (15.0, "G4", MetricStatus.LOW, True, False),
            (14.99, "G5", MetricStatus.CRITICAL_LOW, True, True),
        ]
        patient = PatientContext(age_years=65, biological_sex="male", is_pregnant=False)
        for val, exp_cat, exp_status, exp_abn, exp_crit in boundary_cases:
            finding = self.engine.evaluate_observation("eGFR", val, "mL/min/1.73m^2", patient)
            self.assertEqual(finding.clinical_category, exp_cat, f"val={val}")
            self.assertEqual(finding.status, exp_status, f"val={val}")
            self.assertEqual(finding.is_abnormal, exp_abn, f"val={val}")
            self.assertEqual(finding.is_critical, exp_crit, f"val={val}")
            self.assertIn("uACR", finding.clinical_note)
            self.assertIn("kidney-damage markers", finding.clinical_note)
            self.assertIn("3 months", finding.clinical_note)
            self.assertNotIn("A1", finding.clinical_note.split("A1-A3")[0])

    def test_02_ages_32_40_65_90_consistent_without_90_to_130_universal_normal(self):
        for age in (32, 40, 65, 90):
            code, res = _post_analyze({
                "query": "eGFR: 75 mL/min/1.73m²",
                "gender": "female",
                "pregnancy_status": "not_pregnant",
                "age_years": age,
            })
            self.assertEqual(code, 200)
            f = res["findings"][0]
            self.assertEqual(f["clinical_category"], "G2", f"age={age}")
            self.assertEqual(f["status"], "Mildly Decreased", f"age={age}")
            self.assertNotEqual(f["status"], "Normal", f"age={age}")
            self.assertIn("KDIGO G2: Mildly Decreased GFR", f["reference_range_text"])
            self.assertIn("Mildly decreased GFR", f["clinical_note"])
            self.assertIn("kidney-damage markers", f["clinical_note"])
            self.assertFalse(f["is_abnormal"])
            self.assertNotIn("90.0 - 130.0", f["reference_range_text"])
            self.assertNotIn("proof of healthy", f["clinical_note"].lower())

    def test_03_missing_age_missing_pregnancy_and_pregnant_remain_inconclusive(self):
        # Missing age
        c1, r1 = _post_analyze({"query": "eGFR: 75 mL/min", "gender": "male"})
        self.assertEqual(c1, 200)
        self.assertEqual(r1["inconclusive_metrics"], 1)
        self.assertIsNone(r1["findings"][0]["clinical_category"])

        # Female with missing pregnancy status
        c2, r2 = _post_analyze({"query": "eGFR: 75 mL/min", "gender": "female", "age_years": 45})
        self.assertEqual(c2, 200)
        self.assertEqual(r2["inconclusive_metrics"], 1)
        self.assertIsNone(r2["findings"][0]["clinical_category"])

        # Unstated gender + unstated pregnancy status
        c3, r3 = _post_analyze({"query": "eGFR: 75 mL/min", "age_years": 45})
        self.assertEqual(c3, 200)
        self.assertEqual(r3["inconclusive_metrics"], 1)
        self.assertIsNone(r3["findings"][0]["clinical_category"])

        # Pregnant patient
        c4, r4 = _post_analyze({
            "query": "eGFR: 75 mL/min",
            "gender": "female",
            "pregnancy_status": "pregnant",
            "age_years": 32,
        })
        self.assertEqual(c4, 200)
        self.assertEqual(r4["inconclusive_metrics"], 1)
        self.assertIsNone(r4["findings"][0]["clinical_category"])

    def test_04_invalid_units_and_invalid_numeric_values_rejected(self):
        patient = PatientContext(age_years=65, biological_sex="male", is_pregnant=False)

        bad_unit = self.engine.evaluate_observation("eGFR", 75.0, "mg/dL", patient)
        self.assertEqual(bad_unit.status, MetricStatus.INCONCLUSIVE)
        self.assertIsNone(bad_unit.clinical_category)

        neg_val = self.engine.evaluate_observation("eGFR", -5.0, "mL/min/1.73m^2", patient)
        self.assertEqual(neg_val.status, MetricStatus.INCONCLUSIVE)
        self.assertIsNone(neg_val.clinical_category)

        nan_val = self.engine.evaluate_observation("eGFR", None, "mL/min/1.73m^2", patient)
        self.assertEqual(nan_val.status, MetricStatus.INCONCLUSIVE)
        self.assertIsNone(nan_val.clinical_category)

    def test_05_g5_critical_alert_preserved_and_single_egfr_scoring_safety(self):
        # Single G5 eGFR -> critical panic alert preserved, health_score=None, risk_level="High"
        c_g5, r_g5 = _post_analyze({"query": "eGFR: 12 mL/min/1.73m²", "gender": "male", "age_years": 70})
        self.assertEqual(c_g5, 200)
        self.assertIsNone(r_g5["health_score"])
        self.assertEqual(r_g5["risk_level"], "High")
        self.assertEqual(r_g5["critical_metrics"], 1)
        f_g5 = r_g5["findings"][0]
        self.assertEqual(f_g5["clinical_category"], "G5")
        self.assertTrue(f_g5["is_critical"])
        self.assertTrue(f_g5["critical_alert_info"]["is_actionable_critical"])

        # Single non-critical G3a/G2/G1 eGFR -> health_score=None, risk_level="Inconclusive"
        for val, exp_cat in [(52, "G3a"), (75, "G2"), (95, "G1")]:
            code, res = _post_analyze({"query": f"eGFR: {val} mL/min", "gender": "male", "age_years": 65})
            self.assertEqual(code, 200)
            self.assertIsNone(res["health_score"])
            self.assertEqual(res["risk_level"], "Inconclusive")
            self.assertEqual(res["findings"][0]["clinical_category"], exp_cat)

    def test_06_existing_kft_and_all_six_panels_plus_document_endpoint(self):
        doc_text = (
            b"Hemoglobin: 14.5 g/dL\n"
            b"T. Chol: 185 mg/dL\n"
            b"Fasting Blood Glucose: 92 mg/dL\n"
            b"SCr: 1.0 mg/dL\n"
            b"eGFR: 68 mL/min/1.73m\xc2\xb2\n"
            b"ALT: 25 U/L\n"
            b"TSH: 2.1 uIU/mL\n"
        )
        code, res = web_app.process_document_upload(
            doc_text,
            "six_panels_egfr_65.txt",
            "text/plain",
            {"gender": "male", "age_years": "65"},
        )
        self.assertEqual(code, 200)
        report = res["clinical_report"]
        self.assertEqual(report["total_metrics"], 7)
        self.assertEqual(report["normal_metrics"], 6)
        self.assertEqual(report["abnormal_metrics"], 0)
        self.assertEqual(report["inconclusive_metrics"], 0)
        egfr_f = next(f for f in report["findings"] if f["metric_id"] == "egfr")
        self.assertEqual(egfr_f["clinical_category"], "G2")
        self.assertEqual(egfr_f["status"], "Mildly Decreased")

    def test_07_frontend_renders_g2_mildly_decreased_never_plain_normal(self):
        with open(os.path.join(PROJECT_ROOT, "website", "script.js"), "r", encoding="utf-8") as f:
            js_src = f.read()
        self.assertIn("KDIGO G2: Mildly Decreased GFR", js_src)
        self.assertIn("badge-neutral", js_src)
        self.assertIn("KDIGO Category: ${escapeHtml(m.clinicalCategory)}", js_src)
        self.assertIn("escapeHtml(m.displayStatus || m.status)", js_src)


if __name__ == "__main__":
    unittest.main()
