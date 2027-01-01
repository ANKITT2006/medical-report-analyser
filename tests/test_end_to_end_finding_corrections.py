import io
import json
import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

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


class TestEndToEndFindingCorrections(unittest.TestCase):
    """Regression tests for WBC status serialization/rendering, LDL target provenance, and rule-based score labeling."""

    def test_01_wbc_8400_normal_and_ldl_110_above_desirable_target_and_score_88(self):
        report_text = (
            "Hemoglobin: 14.5 g/dL\n"
            "WBC Count: 8,400 /uL\n"
            "Platelet Count: 250,000 /uL\n"
            "Fasting Glucose: 90 mg/dL\n"
            "Total Cholesterol: 180 mg/dL\n"
            "LDL Cholesterol: 110 mg/dL\n"
            "HDL Cholesterol: 55 mg/dL\n"
            "Triglycerides: 120 mg/dL"
        )
        code, res = _post_analyze({"query": report_text, "gender": "male", "age_years": 35})
        self.assertEqual(code, 200)
        self.assertEqual(res["normal_metrics"], 7)
        self.assertEqual(res["abnormal_metrics"], 1)
        self.assertEqual(res["health_score"], 88)

        # 1. WBC Count: 8,400 /uL -> Normal, non-empty status
        wbc = next(f for f in res["findings"] if f["metric_id"] == "wbc")
        self.assertEqual(wbc["detected_value"], 8400.0)
        self.assertEqual(wbc["unit"], "/uL")
        self.assertEqual(wbc["status"], "Normal")
        self.assertFalse(wbc["is_abnormal"])
        self.assertEqual(wbc["reference_range_text"], "4000.0 - 11000.0 /uL")

        # 2. LDL Cholesterol: 110 mg/dL -> risk-stratified target wording + LAI targets
        ldl = next(f for f in res["findings"] if f["metric_id"] == "ldl")
        self.assertEqual(ldl["detected_value"], 110.0)
        self.assertEqual(ldl["status"], "Elevated")
        self.assertIn("Desirable Target: < 100 mg/dL", ldl["reference_range_text"])
        self.assertIn("Lipid Association of India", ldl["clinical_note"])
        self.assertIn("< 70 mg/dL", ldl["clinical_note"])
        self.assertIn("< 50 mg/dL", ldl["clinical_note"])
        self.assertIn("Not a universal biological reference limit", ldl["clinical_note"])
        self.assertIn("statin-eligibility", ldl["clinical_note"])

        # 3. Internal rule-based score disclaimer in narrative
        self.assertIn("unvalidated internal rule-based index", res["clinical_narrative"])

    def test_02_frontend_rendering_and_css_guards(self):
        with open(os.path.join(PROJECT_ROOT, "website", "index.html"), "r", encoding="utf-8") as f:
            html_src = f.read()
        with open(os.path.join(PROJECT_ROOT, "website", "script.js"), "r", encoding="utf-8") as f:
            js_src = f.read()
        with open(os.path.join(PROJECT_ROOT, "website", "style.css"), "r", encoding="utf-8") as f:
            css_src = f.read()

        self.assertIn("Internal Rule-Based Score", html_src)
        self.assertIn("Unvalidated summary heuristic", html_src)
        self.assertIn("Above Desirable Target", js_src)
        self.assertIn("Internal Rule-Based Summary Score (Unvalidated)", js_src)
        self.assertIn("white-space: nowrap;", css_src)
        self.assertIn(".biomarkers-table td:last-child", css_src)

    def test_03_centralized_api_base_url_and_all_endpoints(self):
        with open(os.path.join(PROJECT_ROOT, "website", "script.js"), "r", encoding="utf-8") as f:
            js_src = f.read()

        # window.API_BASE_URL must be initialized before DOMContentLoaded and used in every fetch()
        api_def_idx = js_src.index("window.API_BASE_URL =")
        dom_idx = js_src.index("DOMContentLoaded")
        self.assertLess(api_def_idx, dom_idx)
        self.assertNotIn("fetch('http://127.0.0.1:5000", js_src)
        self.assertNotIn("${API_BASE_URL}", js_src)
        for endpoint in ("/health", "/metrics", "/analyze", "/analyze-document", "/cases"):
            self.assertIn(f"${{window.API_BASE_URL}}{endpoint}", js_src)

        # Verify /health and /metrics endpoints via MedicalReportHandler
        for get_path in ("/health", "/metrics"):
            h = object.__new__(web_app.MedicalReportHandler)
            h.path = get_path
            h.headers = {}
            h.wfile = io.BytesIO()
            st = {"code": None}
            h.send_response = lambda c, m=None, _s=st: _s.__setitem__("code", c)
            h.send_header = lambda k, v: None
            h.end_headers = lambda: None
            h.do_GET()
            self.assertEqual(st["code"], 200, get_path)
            data = json.loads(h.wfile.getvalue().decode("utf-8"))
            self.assertIn(data["status"], ("ok", "success"))


if __name__ == "__main__":
    unittest.main()
