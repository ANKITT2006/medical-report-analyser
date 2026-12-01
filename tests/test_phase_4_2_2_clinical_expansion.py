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
        self.assertEqual(len(metrics), 27)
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


if __name__ == "__main__":
    unittest.main()
