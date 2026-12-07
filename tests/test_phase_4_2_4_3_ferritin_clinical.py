"""
Phase 4.2.4.3 Safety & Regression Tests — Ferritin & Inflammation-Aware Clinical Evaluation.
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

from clinical_engine.domain.schemas import (
    DiagnosticThreshold,
    MetricStatus,
    PatientContext,
    ThresholdApplicabilityStatus,
)
from clinical_engine.pipeline.engine import DiagnosticEngine
from clinical_engine.pipeline.selector import DeterministicClinicalSelector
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


class TestPhase4243FerritinClinicalEvaluation(unittest.TestCase):
    """Safety and clinical integration tests for Ferritin (2276-4), CRP (1988-5), and AGP (2685-6)."""

    @classmethod
    def setUpClass(cls):
        cls.repo = SQLClinicalRepository()
        cls.engine = DiagnosticEngine(cls.repo)

    def test_01_biomarkers_registered_with_verified_loinc_and_zero_fabricated_intervals(self):
        metrics = {m.metric_id: m for m in self.repo.list_all_metrics()}
        self.assertEqual(metrics["ferritin"].loinc_code, "2276-4")
        self.assertEqual(metrics["crp"].loinc_code, "1988-5")
        self.assertEqual(metrics["agp"].loinc_code, "2685-6")

        # Zero fabricated universal laboratory reference intervals
        for mid in ("ferritin", "crp", "agp"):
            res = self.repo.get_contextual_metric_reference(
                mid, PatientContext(age_years=35, biological_sex="male", is_pregnant=False)
            )
            self.assertFalse(res.is_conclusive)
            self.assertEqual(res.inconclusive_code, "NO_INTERVALS_CONFIGURED")

    def test_02_low_ferritin_without_inflammation_derived_from_crp_and_agp(self):
        code, res = _post_analyze({
            "query": "Ferritin: 12 ng/mL\nCRP: 0.2 mg/dL\nAGP: 80 mg/dL",
            "gender": "female",
            "pregnancy_status": "not_pregnant",
            "menstrual_status": "MENSTRUATING",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 30,
        })
        self.assertEqual(code, 200)
        by_id = {f["metric_id"]: f for f in res["findings"]}
        # CRP 0.2 mg/dL = 2.0 mg/L (<= 5); AGP 80 mg/dL = 0.8 g/L (<= 1)
        self.assertEqual(by_id["crp"]["detected_value"], 2.0)
        self.assertEqual(by_id["crp"]["status"], "Normal")
        self.assertEqual(by_id["agp"]["detected_value"], 0.8)
        self.assertEqual(by_id["agp"]["status"], "Normal")
        self.assertEqual(by_id["ferritin"]["detected_value"], 12.0)
        self.assertEqual(by_id["ferritin"]["unit"], "ug/L")
        self.assertEqual(by_id["ferritin"]["status"], "Low")
        self.assertIn("< 15 ug/L", by_id["ferritin"]["clinical_category"])
        self.assertIn("not an autonomous medical diagnosis", by_id["ferritin"]["clinical_note"])

    def test_03_low_ferritin_with_inflammation_derived_from_crp_or_agp(self):
        # CRP > 5 mg/L -> inflammation PRESENT -> ferritin < 70 ug/L flagged Low
        code, res = _post_analyze({
            "query": "Ferritin: 45 ug/L\nCRP: 12 mg/L",
            "gender": "male",
            "age_years": 40,
        })
        self.assertEqual(code, 200)
        by_id = {f["metric_id"]: f for f in res["findings"]}
        self.assertEqual(by_id["crp"]["status"], "Elevated")
        self.assertEqual(by_id["ferritin"]["status"], "Low")
        self.assertIn("< 70 ug/L", by_id["ferritin"]["clinical_category"])

        # AGP > 1 g/L -> inflammation PRESENT
        code2, res2 = _post_analyze({
            "query": "Ferritin: 55 ug/L\nAGP: 1.4 g/L",
            "gender": "female",
            "pregnancy_status": "not_pregnant",
            "age_years": 35,
        })
        self.assertEqual(code2, 200)
        by_id2 = {f["metric_id"]: f for f in res2["findings"]}
        self.assertEqual(by_id2["agp"]["status"], "Elevated")
        self.assertEqual(by_id2["ferritin"]["status"], "Low")

    def test_04_elevated_ferritin_female_male_and_non_healthy_500_thresholds(self):
        # Female > 150 ug/L without inflammation -> Elevated
        c_f, r_f = _post_analyze({
            "query": "Ferritin: 165 ug/L\nCRP: 1.0 mg/L\nAGP: 0.7 g/L",
            "gender": "female",
            "pregnancy_status": "not_pregnant",
            "menstrual_status": "MENSTRUATING",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 35,
        })
        self.assertEqual(c_f, 200)
        f_fem = next(f for f in r_f["findings"] if f["metric_id"] == "ferritin")
        self.assertEqual(f_fem["status"], "Elevated")
        self.assertIn("> 150", f_fem["clinical_category"])

        # Male 165 ug/L without inflammation -> Normal (cutoff > 200); 220 ug/L -> Elevated
        c_m1, r_m1 = _post_analyze({
            "query": "Ferritin: 165 ug/L\nCRP: 1.0 mg/L\nAGP: 0.7 g/L",
            "gender": "male",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 35,
        })
        self.assertEqual(c_m1, 200)
        f_m1 = next(f for f in r_m1["findings"] if f["metric_id"] == "ferritin")
        self.assertEqual(f_m1["status"], "Normal")

        c_m2, r_m2 = _post_analyze({
            "query": "Ferritin: 220 ug/L\nCRP: 1.0 mg/L\nAGP: 0.7 g/L",
            "gender": "male",
            "health_status": "APPARENTLY_HEALTHY",
            "age_years": 35,
        })
        self.assertEqual(c_m2, 200)
        f_m2 = next(f for f in r_m2["findings"] if f["metric_id"] == "ferritin")
        self.assertEqual(f_m2["status"], "Elevated")
        self.assertIn("> 200", f_m2["clinical_category"])

        # Non-healthy adult (age >= 20, inflammation PRESENT, health_status=NON_HEALTHY) > 500 ug/L -> Elevated
        c_inf, r_inf = _post_analyze({
            "query": "Ferritin: 550 ug/L\nCRP: 15 mg/L",
            "gender": "male",
            "health_status": "NON_HEALTHY",
            "age_years": 45,
        })
        self.assertEqual(c_inf, 200)
        f_inf = next(f for f in r_inf["findings"] if f["metric_id"] == "ferritin")
        self.assertEqual(f_inf["status"], "Elevated")
        self.assertIn("> 500", f_inf["clinical_category"])

    def test_05_unknown_inflammation_missing_crp_or_missing_agp_remain_inconclusive(self):
        # 1. No CRP or AGP -> UNKNOWN -> Inconclusive (never treated as ABSENT)
        c1, r1 = _post_analyze({"query": "Ferritin: 12 ug/L", "gender": "male", "age_years": 35})
        self.assertEqual(c1, 200)
        self.assertEqual(r1["findings"][0]["status"], "Inconclusive")
        self.assertIsNone(r1["health_score"])
        self.assertEqual(r1["risk_level"], "Inconclusive")

        # 2. Missing AGP (CRP <= 5 alone) -> Ferritin remains Inconclusive
        c2, r2 = _post_analyze({"query": "Ferritin: 12 ug/L\nCRP: 2.0 mg/L", "gender": "male", "age_years": 35})
        self.assertEqual(c2, 200)
        f2 = next(f for f in r2["findings"] if f["metric_id"] == "ferritin")
        self.assertEqual(f2["status"], "Inconclusive")

        # 3. Missing CRP (AGP <= 1 alone) -> Ferritin remains Inconclusive
        c3, r3 = _post_analyze({"query": "Ferritin: 12 ug/L\nAGP: 0.7 g/L", "gender": "male", "age_years": 35})
        self.assertEqual(c3, 200)
        f3 = next(f for f in r3["findings"] if f["metric_id"] == "ferritin")
        self.assertEqual(f3["status"], "Inconclusive")

        # 4. Contradictory context (CRP > 5 mg/L + explicit ABSENT) -> Inconclusive
        c4, r4 = _post_analyze({
            "query": "Ferritin: 45 ug/L\nCRP: 12 mg/L",
            "gender": "male",
            "age_years": 35,
            "inflammation_status": "ABSENT",
        })
        self.assertEqual(c4, 200)
        f4 = next(f for f in r4["findings"] if f["metric_id"] == "ferritin")
        self.assertEqual(f4["status"], "Inconclusive")

    def test_06_invalid_units_missing_sex_unsupported_age_and_pregnancy_rejected(self):
        # Invalid units
        c_u, r_u = _post_analyze({
            "query": "Ferritin: 25 mg/dL\nCRP: 5 IU/L\nAGP: 1 %",
            "gender": "male",
            "age_years": 35,
        })
        self.assertEqual(c_u, 200)
        self.assertEqual(r_u["inconclusive_metrics"], 3)

        # Missing biological sex when ABSENT (overload cutoffs >150/>200 require sex)
        p_nosex = PatientContext(age_years=35, biological_sex=None, is_pregnant=False, inflammation_status="ABSENT")
        f_nosex = self.engine.evaluate_observation("Ferritin", 180.0, "ug/L", p_nosex)
        self.assertEqual(f_nosex.status, MetricStatus.INCONCLUSIVE)

        # Unsupported pediatric age (< 18) rejected at API and engine
        c_ped, r_ped = _post_analyze({"query": "Ferritin: 12 ug/L", "gender": "male", "age_years": 17})
        self.assertEqual(c_ped, 400)
        self.assertEqual(r_ped["error"]["code"], "AGE_OUT_OF_SUPPORTED_RANGE")

        p_ped = PatientContext(age_years=17, biological_sex="male", is_pregnant=False, inflammation_status="ABSENT")
        f_ped = self.engine.evaluate_observation("Ferritin", 12.0, "ug/L", p_ped)
        self.assertEqual(f_ped.status, MetricStatus.INCONCLUSIVE)

        # Pregnancy -> Inconclusive
        p_preg = PatientContext(age_years=28, biological_sex="female", is_pregnant=True, inflammation_status="ABSENT")
        f_preg = self.engine.evaluate_observation("Ferritin", 12.0, "ug/L", p_preg)
        self.assertEqual(f_preg.status, MetricStatus.INCONCLUSIVE)

    def test_07_conflicting_thresholds_and_single_biomarker_safety_and_panel_compatibility(self):
        # Conflicting thresholds rejected safely
        dt1 = DiagnosticThreshold(
            metric_id="ferritin", condition_name="Conflict", cutoff_value=15.0, comparison_operator="<",
            unit="ug/L", requires_repeat_confirmation=False, clinical_criteria="A",
            source_guideline="G1", verification_status="VERIFIED", gender="all", inflammation_status="ABSENT",
        )
        dt2 = DiagnosticThreshold(
            metric_id="ferritin", condition_name="Conflict", cutoff_value=30.0, comparison_operator="<",
            unit="ug/L", requires_repeat_confirmation=False, clinical_criteria="B",
            source_guideline="G2", verification_status="VERIFIED", gender="male", inflammation_status="ABSENT",
        )
        res_conf = DeterministicClinicalSelector.select_applicable_thresholds(
            [dt1, dt2], PatientContext(age_years=35, biological_sex="male", is_pregnant=False, inflammation_status="ABSENT")
        )
        self.assertEqual(res_conf.status, ThresholdApplicabilityStatus.CONFLICTING_THRESHOLDS)

        # Existing six panels + eGFR + Iron/Inflammation via /analyze-document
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
            doc, "all_panels_with_ferritin.txt", "text/plain",
            {"gender": "male", "age_years": "65", "health_status": "APPARENTLY_HEALTHY"},
        )
        self.assertEqual(code, 200)
        report = doc_res["clinical_report"]
        self.assertEqual(report["total_metrics"], 10)
        self.assertEqual(report["abnormal_metrics"], 0)
        self.assertEqual(report["inconclusive_metrics"], 0)
        by_id = {f["metric_id"]: f for f in report["findings"]}
        self.assertEqual(by_id["egfr"]["clinical_category"], "G2")
        self.assertEqual(by_id["ferritin"]["status"], "Normal")


if __name__ == "__main__":
    unittest.main()
