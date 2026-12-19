"""
Phase 4.2.4.4 Regression Tests — Urine Albumin-to-Creatinine Ratio (uACR) Clinical Implementation.
"""

import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from email.message import Message

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from clinical_engine.domain.schemas import IngestionStatus, MetricStatus, ParsingStatus, PatientContext, RawObservation
from clinical_engine.pipeline.engine import DiagnosticEngine
from clinical_engine.pipeline.normalizer import BiomarkerResolutionStatus, CanonicalBiomarkerResolver, ObservationNormalizer
from clinical_engine.storage.repository import SQLClinicalRepository
from scripts.seed_clinical_data import seed_database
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


class TestPhase4244UacrClinicalImplementation(unittest.TestCase):
    """Comprehensive tests for uACR (canonical generic LOINC 9318-7), method-specific 14959-1, native-unit KDIGO A1-A3, and eGFR integration."""

    @classmethod
    def setUpClass(cls):
        cls.repo = SQLClinicalRepository()
        cls.resolver = CanonicalBiomarkerResolver(cls.repo)
        cls.normalizer = ObservationNormalizer(cls.repo)
        cls.engine = DiagnosticEngine(cls.repo)

    def test_01_biomarker_identification_loinc_and_urine_albumin_exclusion(self):
        metrics = {m.metric_id: m for m in self.repo.list_all_metrics()}
        self.assertIn("uacr", metrics)
        self.assertEqual(metrics["uacr"].loinc_code, "9318-7")
        self.assertEqual(metrics["uacr"].unit, "mg/g")

        # Generic 9318-7 resolves to uacr (mg/g compatible)
        bio_9318, st_9318, err_9318 = self.resolver.resolve("9318-7")
        self.assertEqual(st_9318, BiomarkerResolutionStatus.RESOLVED, err_9318)
        self.assertEqual(bio_9318["metric_id"], "uacr")
        self.assertEqual(bio_9318["loinc_code"], "9318-7")
        self.assertEqual(bio_9318["source_loinc_code"], "9318-7")
        self.assertEqual(bio_9318["loinc_mapping_basis"], "SOURCE_REPORTED_CODE")
        self.assertIsNone(bio_9318.get("method_qualifier"))
        self.assertEqual(bio_9318.get("compatible_units"), ["mg/g"])

        # Ratio code 32294-1 resolves to uacr (mg/mmol compatible)
        bio_32294, st_32294, err_32294 = self.resolver.resolve("32294-1")
        self.assertEqual(st_32294, BiomarkerResolutionStatus.RESOLVED, err_32294)
        self.assertEqual(bio_32294["metric_id"], "uacr")
        self.assertEqual(bio_32294["loinc_code"], "32294-1")
        self.assertEqual(bio_32294["loinc_mapping_basis"], "SOURCE_REPORTED_CODE")
        self.assertIsNone(bio_32294.get("method_qualifier"))
        self.assertEqual(bio_32294.get("compatible_units"), ["mg/mmol"])

        # Method-specific spot-urine LOINC codes (14959-1, 30000-4, 77253-3)
        for code_lbl, exp_code, exp_qual, exp_units in (
            ("14959-1", "14959-1", "Detection limit <= 20 mg/L", ["mg/g"]),
            ("14959-1 (Detection limit <= 20 mg/L)", "14959-1", "Detection limit <= 20 mg/L", ["mg/g"]),
            ("Microalbumin/Creatinine [Mass Ratio] in Urine by Detection limit <= 20 mg/L", "14959-1", "Detection limit <= 20 mg/L", ["mg/g"]),
            ("30000-4", "30000-4", "Detection limit <= 20 mg/L", ["mg/mmol"]),
            ("77253-3", "77253-3", "Detection limit <= 1.0 mg/L", ["mg/mmol"]),
        ):
            bio_q, st_q, err_q = self.resolver.resolve(code_lbl)
            self.assertEqual(st_q, BiomarkerResolutionStatus.RESOLVED, err_q)
            self.assertEqual(bio_q["metric_id"], "uacr")
            self.assertEqual(bio_q["loinc_code"], exp_code)
            self.assertEqual(bio_q["method_qualifier"], exp_qual)
            self.assertEqual(bio_q.get("compatible_units"), exp_units)

        # Excluded codes: mg/mol (89998-9), test-strip (30001-2, 20621-9), timed urine (13705-9, 14958-3, 77254-1, 59159-4, 76401-9, 44292-1)
        for excluded_code in (
            "89998-9", "30001-2", "20621-9",
            "13705-9", "14958-3", "77254-1", "59159-4", "76401-9", "44292-1",
        ):
            bio_ex, st_ex, msg_ex = self.resolver.resolve(excluded_code)
            self.assertIsNone(bio_ex, f"{excluded_code} must be excluded")
            self.assertEqual(st_ex, BiomarkerResolutionStatus.UNKNOWN)
            self.assertIn("Unsupported LOINC", msg_ex)

        for alias in (
            "uACR",
            "Urine ACR",
            "ACR",
            "Albumin/Creatinine Ratio",
            "Urine Albumin-to-Creatinine Ratio",
            "Microalbumin/Creatinine Ratio",
        ):
            bio, status, err = self.resolver.resolve(alias)
            self.assertEqual(status, BiomarkerResolutionStatus.RESOLVED, f"{alias}: {err}")
            self.assertEqual(bio["metric_id"], "uacr")

        # Urine albumin alone or urine creatinine alone must NEVER map to uACR or combine
        for non_uacr in ("Urine Albumin", "Microalbumin", "Urine Creatinine", "Albuminuria"):
            bio, status, _ = self.resolver.resolve(non_uacr)
            self.assertIsNone(bio, f"{non_uacr} must not resolve to uacr")
            self.assertEqual(status, BiomarkerResolutionStatus.UNKNOWN)

        code, res = _post_analyze({
            "query": "Urine Albumin: 45 mg/L\nUrine Creatinine: 100 mg/dL",
            "gender": "male",
            "age_years": 45,
        })
        self.assertEqual(code, 200)
        self.assertEqual(res["risk_level"], "Inconclusive")
        self.assertTrue(all(f["status"] == "Unknown Metric" for f in res["findings"]))

    def test_02_unit_normalization_precision_provenance_and_invalid_units(self):
        # mg/g (standard) and mg/mmol (* 8.84)
        obs_mg_g = RawObservation(
            raw_label="uACR", raw_value_text="25.5", detected_value=25.5,
            raw_unit="mg/g", parsing_status=ParsingStatus.PARSED,
        )
        n1 = self.normalizer.normalize_observation(obs_mg_g)
        self.assertEqual(n1.ingestion_status, IngestionStatus.VALID)
        self.assertEqual(n1.normalized_unit, "mg/g")
        self.assertAlmostEqual(n1.normalized_value, 25.5, places=4)
        self.assertEqual(n1.original_unit, "mg/g")

        obs_mmol = RawObservation(
            raw_label="Urine ACR", raw_value_text="3.5", detected_value=3.5,
            raw_unit="mg/mmol", parsing_status=ParsingStatus.PARSED,
        )
        n2 = self.normalizer.normalize_observation(obs_mmol)
        self.assertEqual(n2.ingestion_status, IngestionStatus.VALID)
        self.assertEqual(n2.normalized_unit, "mg/g")
        self.assertAlmostEqual(n2.normalized_value, 3.5 * 8.84, places=3)
        self.assertEqual(n2.original_unit, "mg/mmol")
        self.assertIsNotNone(n2.conversion_audit)

        # Unsupported units & invalid/negative values rejected
        for bad_unit in ("mg/L", "mg/dL", "g/L", "widgets/L"):
            obs_bad = RawObservation(
                raw_label="uACR", raw_value_text="45", detected_value=45.0,
                raw_unit=bad_unit, parsing_status=ParsingStatus.PARSED,
            )
            nb = self.normalizer.normalize_observation(obs_bad)
            self.assertEqual(nb.ingestion_status, IngestionStatus.UNSUPPORTED_UNIT, f"unit={bad_unit}")

        patient = PatientContext(age_years=50, biological_sex="male", is_pregnant=False)
        self.assertEqual(self.engine.evaluate_observation("uACR", -5.0, "mg/g", patient).status, MetricStatus.INCONCLUSIVE)
        self.assertEqual(self.engine.evaluate_observation("uACR", None, "mg/g", patient).status, MetricStatus.INCONCLUSIVE)
        self.assertEqual(self.engine.evaluate_observation("uACR", 25.0, "mg/L", patient).status, MetricStatus.INCONCLUSIVE)

    def test_03_kdigo_a1_a2_a3_exact_boundaries_in_both_units(self):
        patient = PatientContext(age_years=55, biological_sex="female", is_pregnant=False)
        cases = [
            # Native mg/g boundaries: <30 A1, 30-300 A2, >300 A3
            (0.0, "mg/g", "A1", MetricStatus.NORMAL, False),
            (29.99, "mg/g", "A1", MetricStatus.NORMAL, False),
            (30.0, "mg/g", "A2", MetricStatus.ELEVATED, True),
            (30.01, "mg/g", "A2", MetricStatus.ELEVATED, True),
            (299.99, "mg/g", "A2", MetricStatus.ELEVATED, True),
            (300.0, "mg/g", "A2", MetricStatus.ELEVATED, True),
            (300.01, "mg/g", "A3", MetricStatus.ELEVATED, True),
            # Native mg/mmol boundaries: <3 A1, 3-30 A2, >30 A3 (NOT evaluated via converted mg/g!)
            (0.0, "mg/mmol", "A1", MetricStatus.NORMAL, False),
            (2.99, "mg/mmol", "A1", MetricStatus.NORMAL, False),
            (3.0, "mg/mmol", "A2", MetricStatus.ELEVATED, True),   # 3.0 * 8.84 = 26.52 mg/g, MUST be A2 natively
            (3.01, "mg/mmol", "A2", MetricStatus.ELEVATED, True),
            (29.99, "mg/mmol", "A2", MetricStatus.ELEVATED, True),
            (30.0, "mg/mmol", "A2", MetricStatus.ELEVATED, True),
            (30.01, "mg/mmol", "A3", MetricStatus.ELEVATED, True), # 30.01 * 8.84 = 265.29 mg/g, MUST be A3 natively
        ]
        for val, unit, exp_cat, exp_status, exp_abn in cases:
            f = self.engine.evaluate_observation("uACR", val, unit, patient)
            self.assertEqual(f.clinical_category, exp_cat, f"val={val} {unit}")
            self.assertEqual(f.status, exp_status, f"val={val} {unit}")
            self.assertEqual(f.is_abnormal, exp_abn, f"val={val} {unit}")
            self.assertEqual(f.detected_value, val, f"native value preserved for {val} {unit}")
            self.assertEqual(f.unit, unit, f"native unit preserved for {val} {unit}")
            if unit == "mg/mmol":
                self.assertIsNotNone(f.conversion_applied)
                self.assertEqual(f.conversion_applied["original_unit"], "mg/mmol")
                self.assertEqual(f.conversion_applied["target_unit"], "mg/g")
                self.assertAlmostEqual(f.conversion_applied["converted_value"], round(val * 8.84, 4), places=4)
            self.assertIn("3 months", f.clinical_note)
            if exp_cat == "A1":
                self.assertIn("Does not prove kidney disease is absent", f.clinical_note)
            else:
                self.assertIn("Does not establish a standalone CKD diagnosis", f.clinical_note)

    def test_04_complementary_egfr_and_uacr_integration_and_safety(self):
        # 1. uACR without eGFR -> no combined summary, single-biomarker health_score=None, risk_level=Inconclusive
        c1, r1 = _post_analyze({"query": "uACR: 45 mg/g", "gender": "male", "age_years": 55})
        self.assertEqual(c1, 200)
        self.assertIsNone(r1["health_score"])
        self.assertEqual(r1["risk_level"], "Inconclusive")
        self.assertIsNone(r1["kidney_complementary_summary"])
        self.assertEqual(r1["findings"][0]["clinical_category"], "A2")

        # 2. eGFR without uACR -> no combined summary
        c2, r2 = _post_analyze({"query": "eGFR: 72 mL/min/1.73m²", "gender": "male", "age_years": 55})
        self.assertEqual(c2, 200)
        self.assertIsNone(r2["kidney_complementary_summary"])

        # 3. Both eGFR and uACR available -> complementary summary present, non-diagnostic
        c3, r3 = _post_analyze({
            "query": "eGFR: 72 mL/min/1.73m²\nuACR: 5.0 mg/mmol",
            "gender": "male",
            "age_years": 62,
        })
        self.assertEqual(c3, 200)
        ks = r3["kidney_complementary_summary"]
        self.assertIsNotNone(ks)
        self.assertEqual(ks["egfr_category"], "G2")
        self.assertEqual(ks["uacr_category"], "A2")
        self.assertIn("do not establish Chronic Kidney Disease", ks["note"])
        self.assertIn(">= 3 months", ks["note"])

        # 4. If eGFR is inconclusive (e.g., pregnant), no combined summary
        c4, r4 = _post_analyze({
            "query": "eGFR: 72 mL/min/1.73m²\nuACR: 20 mg/g",
            "gender": "female",
            "pregnancy_status": "pregnant",
            "age_years": 30,
        })
        self.assertEqual(c4, 200)
        self.assertIsNone(r4["kidney_complementary_summary"])
        self.assertEqual(r4["inconclusive_metrics"], 2)

    def test_05_document_upload_frontend_and_database_idempotency(self):
        # /analyze-document ingestion with native mg/mmol boundary (3.0 mg/mmol -> A2, 30.01 mg/mmol -> A3)
        doc = b"Test Name\tResult\tUnits\tReference Range\neGFR\t68\tmL/min/1.73m\xc2\xb2\t>= 60\nUrine ACR\t3.0\tmg/mmol\t< 3.0\n"
        code, doc_res = web_app.process_document_upload(
            doc, "renal_uacr.txt", "text/plain", {"gender": "male", "age_years": "65"}
        )
        self.assertEqual(code, 200)
        rep = doc_res["clinical_report"]
        self.assertEqual(rep["kidney_complementary_summary"]["egfr_category"], "G2")
        self.assertEqual(rep["kidney_complementary_summary"]["uacr_category"], "A2")
        uacr_f = next(f for f in rep["findings"] if f["metric_id"] == "uacr")
        self.assertEqual(uacr_f["detected_value"], 3.0)
        self.assertEqual(uacr_f["unit"], "mg/mmol")
        self.assertEqual(uacr_f["conversion_applied"]["original_unit"], "mg/mmol")
        self.assertAlmostEqual(uacr_f["conversion_applied"]["converted_value"], round(3.0 * 8.84, 4), places=4)

        # Verify /analyze and /analyze-document agree on 30.01 mg/mmol -> A3
        c_an, r_an = _post_analyze({"query": "uACR: 30.01 mg/mmol", "gender": "male", "age_years": 65})
        self.assertEqual(c_an, 200)
        self.assertEqual(r_an["findings"][0]["clinical_category"], "A3")
        self.assertEqual(r_an["findings"][0]["unit"], "mg/mmol")
        doc_a3 = b"Test Name\tResult\tUnits\tReference Range\nUrine ACR\t30.01\tmg/mmol\t< 3.0\n"
        c_doc3, r_doc3 = web_app.process_document_upload(
            doc_a3, "renal_uacr_a3.txt", "text/plain", {"gender": "male", "age_years": "65"}
        )
        self.assertEqual(c_doc3, 200)
        self.assertEqual(r_doc3["clinical_report"]["findings"][0]["clinical_category"], "A3")
        self.assertEqual(r_doc3["clinical_report"]["findings"][0]["unit"], "mg/mmol")

        # Multi-LOINC code-only API & document parity + source vs inferred provenance
        c_32294, r_32294 = _post_analyze({"query": "32294-1: 3.0 mg/mmol", "gender": "male", "age_years": 65})
        self.assertEqual(c_32294, 200)
        f_32294 = r_32294["findings"][0]
        self.assertEqual(f_32294["clinical_category"], "A2")
        self.assertEqual(f_32294["source_loinc_code"], "32294-1")
        self.assertEqual(f_32294["resolved_loinc_code"], "32294-1")
        self.assertEqual(f_32294["loinc_mapping_basis"], "SOURCE_REPORTED_CODE")
        self.assertIsNone(f_32294["loinc_method_qualifier"])

        # Text alias in mg/g and mg/mmol must keep source_loinc_code=None and record LABEL_AND_UNIT_INFERENCE
        c_txt_g, r_txt_g = _post_analyze({"query": "uACR: 25 mg/g", "gender": "male", "age_years": 65})
        self.assertEqual(c_txt_g, 200)
        fg = r_txt_g["findings"][0]
        self.assertIsNone(fg["source_loinc_code"])
        self.assertEqual(fg["resolved_loinc_code"], "9318-7")
        self.assertEqual(fg["loinc_mapping_basis"], "LABEL_AND_UNIT_INFERENCE")
        self.assertIsNone(fg["loinc_method_qualifier"])

        c_txt_m, r_txt_m = _post_analyze({"query": "uACR: 3.0 mg/mmol", "gender": "male", "age_years": 65})
        self.assertEqual(c_txt_m, 200)
        fm = r_txt_m["findings"][0]
        self.assertIsNone(fm["source_loinc_code"])
        self.assertEqual(fm["resolved_loinc_code"], "32294-1")
        self.assertEqual(fm["loinc_mapping_basis"], "LABEL_AND_UNIT_INFERENCE")
        self.assertIsNone(fm["loinc_method_qualifier"])

        # Additional accepted spot-urine codes: 30000-4 and 77253-3 (mg/mmol)
        for code_s, exp_qual in (("30000-4", "Detection limit <= 20 mg/L"), ("77253-3", "Detection limit <= 1.0 mg/L")):
            c_s, r_s = _post_analyze({"query": f"{code_s}: 31.0 mg/mmol", "gender": "male", "age_years": 60})
            self.assertEqual(c_s, 200)
            fs = r_s["findings"][0]
            self.assertEqual(fs["clinical_category"], "A3")
            self.assertEqual(fs["source_loinc_code"], code_s)
            self.assertEqual(fs["resolved_loinc_code"], code_s)
            self.assertEqual(fs["loinc_mapping_basis"], "SOURCE_REPORTED_CODE_WITH_METHOD")
            self.assertEqual(fs["loinc_method_qualifier"], exp_qual)

        c_14959, r_14959 = _post_analyze({"query": "14959-1: 25 mg/g", "gender": "female", "age_years": 50, "pregnancy_status": "not_pregnant"})
        self.assertEqual(c_14959, 200)
        f_14959 = r_14959["findings"][0]
        self.assertEqual(f_14959["clinical_category"], "A1")
        self.assertEqual(f_14959["source_loinc_code"], "14959-1")
        self.assertEqual(f_14959["resolved_loinc_code"], "14959-1")
        self.assertEqual(f_14959["loinc_mapping_basis"], "SOURCE_REPORTED_CODE_WITH_METHOD")
        self.assertEqual(f_14959["loinc_method_qualifier"], "Detection limit <= 20 mg/L")

        doc_14959 = b"Test Name\tResult\tUnits\tReference Range\n14959-1\t45\tmg/g\t< 30\n"
        c_d14959, r_d14959 = web_app.process_document_upload(
            doc_14959, "uacr_14959.txt", "text/plain", {"gender": "male", "age_years": "60"}
        )
        self.assertEqual(c_d14959, 200)
        fd14959 = r_d14959["clinical_report"]["findings"][0]
        self.assertEqual(fd14959["clinical_category"], "A2")
        self.assertEqual(fd14959["source_loinc_code"], "14959-1")
        self.assertEqual(fd14959["resolved_loinc_code"], "14959-1")
        self.assertEqual(fd14959["loinc_mapping_basis"], "SOURCE_REPORTED_CODE_WITH_METHOD")
        self.assertEqual(fd14959["loinc_method_qualifier"], "Detection limit <= 20 mg/L")

        # Excluded codes in /analyze and /analyze-document must remain inconclusive/unsupported
        for ex_c, ex_u in (("89998-9", "mg/mol"), ("30001-2", "mg/g"), ("20621-9", "mg/g"), ("13705-9", "mg/g"), ("44292-1", "mg/g")):
            c_ex, r_ex = _post_analyze({"query": f"{ex_c}: 25 {ex_u}", "gender": "male", "age_years": 60})
            self.assertEqual(c_ex, 200)
            fex = r_ex["findings"][0]
            self.assertEqual(fex["status"], "Inconclusive", f"{ex_c} should be Inconclusive")
            self.assertIsNone(fex["clinical_category"])
            self.assertEqual(fex["source_loinc_code"], ex_c)
            self.assertIsNone(fex["resolved_loinc_code"])
            self.assertEqual(fex["loinc_mapping_basis"], "UNSUPPORTED")

        # Incompatible LOINC/unit combinations must be rejected as Inconclusive
        patient = PatientContext(age_years=55, biological_sex="male", is_pregnant=False)
        for code_lbl, bad_u in (("9318-7", "mg/mmol"), ("32294-1", "mg/g"), ("14959-1", "mg/mmol"), ("30000-4", "mg/g"), ("77253-3", "mg/g")):
            f_incompat = self.engine.evaluate_observation(code_lbl, 10.0, bad_u, patient)
            self.assertEqual(f_incompat.status, MetricStatus.INCONCLUSIVE, f"{code_lbl} + {bad_u}")
            self.assertEqual(f_incompat.loinc_mapping_basis, "UNSUPPORTED")
            self.assertIn("incompatible", f_incompat.clinical_note.lower())

        # Frontend renders uACR category, source vs mapped LOINC provenance, and kidneyComplementarySummary
        with open(os.path.join(PROJECT_ROOT, "website", "script.js"), "r", encoding="utf-8") as f:
            js_src = f.read()
        self.assertIn("kidneyComplementarySummary", js_src)
        self.assertIn("conversionApplied.original_unit", js_src)
        self.assertIn("Approx. converted:", js_src)
        self.assertIn("sourceLoincCode", js_src)
        self.assertIn("resolvedLoincCode", js_src)
        self.assertIn("loincMappingBasis", js_src)
        self.assertIn("loincMethodQualifier", js_src)
        self.assertIn("Albuminuria Category", js_src)

        # Repeated seeding idempotency & SQLite integrity on temp DB
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "uacr_seed_test.db")
            c_1 = seed_database(db_path)
            c_2 = seed_database(db_path)
            self.assertEqual(c_1["metrics"], 31)
            self.assertEqual(c_2["metrics"], 31)
            self.assertEqual(c_1["loinc_mappings"], 35)
            self.assertEqual(c_2["loinc_mappings"], 35)
            self.assertEqual(c_1["excluded_loinc_mappings"], 9)
            self.assertEqual(c_2["excluded_loinc_mappings"], 9)
            self.assertEqual(c_1["risk_thresholds"], 31)
            self.assertEqual(c_2["risk_thresholds"], 31)
            conn = sqlite3.connect(db_path)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            uacr_map_count = conn.execute("SELECT COUNT(*) FROM metric_loinc_mappings WHERE metric_id='uacr'").fetchone()[0]
            uacr_ex_count = conn.execute("SELECT COUNT(*) FROM excluded_loinc_mappings WHERE metric_id='uacr'").fetchone()[0]
            self.assertEqual(uacr_map_count, 5)
            self.assertEqual(uacr_ex_count, 9)
            conn.close()


if __name__ == "__main__":
    unittest.main()
