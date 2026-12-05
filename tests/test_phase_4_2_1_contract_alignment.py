"""
Phase 4.2.1 Product Contract Alignment Regression Tests.
Covers:
- Numeric patient age contract (18-120) across POST /analyze and POST /analyze-document
- Removal of misleading report-category selector and ignored parameter
- README alignment with implemented 20 biomarkers and 4 clinical panels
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

from website import app as web_app


def _post_analyze(payload_dict: dict):
    body = json.dumps(payload_dict).encode("utf-8")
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


class TestPhase421AgeContract(unittest.TestCase):
    """Tests consistent numeric age validation and clinical propagation across both endpoints."""

    def test_01_valid_numeric_age_reaches_egfr_evaluation_both_endpoints(self):
        code_a, res_a = _post_analyze({
            "query": "eGFR: 95 mL/min",
            "gender": "male",
            "age_years": 30,
        })
        self.assertEqual(code_a, 200)
        self.assertEqual(res_a["normal_metrics"], 1)
        self.assertEqual(res_a["inconclusive_metrics"], 0)

        code_d, res_d = web_app.process_document_upload(
            b"eGFR: 95 mL/min\n",
            "egfr.txt",
            "text/plain",
            {"gender": "male", "age_years": "30"},
        )
        self.assertEqual(code_d, 200)
        self.assertEqual(res_d["eligible_observation_count"], 1)
        self.assertEqual(res_d["clinical_report"]["normal_metrics"], 1)
        self.assertEqual(res_d["clinical_report"]["inconclusive_metrics"], 0)

    def test_02_missing_age_not_silently_defaulted_egfr_remains_inconclusive(self):
        code_a, res_a = _post_analyze({
            "query": "eGFR: 95 mL/min",
            "gender": "male",
        })
        self.assertEqual(code_a, 200)
        self.assertEqual(res_a["normal_metrics"], 0)
        self.assertEqual(res_a["inconclusive_metrics"], 1)

        code_d, res_d = web_app.process_document_upload(
            b"eGFR: 95 mL/min\n",
            "egfr_no_age.txt",
            "text/plain",
            {"gender": "male", "age_years": ""},
        )
        self.assertEqual(code_d, 200)
        self.assertEqual(res_d["clinical_report"]["normal_metrics"], 0)
        self.assertEqual(res_d["clinical_report"]["inconclusive_metrics"], 1)

    def test_03_non_numeric_categorical_age_rejected_both_endpoints(self):
        for bad_age in ("adult", "senior", "young", "abc", True):
            code_a, res_a = _post_analyze({
                "query": "Fasting Blood Glucose: 95 mg/dL",
                "gender": "male",
                "age_years": bad_age,
            })
            self.assertEqual(code_a, 400)
            self.assertEqual(res_a["error"]["code"], "INVALID_AGE")

        for bad_str in ("adult", "senior", "young", "abc"):
            code_d, res_d = web_app.process_document_upload(
                b"Fasting Blood Glucose: 95 mg/dL\n",
                "bad_age.txt",
                "text/plain",
                {"gender": "male", "age_years": bad_str},
            )
            self.assertEqual(code_d, 400)
            self.assertEqual(res_d["error"]["code"], "INVALID_AGE")
            self.assertIsNone(res_d["clinical_report"])

    def test_04_out_of_range_age_rejected_both_endpoints(self):
        for out_age in (17, 0, -5, 121):
            code_a, res_a = _post_analyze({
                "query": "Fasting Blood Glucose: 95 mg/dL",
                "gender": "male",
                "age_years": out_age,
            })
            self.assertEqual(code_a, 400)
            self.assertEqual(res_a["error"]["code"], "AGE_OUT_OF_SUPPORTED_RANGE")

            code_d, res_d = web_app.process_document_upload(
                b"Fasting Blood Glucose: 95 mg/dL\n",
                "oor_age.txt",
                "text/plain",
                {"gender": "male", "age_years": str(out_age)},
            )
            self.assertEqual(code_d, 400)
            self.assertEqual(res_d["error"]["code"], "AGE_OUT_OF_SUPPORTED_RANGE")
            self.assertIsNone(res_d["clinical_report"])

    def test_05_age_45_valid_for_glucose_and_egfr_kdigo_category(self):
        code_a, res_a = _post_analyze({
            "query": "Fasting Blood Glucose: 95 mg/dL\neGFR: 95 mL/min",
            "gender": "male",
            "age_years": 45,
        })
        self.assertEqual(code_a, 200)
        self.assertEqual(res_a["normal_metrics"], 2)
        self.assertEqual(res_a["inconclusive_metrics"], 0)
        egfr_finding = next(f for f in res_a["findings"] if f["metric_id"] == "egfr")
        self.assertEqual(egfr_finding["clinical_category"], "G1")


class TestPhase421CategoryAndReadmeAlignment(unittest.TestCase):
    """Tests removal of unsupported category UI/fields and README accuracy."""

    def test_06_unsupported_category_control_and_claims_removed_from_frontend(self):
        with open(os.path.join(PROJECT_ROOT, "website", "index.html"), "r", encoding="utf-8") as f:
            html_src = f.read()
        with open(os.path.join(PROJECT_ROOT, "website", "script.js"), "r", encoding="utf-8") as f:
            js_src = f.read()

        self.assertNotIn("report-category", html_src)
        self.assertNotIn("Liver Function (LFT)", html_src)
        self.assertNotIn("liver enzymes", html_src)
        self.assertNotIn("Select a sample case", html_src)
        self.assertIn('type="number" id="patient-age"', html_src)

        self.assertNotIn("report-category", js_src)
        self.assertIn("age_years", js_src)

    def test_07_unexpected_category_form_field_rejected_by_analyze_document(self):
        boundary = "cattestboundary"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="t.txt"\r\n'
            f"Content-Type: text/plain\r\n\r\n"
            f"Fasting Blood Glucose: 95 mg/dL\n\r\n"
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="category"\r\n\r\n'
            f"liver\r\n"
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        _, _, _, _, err = web_app.parse_multipart_upload(
            f"multipart/form-data; boundary={boundary}", body
        )
        self.assertIsNotNone(err)
        self.assertEqual(err[0], 400)
        self.assertEqual(err[1], "UNEXPECTED_FORM_FIELD")

    def test_08_readme_contains_accurate_claims_and_no_stale_features(self):
        with open(os.path.join(PROJECT_ROOT, "README.md"), "r", encoding="utf-8") as f:
            readme = f.read()

        for stale in (
            "40+ clinical parameters",
            "MCV, MCH, Ferritin",
            "1-Click Pre-loaded Clinical Cases",
            "runs fully standalone client-side",
        ):
            self.assertNotIn(stale, readme)

        self.assertIn("27 LOINC 2.83-verified biomarkers", readme)
        self.assertIn("6 clinical panels", readme)
        self.assertIn("18–39", readme)
        self.assertIn("POST /analyze-document", readme)

    def test_09_gestational_weeks_below_18_preserved_without_affecting_age_validation(self):
        from unittest.mock import patch

        self.assertEqual(web_app._parse_gestational_weeks("12"), 12.0)
        self.assertEqual(web_app._parse_gestational_weeks("12.5"), 12.5)
        self.assertEqual(web_app._parse_gestational_weeks("6"), 6.0)
        self.assertEqual(web_app._parse_gestational_weeks("40"), 40.0)
        self.assertIsNone(web_app._parse_gestational_weeks(None))
        self.assertIsNone(web_app._parse_gestational_weeks(""))
        self.assertIsNone(web_app._parse_gestational_weeks("invalid"))

        # Confirm patient age validation still enforces 18-120
        _, err_under = web_app.parse_and_validate_age("12")
        self.assertIsNotNone(err_under)
        self.assertEqual(err_under[1], "AGE_OUT_OF_SUPPORTED_RANGE")

        # Confirm process_document_upload forwards gestational_age_weeks=12.0 to DiagnosticEngine
        with patch.object(
            web_app.engine,
            "analyze_normalized_observations",
            wraps=web_app.engine.analyze_normalized_observations,
        ) as wrapped_eval:
            code, res = web_app.process_document_upload(
                b"Fasting Blood Glucose: 95 mg/dL\n",
                "gest.txt",
                "text/plain",
                {
                    "gender": "female",
                    "age_years": "28",
                    "pregnancy_status": "PREGNANT",
                    "gestational_age_weeks": "12",
                },
            )
            self.assertEqual(code, 200)
            wrapped_eval.assert_called_once()
            self.assertEqual(wrapped_eval.call_args.kwargs["gestational_age_weeks"], 12.0)
            self.assertEqual(wrapped_eval.call_args.kwargs["age"], 28.0)


if __name__ == "__main__":
    unittest.main()
