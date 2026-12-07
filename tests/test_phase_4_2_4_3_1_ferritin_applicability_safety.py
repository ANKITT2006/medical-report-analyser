"""
Phase 4.2.4.3.1 Regression Tests — Ferritin Clinical Applicability Safety Correction.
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

from clinical_engine.domain.schemas import HealthStatus, MenstrualStatus, PatientContext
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


class TestPhase42431FerritinApplicabilitySafety(unittest.TestCase):
    """Tests for menstrual_status, health_status, >500 deferral, and clinical safety notices."""

    def test_01_menstruating_female_threshold_150(self):
        c, r = _post_analyze({
            "query": "Ferritin: 165 ug/L\nCRP: 1.0 mg/L\nAGP: 0.7 g/L",
            "gender": "female",
            "pregnancy_status": "not_pregnant",
            "menstrual_status": "MENSTRUATING",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 28,
        })
        self.assertEqual(c, 200)
        f = next(x for x in r["findings"] if x["metric_id"] == "ferritin")
        self.assertEqual(f["status"], "Elevated")
        self.assertIn("> 150", f["clinical_category"])

    def test_02_non_menstruating_female_threshold_200(self):
        # 165 ug/L is Normal for non-menstruating female (cutoff > 200)
        c1, r1 = _post_analyze({
            "query": "Ferritin: 165 ug/L\nCRP: 1.0 mg/L\nAGP: 0.7 g/L",
            "gender": "female",
            "pregnancy_status": "not_pregnant",
            "menstrual_status": "NOT_MENSTRUATING",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 58,
        })
        self.assertEqual(c1, 200)
        f1 = next(x for x in r1["findings"] if x["metric_id"] == "ferritin")
        self.assertEqual(f1["status"], "Normal")

        # 220 ug/L is Elevated for non-menstruating female (> 200)
        c2, r2 = _post_analyze({
            "query": "Ferritin: 220 ug/L\nCRP: 1.0 mg/L\nAGP: 0.7 g/L",
            "gender": "female",
            "pregnancy_status": "not_pregnant",
            "menstrual_status": "NOT_MENSTRUATING",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 58,
        })
        self.assertEqual(c2, 200)
        f2 = next(x for x in r2["findings"] if x["metric_id"] == "ferritin")
        self.assertEqual(f2["status"], "Elevated")
        self.assertIn("> 200", f2["clinical_category"])

    def test_03_male_threshold_200(self):
        c, r = _post_analyze({
            "query": "Ferritin: 220 ug/L\nCRP: 1.0 mg/L\nAGP: 0.7 g/L",
            "gender": "male",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 40,
        })
        self.assertEqual(c, 200)
        f = next(x for x in r["findings"] if x["metric_id"] == "ferritin")
        self.assertEqual(f["status"], "Elevated")
        self.assertIn("> 200", f["clinical_category"])

    def test_04_missing_menstrual_status_for_female_never_inferred_returns_inconclusive(self):
        p = PatientContext(age_years=25, biological_sex="female", is_pregnant=False)
        self.assertEqual(p.menstrual_status, MenstrualStatus.UNKNOWN.value)

        c, r = _post_analyze({
            "query": "Ferritin: 165 ug/L\nCRP: 1.0 mg/L\nAGP: 0.7 g/L",
            "gender": "female",
            "pregnancy_status": "not_pregnant",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 25,
        })
        self.assertEqual(c, 200)
        f = next(x for x in r["findings"] if x["metric_id"] == "ferritin")
        self.assertEqual(f["status"], "Inconclusive")
        self.assertIn("menstrual_status", f["clinical_note"])

    def test_05_contradictory_menstrual_and_pregnancy_context_inconclusive(self):
        # Male + MENSTRUATING -> Inconclusive
        c1, r1 = _post_analyze({
            "query": "Ferritin: 165 ug/L\nCRP: 1.0 mg/L\nAGP: 0.7 g/L",
            "gender": "male",
            "menstrual_status": "MENSTRUATING",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 35,
        })
        self.assertEqual(c1, 200)
        f1 = next(x for x in r1["findings"] if x["metric_id"] == "ferritin")
        self.assertEqual(f1["status"], "Inconclusive")

        # Pregnant + MENSTRUATING -> Inconclusive
        c2, r2 = _post_analyze({
            "query": "Ferritin: 165 ug/L\nCRP: 1.0 mg/L\nAGP: 0.7 g/L",
            "gender": "female",
            "pregnancy_status": "pregnant",
            "menstrual_status": "MENSTRUATING",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 28,
        })
        self.assertEqual(c2, 200)
        f2 = next(x for x in r2["findings"] if x["metric_id"] == "ferritin")
        self.assertEqual(f2["status"], "Inconclusive")

    def test_06_missing_health_status_and_no_inference_from_normal_crp_agp(self):
        p = PatientContext(age_years=35, biological_sex="male", is_pregnant=False)
        self.assertEqual(p.health_status, HealthStatus.UNKNOWN.value)

        # Normal CRP + AGP must NOT infer APPARENTLY_HEALTHY -> Ferritin remains Inconclusive
        c, r = _post_analyze({
            "query": "Ferritin: 12 ug/L\nCRP: 1.0 mg/L\nAGP: 0.7 g/L",
            "gender": "male",
            "age_years": 35,
        })
        self.assertEqual(c, 200)
        f = next(x for x in r["findings"] if x["metric_id"] == "ferritin")
        self.assertEqual(f["status"], "Inconclusive")
        self.assertIn("health_status", f["clinical_note"])

    def test_07_gt_500_threshold_deferred_when_non_healthy_unavailable(self):
        # CRP > 5 mg/L alone (health_status=UNKNOWN) must NOT apply > 500 non-healthy threshold
        c1, r1 = _post_analyze({
            "query": "Ferritin: 550 ug/L\nCRP: 15 mg/L",
            "gender": "male",
            "age_years": 45,
        })
        self.assertEqual(c1, 200)
        f1 = next(x for x in r1["findings"] if x["metric_id"] == "ferritin")
        self.assertEqual(f1["status"], "Inconclusive")
        self.assertIn("deferred", f1["clinical_note"].lower())

        # Explicitly NON_HEALTHY -> > 500 applies
        c2, r2 = _post_analyze({
            "query": "Ferritin: 550 ug/L\nCRP: 15 mg/L",
            "gender": "male",
            "health_status": "NON_HEALTHY",
            "age_years": 45,
        })
        self.assertEqual(c2, 200)
        f2 = next(x for x in r2["findings"] if x["metric_id"] == "ferritin")
        self.assertEqual(f2["status"], "Elevated")
        self.assertIn("> 500", f2["clinical_category"])

    def test_08_low_ferritin_with_established_vs_unknown_inflammation(self):
        # Established inflammation (CRP > 5) -> < 70 ug/L applies
        c1, r1 = _post_analyze({
            "query": "Ferritin: 45 ug/L\nCRP: 12 mg/L",
            "gender": "male",
            "age_years": 40,
        })
        self.assertEqual(c1, 200)
        f1 = next(x for x in r1["findings"] if x["metric_id"] == "ferritin")
        self.assertEqual(f1["status"], "Low")
        self.assertIn("< 70", f1["clinical_category"])

        # Unknown inflammation -> Inconclusive
        c2, r2 = _post_analyze({
            "query": "Ferritin: 45 ug/L",
            "gender": "male",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 40,
        })
        self.assertEqual(c2, 200)
        self.assertEqual(r2["findings"][0]["status"], "Inconclusive")

    def test_09_elevated_ferritin_includes_additional_evaluation_warning_and_no_diagnosis(self):
        c, r = _post_analyze({
            "query": "Ferritin: 250 ug/L\nCRP: 1.0 mg/L\nAGP: 0.7 g/L",
            "gender": "male",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 40,
        })
        self.assertEqual(c, 200)
        f = next(x for x in r["findings"] if x["metric_id"] == "ferritin")
        self.assertEqual(f["status"], "Elevated")
        self.assertIn("additional clinical and laboratory evaluation is required", f["clinical_note"])
        self.assertIn("not an autonomous medical diagnosis", f["clinical_note"])

    def test_10_api_validation_and_existing_egfr_six_panel_compatibility(self):
        # Invalid menstrual_status / health_status rejected with 400 on both endpoints
        c_ms, r_ms = _post_analyze({
            "query": "Ferritin: 50 ug/L",
            "gender": "female",
            "age_years": 30,
            "menstrual_status": "INVALID",
        })
        self.assertEqual(c_ms, 400)
        self.assertEqual(r_ms["error"]["code"], "INVALID_MENSTRUAL_STATUS")

        c_hs, r_hs = web_app.process_document_upload(
            b"Ferritin: 50 ug/L\n", "bad_hs.txt", "text/plain",
            {"gender": "male", "age_years": "30", "health_status": "SICK"},
        )
        self.assertEqual(c_hs, 400)
        self.assertEqual(r_hs["error"]["code"], "INVALID_HEALTH_STATUS")

        # Existing six panels + eGFR + Ferritin via /analyze-document
        doc = (
            b"Hemoglobin: 14.5 g/dL\n"
            b"T. Chol: 185 mg/dL\n"
            b"Fasting Blood Glucose: 92 mg/dL\n"
            b"SCr: 1.0 mg/dL\n"
            b"eGFR: 68 mL/min/1.73m\xc2\xb2\n"
            b"ALT: 25 U/L\n"
            b"TSH: 2.1 uIU/mL\n"
            b"Ferritin: 85 ng/mL\n"
            b"CRP: 2.0 mg/L\n"
            b"AGP: 0.7 g/L\n"
        )
        code, doc_res = web_app.process_document_upload(
            doc, "all_panels_v2.txt", "text/plain",
            {"gender": "male", "age_years": "65", "health_status": "APPARENTLY_HEALTHY"},
        )
        self.assertEqual(code, 200)
        rep = doc_res["clinical_report"]
        self.assertEqual(rep["total_metrics"], 10)
        self.assertEqual(rep["abnormal_metrics"], 0)
        self.assertEqual(rep["inconclusive_metrics"], 0)


if __name__ == "__main__":
    unittest.main()
