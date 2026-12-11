"""
Phase 4.2.2 Authoritative Clinical Knowledge Expansion Regression Tests.
Covers:
- LFT (alt_sgpt, ast_sgot, alp, bilirubin_total, albumin) and Thyroid (tsh, free_t4) registration
- LOINC 2.83 validity and provenance
- Unit normalization and conversions (IU/L, ukat/L, umol/L, g/L, mIU/L, pmol/L)
- Alias resolution and protocol activation (PROTO-HEPATIC-INJURY-01, PROTO-THYROID-DYSREG-01)
- End-to-end POST /analyze and POST /analyze-document evaluation
- Deferred/unsupported biomarkers (Direct Bilirubin, Free T3) and pregnancy inconclusiveness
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

from clinical_engine.domain.schemas import IngestionStatus, MetricStatus
from clinical_engine.pipeline.normalizer import ObservationNormalizer
from clinical_engine.pipeline.parser import RawObservation
from clinical_engine.storage.repository import SQLClinicalRepository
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


class TestPhase422ClinicalExpansion(unittest.TestCase):
    """Tests for Phase 4.2.2 LFT and Thyroid canonical clinical knowledge expansion."""

    def setUp(self):
        self.repo = SQLClinicalRepository()
        self.normalizer = ObservationNormalizer(self.repo)

    def test_01_all_27_metrics_registered_including_lft_and_thyroid(self):
        metrics = {m.metric_id: m for m in self.repo.list_all_metrics()}
        self.assertEqual(len(metrics), 31)
        expected = {
            "alt_sgpt": ("LFT", "1742-6", "U/L"),
            "ast_sgot": ("LFT", "1920-8", "U/L"),
            "alp": ("LFT", "6768-6", "U/L"),
            "bilirubin_total": ("LFT", "1975-2", "mg/dL"),
            "albumin": ("LFT", "1751-7", "g/dL"),
            "tsh": ("THYROID_PROFILE", "3016-3", "uIU/mL"),
            "free_t4": ("THYROID_PROFILE", "3024-7", "ng/dL"),
        }
        for mid, (cat, loinc, unit) in expected.items():
            self.assertIn(mid, metrics)
            self.assertEqual(metrics[mid].category, cat)
            self.assertEqual(metrics[mid].loinc_code, loinc)
            self.assertEqual(metrics[mid].unit, unit)

    def test_02_lft_and_thyroid_alias_resolution(self):
        alias_cases = [
            ("SGPT", "alt_sgpt"),
            ("SGOT", "ast_sgot"),
            ("Alk Phos", "alp"),
            ("TBIL", "bilirubin_total"),
            ("Alb", "albumin"),
            ("Thyrotropin", "tsh"),
            ("FT4", "free_t4"),
        ]
        metrics_by_id = {m.metric_id: m for m in self.repo.list_all_metrics()}
        for label, expected_id in alias_cases:
            obs = RawObservation(
                raw_label=label,
                raw_value_text="1.0",
                detected_value=1.0,
                raw_unit=metrics_by_id[expected_id].unit,
            )
            norm = self.normalizer.normalize_observations([obs])[0]
            self.assertEqual(norm.ingestion_status, IngestionStatus.VALID, msg=f"Failed alias {label}")
            self.assertEqual(norm.canonical_metric_id, expected_id)

    def test_03_lft_and_thyroid_unit_conversions(self):
        cases = [
            ("ALT", 0.5, "ukat/L", "alt_sgpt", 30.0, "U/L"),
            ("AST", 25.0, "IU/L", "ast_sgot", 25.0, "U/L"),
            ("Total Bilirubin", 17.1, "umol/L", "bilirubin_total", 1.0, "mg/dL"),
            ("Albumin", 45.0, "g/L", "albumin", 4.5, "g/dL"),
            ("TSH", 2.5, "mIU/L", "tsh", 2.5, "uIU/mL"),
            ("Free T4", 15.0, "pmol/L", "free_t4", 1.17, "ng/dL"),
        ]
        for label, val, unit, expected_id, expected_conv, expected_unit in cases:
            obs = RawObservation(
                raw_label=label,
                raw_value_text=str(val),
                detected_value=val,
                raw_unit=unit,
            )
            norm = self.normalizer.normalize_observations([obs])[0]
            self.assertEqual(norm.ingestion_status, IngestionStatus.VALID, msg=f"Failed unit conv {label} {unit}")
            self.assertEqual(norm.canonical_metric_id, expected_id)
            self.assertEqual(norm.normalized_unit, expected_unit)
            self.assertAlmostEqual(norm.normalized_value, expected_conv, places=1)

    def test_04_lft_elevated_alt_activates_hepatic_protocol_on_both_endpoints(self):
        code_a, res_a = _post_analyze({
            "query": "ALT: 72 U/L\nAlbumin: 4.2 g/dL",
            "gender": "male",
            "age_years": 35,
        })
        self.assertEqual(code_a, 200)
        self.assertEqual(res_a["abnormal_metrics"], 1)
        self.assertEqual(res_a["normal_metrics"], 1)
        proto_ids_a = [p["protocol_id"] for p in res_a["protocols_applied"]]
        self.assertIn("PROTO-HEPATIC-INJURY-01", proto_ids_a)

        code_d, res_d = web_app.process_document_upload(
            b"ALT: 72 U/L\nAlbumin: 4.2 g/dL\n",
            "lft.txt",
            "text/plain",
            {"gender": "male", "age_years": "35"},
        )
        self.assertEqual(code_d, 200)
        self.assertEqual(res_d["eligible_observation_count"], 2)
        proto_ids_d = [p["protocol_id"] for p in res_d["clinical_report"]["protocols_applied"]]
        self.assertIn("PROTO-HEPATIC-INJURY-01", proto_ids_d)

    def test_05_thyroid_elevated_tsh_activates_thyroid_protocol(self):
        code, res = web_app.process_document_upload(
            b"TSH: 8.5 uIU/mL\nFree T4: 1.1 ng/dL\n",
            "thyroid.txt",
            "text/plain",
            {"gender": "female", "age_years": "32"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["eligible_observation_count"], 2)
        report = res["clinical_report"]
        self.assertEqual(report["abnormal_metrics"], 1)
        self.assertEqual(report["normal_metrics"], 1)
        proto_ids = [p["protocol_id"] for p in report["protocols_applied"]]
        self.assertIn("PROTO-THYROID-DYSREG-01", proto_ids)

    def test_06_deferred_direct_bilirubin_and_free_t3_remain_inconclusive(self):
        code, res = _post_analyze({
            "query": "Direct Bilirubin: 0.2 mg/dL\nFree T3: 3.1 pg/mL",
            "gender": "female",
            "age_years": 30,
        })
        self.assertEqual(code, 200)
        self.assertIsNone(res["health_score"])
        self.assertEqual(res["status"], "inconclusive")
        self.assertEqual(res["normal_metrics"], 0)
        self.assertEqual(res["inconclusive_metrics"], 2)

    def test_07_pregnancy_context_remains_inconclusive_for_lft_and_thyroid(self):
        code, res = web_app.process_document_upload(
            b"ALP: 110 U/L\nTSH: 2.0 uIU/mL\n",
            "preg_thyroid.txt",
            "text/plain",
            {"gender": "female", "age_years": "29", "pregnancy_status": "PREGNANT"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["eligible_observation_count"], 2)
        report = res["clinical_report"]
        self.assertIsNone(report["health_score"])
        self.assertEqual(report["normal_metrics"], 0)
        self.assertEqual(report["inconclusive_metrics"], 2)

    def test_08_additional_lft_unit_conversions_alt_iu_ast_ukat_alp_iu_and_ukat(self):
        cases = [
            ("ALT", 24.0, "IU/L", "alt_sgpt", 24.0, "U/L"),
            ("AST", 0.4, "ukat/L", "ast_sgot", 24.0, "U/L"),
            ("ALP", 95.0, "IU/L", "alp", 95.0, "U/L"),
            ("ALP", 1.5, "ukat/L", "alp", 90.0, "U/L"),
        ]
        for label, val, unit, expected_id, expected_conv, expected_unit in cases:
            obs = RawObservation(
                raw_label=label,
                raw_value_text=str(val),
                detected_value=val,
                raw_unit=unit,
            )
            norm = self.normalizer.normalize_observations([obs])[0]
            self.assertEqual(norm.ingestion_status, IngestionStatus.VALID)
            self.assertEqual(norm.canonical_metric_id, expected_id)
            self.assertEqual(norm.normalized_unit, expected_unit)
            self.assertAlmostEqual(norm.normalized_value, expected_conv, places=1)

    def test_09_ast_triggered_hepatic_protocol_without_autonomous_diagnosis(self):
        code, res = _post_analyze({
            "query": "AST: 65 U/L",
            "gender": "male",
            "age_years": 40,
        })
        self.assertEqual(code, 200)
        self.assertEqual(res["abnormal_metrics"], 1)
        self.assertIsNone(res["health_score"])
        self.assertEqual(res["risk_level"], "Inconclusive")
        self.assertIn("PROTO-HEPATIC-INJURY-01", [p["protocol_id"] for p in res["protocols_applied"]])
        self.assertEqual(res["findings"][0]["diagnostic_alerts"], [])
        self.assertIn("single observation cannot establish", res["clinical_narrative"].lower())

    def test_10_low_tsh_triggers_thyroid_protocol(self):
        code, res = _post_analyze({
            "query": "TSH: 0.1 uIU/mL",
            "gender": "female",
            "age_years": 30,
        })
        self.assertEqual(code, 200)
        self.assertEqual(res["abnormal_metrics"], 1)
        self.assertIn("PROTO-THYROID-DYSREG-01", [p["protocol_id"] for p in res["protocols_applied"]])
        self.assertEqual(res["findings"][0]["status"], "Low")

    def test_11_alp_bilirubin_and_albumin_evaluation_without_invented_protocols(self):
        code, res = _post_analyze({
            "query": "ALP: 180 U/L\nTotal Bilirubin: 2.1 mg/dL\nAlbumin: 2.8 g/dL",
            "gender": "male",
            "age_years": 45,
        })
        self.assertEqual(code, 200)
        self.assertEqual(res["abnormal_metrics"], 3)
        self.assertEqual(res["protocols_applied"], [])
        statuses = {f["metric_id"]: f["status"] for f in res["findings"]}
        self.assertEqual(statuses["alp"], "Elevated")
        self.assertEqual(statuses["bilirubin_total"], "Elevated")
        self.assertEqual(statuses["albumin"], "Low")

    def test_12_missing_age_and_gender_context_for_lft_and_thyroid(self):
        # LFT/Thyroid adult intervals have a single gender='all' 18-120 benchmark, while
        # demographic-stratified markers (Hemoglobin, eGFR) remain INCONCLUSIVE when age/gender are omitted.
        code, res = _post_analyze({
            "query": "ALT: 25 U/L\nTSH: 2.0 uIU/mL\nHemoglobin: 14.0 g/dL\neGFR: 95 mL/min",
        })
        self.assertEqual(code, 200)
        self.assertEqual(res["normal_metrics"], 2)
        self.assertEqual(res["inconclusive_metrics"], 2)
        statuses = {f["metric_id"]: f["status"] for f in res["findings"]}
        self.assertEqual(statuses["alt_sgpt"], "Normal")
        self.assertEqual(statuses["tsh"], "Normal")
        self.assertEqual(statuses["hemoglobin"], "Inconclusive")
        self.assertEqual(statuses["egfr"], "Inconclusive")

    def test_13_repeated_seeding_idempotency_on_temp_db(self):
        import sqlite3
        import tempfile
        from scripts.seed_clinical_data import seed_database

        with tempfile.TemporaryDirectory() as tmpdir:
            temp_db = os.path.join(tmpdir, "idempotent_test.db")
            seed_database(temp_db)
            conn = sqlite3.connect(temp_db)
            tables = [
                "lab_metrics", "metric_aliases", "metric_reference_intervals",
                "metric_critical_limits", "metric_diagnostic_thresholds",
                "metric_treatment_targets", "metric_risk_thresholds",
                "metric_unit_conversions", "metric_clinical_context",
                "clinical_protocols", "condition_metric_mappings",
            ]
            counts_1 = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
            conn.close()

            seed_database(temp_db)
            conn = sqlite3.connect(temp_db)
            counts_2 = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            conn.close()

            self.assertEqual(counts_1, counts_2)
            self.assertEqual(counts_2["lab_metrics"], 31)
            self.assertEqual(counts_2["metric_reference_intervals"], 33)
            self.assertEqual(integrity, "ok")

    def test_14_biomarker_provenance_source_dates_and_licensing_metadata(self):
        with open(os.path.join(PROJECT_ROOT, "datasets/reference_data/lft_reference.json"), "r", encoding="utf-8") as f:
            lft = json.load(f)
        with open(os.path.join(PROJECT_ROOT, "datasets/reference_data/thyroid_reference.json"), "r", encoding="utf-8") as f:
            thy = json.load(f)
        with open(os.path.join(PROJECT_ROOT, "datasets/metadata/dataset_metadata.json"), "r", encoding="utf-8") as f:
            meta = json.load(f)["dataset_metadata"]

        lft_years = {b["metric_id"]: b["provenance"]["publication_year"] for b in lft["biomarkers"]}
        self.assertEqual(lft_years["alt_sgpt"], 2025)
        self.assertEqual(lft_years["ast_sgot"], 2025)
        self.assertEqual(lft_years["alp"], 2024)
        self.assertEqual(lft_years["bilirubin_total"], 2025)
        self.assertEqual(lft_years["albumin"], 2024)

        thy_years = {b["metric_id"]: b["provenance"]["publication_year"] for b in thy["biomarkers"]}
        self.assertEqual(thy_years["tsh"], 2026)
        self.assertEqual(thy_years["free_t4"], 2026)

        licensing = {item["source"]: item for item in meta["source_licensing_and_reuse"]}
        self.assertFalse(licensing["MedlinePlus Medical Encyclopedia (A.D.A.M., Inc. / Ebix, Inc.)"]["redistribution_permitted"])
        self.assertTrue(licensing["MedlinePlus Medical Encyclopedia (A.D.A.M., Inc. / Ebix, Inc.)"]["written_permission_required"])
        self.assertFalse(licensing["ABIM Laboratory Test Reference Ranges (American Board of Internal Medicine)"]["redistribution_permitted"])
        self.assertTrue(licensing["LOINC 2.83 (Regenstrief Institute, Inc.)"]["redistribution_permitted"])

    def test_15_no_redundant_free_t4_prompt_when_free_t4_already_evaluated(self):
        code, res = web_app.process_document_upload(
            b"TSH: 8.5 uIU/mL\nFree T4: 1.1 ng/dL\n",
            "thyroid_with_ft4.txt",
            "text/plain",
            {"gender": "female", "age_years": "32"},
        )
        self.assertEqual(code, 200)
        escalations = res["clinical_report"]["physician_escalations"]
        self.assertTrue(any("With Free T4 already measured" in q for q in escalations))
        self.assertFalse(any(q.startswith("Should free T4 and free T3") for q in escalations))

    def test_16_single_biomarker_scoring_returns_null_health_score_and_inconclusive_risk(self):
        # 1. Single elevated ALT -> health_score=None, risk_level=Inconclusive, protocol preserved
        c1, r1 = _post_analyze({"query": "ALT: 72 U/L", "gender": "female", "age_years": 32})
        self.assertEqual(c1, 200)
        self.assertIsNone(r1["health_score"])
        self.assertEqual(r1["risk_level"], "Inconclusive")
        self.assertIn("PROTO-HEPATIC-INJURY-01", [p["protocol_id"] for p in r1["protocols_applied"]])

        # 2. Single elevated TSH -> health_score=None, risk_level=Inconclusive, protocol preserved
        c2, r2 = _post_analyze({"query": "TSH: 8.5 uIU/mL", "gender": "female", "age_years": 32})
        self.assertEqual(c2, 200)
        self.assertIsNone(r2["health_score"])
        self.assertEqual(r2["risk_level"], "Inconclusive")
        self.assertIn("PROTO-THYROID-DYSREG-01", [p["protocol_id"] for p in r2["protocols_applied"]])

        # 3. Single normal glucose -> health_score=None, risk_level=Inconclusive (no 100 / Optimal Baseline)
        c3, r3 = _post_analyze({"query": "Fasting Blood Glucose: 95 mg/dL", "gender": "female", "age_years": 32})
        self.assertEqual(c3, 200)
        self.assertIsNone(r3["health_score"])
        self.assertEqual(r3["risk_level"], "Inconclusive")
        self.assertNotIn("Optimal Physiological Baseline", r3["risk_description"])

        # 4. Multiple evaluated biomarkers with 0 inconclusive -> computed health_score=100 and Low risk preserved
        c4, r4 = _post_analyze({
            "query": "Fasting Blood Glucose: 95 mg/dL\nALT: 25 U/L\nTSH: 2.0 uIU/mL",
            "gender": "female",
            "age_years": 32,
        })
        self.assertEqual(c4, 200)
        self.assertEqual(r4["health_score"], 100)
        self.assertEqual(r4["risk_level"], "Low")
        self.assertEqual(r4["normal_metrics"], 3)
        self.assertEqual(r4["inconclusive_metrics"], 0)

        # 5. Multiple evaluated biomarkers with inconclusive items -> health_score=None and Inconclusive risk (never 100 + Inconclusive)
        c5, r5 = _post_analyze({
            "query": "Fasting Blood Glucose: 95 mg/dL\nALT: 25 U/L\nTSH: 2.0 uIU/mL\nDirect Bilirubin: 0.2 mg/dL",
            "gender": "female",
            "age_years": 32,
        })
        self.assertEqual(c5, 200)
        self.assertIsNone(r5["health_score"])
        self.assertEqual(r5["risk_level"], "Inconclusive")
        self.assertEqual(r5["normal_metrics"], 3)
        self.assertEqual(r5["inconclusive_metrics"], 1)

        # 6. Single critical biomarker -> critical panic alert (risk_level=High) preserved with health_score=None
        c6, r6 = _post_analyze({"query": "Hemoglobin: 6.5 g/dL", "gender": "male", "age_years": 32})
        self.assertEqual(c6, 200)
        self.assertIsNone(r6["health_score"])
        self.assertEqual(r6["risk_level"], "High")
        self.assertEqual(r6["critical_metrics"], 1)


if __name__ == "__main__":
    unittest.main()
