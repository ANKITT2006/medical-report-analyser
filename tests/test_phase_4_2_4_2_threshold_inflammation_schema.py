"""
Phase 4.2.4.2 Regression Tests — Diagnostic Threshold & Inflammation Context Schema Expansion.
"""

import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from email.message import Message

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from clinical_engine.domain.schemas import (
    DiagnosticThreshold,
    InflammationStatus,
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


class TestPhase4242ThresholdAndInflammationSchema(unittest.TestCase):
    """Tests for DiagnosticThreshold applicability, PatientContext inflammation_status, migration, and API."""

    def test_01_existing_diagnostic_threshold_construction_backward_compatible(self):
        dt = DiagnosticThreshold(
            metric_id="glucose_fasting",
            condition_name="Diabetes Mellitus",
            cutoff_value=126.0,
            comparison_operator=">=",
            unit="mg/dL",
            requires_repeat_confirmation=True,
            clinical_criteria="FPG >= 126 mg/dL",
            source_guideline="ADA Standards of Care",
            verification_status="VERIFIED",
        )
        self.assertIsNone(dt.gender)
        self.assertIsNone(dt.age_min_years)
        self.assertIsNone(dt.age_max_years)
        self.assertIsNone(dt.pregnancy_status)
        self.assertIsNone(dt.inflammation_status)
        self.assertIsNone(dt.confirmation_timeframe)

    def test_02_new_nullable_applicability_fields_and_normalization(self):
        dt = DiagnosticThreshold(
            metric_id="sample_metric",
            condition_name="Sample Condition",
            cutoff_value=15.0,
            comparison_operator="<",
            unit="ug/L",
            requires_repeat_confirmation=False,
            clinical_criteria="Sample criteria",
            source_guideline="Sample Guideline",
            verification_status="VERIFIED",
            gender="FEMALE",
            age_min_years=18.0,
            age_max_years=120.0,
            pregnancy_status="not_pregnant",
            inflammation_status="absent",
            confirmation_timeframe=">= 3 months",
        )
        self.assertEqual(dt.gender, "female")
        self.assertEqual(dt.pregnancy_status, "NOT_PREGNANT")
        self.assertEqual(dt.inflammation_status, "ABSENT")
        self.assertEqual(dt.confirmation_timeframe, ">= 3 months")

    def test_03_valid_and_invalid_demographic_applicability_validation(self):
        with self.assertRaises(ValueError):
            DiagnosticThreshold(
                metric_id="m", condition_name="c", cutoff_value=1.0, comparison_operator="<",
                unit="u", requires_repeat_confirmation=False, clinical_criteria="cc",
                source_guideline="sg", verification_status="VERIFIED",
                gender="other",
            )
        with self.assertRaises(ValueError):
            DiagnosticThreshold(
                metric_id="m", condition_name="c", cutoff_value=1.0, comparison_operator="<",
                unit="u", requires_repeat_confirmation=False, clinical_criteria="cc",
                source_guideline="sg", verification_status="VERIFIED",
                gender="male", pregnancy_status="PREGNANT",
            )
        with self.assertRaises(ValueError):
            DiagnosticThreshold(
                metric_id="m", condition_name="c", cutoff_value=1.0, comparison_operator="<",
                unit="u", requires_repeat_confirmation=False, clinical_criteria="cc",
                source_guideline="sg", verification_status="VERIFIED",
                inflammation_status="HIGH",
            )

    def test_04_invalid_age_intervals_rejected(self):
        with self.assertRaises(ValueError):
            DiagnosticThreshold(
                metric_id="m", condition_name="c", cutoff_value=1.0, comparison_operator="<",
                unit="u", requires_repeat_confirmation=False, clinical_criteria="cc",
                source_guideline="sg", verification_status="VERIFIED",
                age_min_years=50.0, age_max_years=30.0,
            )
        with self.assertRaises(ValueError):
            DiagnosticThreshold(
                metric_id="m", condition_name="c", cutoff_value=1.0, comparison_operator="<",
                unit="u", requires_repeat_confirmation=False, clinical_criteria="cc",
                source_guideline="sg", verification_status="VERIFIED",
                age_min_years=-1.0,
            )
        with self.assertRaises(ValueError):
            DiagnosticThreshold(
                metric_id="m", condition_name="c", cutoff_value=1.0, comparison_operator="<",
                unit="u", requires_repeat_confirmation=False, clinical_criteria="cc",
                source_guideline="sg", verification_status="VERIFIED",
                age_max_years=130.0,
            )

    def test_05_patient_context_inflammation_states_and_missing_defaults_to_unknown(self):
        p_default = PatientContext(age_years=35, biological_sex="male", is_pregnant=False)
        self.assertEqual(p_default.inflammation_status, InflammationStatus.UNKNOWN.value)

        p_empty = PatientContext(age_years=35, inflammation_status="")
        self.assertEqual(p_empty.inflammation_status, InflammationStatus.UNKNOWN.value)

        p_present = PatientContext(age_years=35, inflammation_status="present")
        self.assertEqual(p_present.inflammation_status, InflammationStatus.PRESENT.value)

        p_absent = PatientContext(age_years=35, inflammation_status="ABSENT")
        self.assertEqual(p_absent.inflammation_status, InflammationStatus.ABSENT.value)

        with self.assertRaises(ValueError):
            PatientContext(age_years=35, inflammation_status="INVALID_STATE")

    def test_06_existing_database_thresholds_remain_operational(self):
        repo = SQLClinicalRepository()
        engine = DiagnosticEngine(repo)
        p = PatientContext(age_years=40, biological_sex="male", is_pregnant=False)
        finding = engine.evaluate_observation("Fasting Blood Glucose", 135.0, "mg/dL", p)
        self.assertTrue(any("Diabetes" in a for a in finding.diagnostic_alerts))

    def test_07_threshold_applicability_returns_inconclusive_when_context_missing(self):
        dt = DiagnosticThreshold(
            metric_id="sample",
            condition_name="Inflammation-Sensitive Deficiency",
            cutoff_value=15.0,
            comparison_operator="<",
            unit="ug/L",
            requires_repeat_confirmation=False,
            clinical_criteria="Sample",
            source_guideline="Sample",
            verification_status="VERIFIED",
            inflammation_status="ABSENT",
        )
        # Missing inflammation_status -> UNKNOWN -> INCONCLUSIVE_MISSING_CONTEXT (never ABSENT)
        p_unknown = PatientContext(age_years=35, biological_sex="male", is_pregnant=False)
        res_unknown = DeterministicClinicalSelector.select_applicable_thresholds([dt], p_unknown)
        self.assertEqual(res_unknown.status, ThresholdApplicabilityStatus.INCONCLUSIVE_MISSING_CONTEXT)
        self.assertIn("inflammation_status", res_unknown.missing_context_fields)

        # PRESENT -> NOT_APPLICABLE
        p_present = PatientContext(age_years=35, biological_sex="male", is_pregnant=False, inflammation_status="PRESENT")
        res_present = DeterministicClinicalSelector.select_applicable_thresholds([dt], p_present)
        self.assertEqual(res_present.status, ThresholdApplicabilityStatus.NOT_APPLICABLE)

        # ABSENT -> APPLICABLE
        p_absent = PatientContext(age_years=35, biological_sex="male", is_pregnant=False, inflammation_status="ABSENT")
        res_absent = DeterministicClinicalSelector.select_applicable_thresholds([dt], p_absent)
        self.assertEqual(res_absent.status, ThresholdApplicabilityStatus.APPLICABLE)
        self.assertEqual(len(res_absent.applicable_thresholds), 1)

    def test_08_conflicting_applicable_thresholds_rejected_safely(self):
        dt1 = DiagnosticThreshold(
            metric_id="sample", condition_name="Overlap", cutoff_value=15.0, comparison_operator="<",
            unit="ug/L", requires_repeat_confirmation=False, clinical_criteria="A",
            source_guideline="G1", verification_status="VERIFIED", gender="all",
        )
        dt2 = DiagnosticThreshold(
            metric_id="sample", condition_name="Overlap", cutoff_value=30.0, comparison_operator="<",
            unit="ug/L", requires_repeat_confirmation=False, clinical_criteria="B",
            source_guideline="G2", verification_status="VERIFIED", gender="female",
        )
        p_female = PatientContext(age_years=30, biological_sex="female", is_pregnant=False)
        res = DeterministicClinicalSelector.select_applicable_thresholds([dt1, dt2], p_female)
        self.assertEqual(res.status, ThresholdApplicabilityStatus.CONFLICTING_THRESHOLDS)
        self.assertEqual(res.applicable_thresholds, [])

    def test_09_sqlite_migration_preserves_existing_rows_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            legacy_db = os.path.join(tmpdir, "legacy.db")
            shutil.copy2(os.path.join(PROJECT_ROOT, "data", "clinical_knowledge.db"), legacy_db)

            # Simulate pre-migration table without the 6 new columns
            conn = sqlite3.connect(legacy_db)
            conn.execute("""
                CREATE TABLE metric_diagnostic_thresholds_old AS
                SELECT diagnostic_id, metric_id, condition_name, cutoff_value, comparison_operator,
                       unit, requires_repeat_confirmation, clinical_criteria, source_guideline, verification_status
                FROM metric_diagnostic_thresholds
            """)
            conn.execute("DROP TABLE metric_diagnostic_thresholds")
            conn.execute("ALTER TABLE metric_diagnostic_thresholds_old RENAME TO metric_diagnostic_thresholds")
            before_rows = conn.execute("SELECT diagnostic_id, metric_id, condition_name FROM metric_diagnostic_thresholds ORDER BY diagnostic_id").fetchall()
            conn.commit()
            conn.close()

            # Run repository init twice (idempotent migration)
            repo1 = SQLClinicalRepository(db_path=legacy_db)
            repo2 = SQLClinicalRepository(db_path=legacy_db)
            self.assertIsNotNone(repo1)
            self.assertIsNotNone(repo2)

            conn2 = sqlite3.connect(legacy_db)
            cols = {r[1] for r in conn2.execute("PRAGMA table_info(metric_diagnostic_thresholds)").fetchall()}
            for col in ("gender", "age_min_years", "age_max_years", "pregnancy_status", "inflammation_status", "confirmation_timeframe"):
                self.assertIn(col, cols)
            after_rows = conn2.execute("SELECT diagnostic_id, metric_id, condition_name FROM metric_diagnostic_thresholds ORDER BY diagnostic_id").fetchall()
            self.assertEqual(before_rows, after_rows)
            self.assertEqual(conn2.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            conn2.close()

    def test_10_api_endpoints_consistent_inflammation_context_validation(self):
        # Valid PRESENT/ABSENT/UNKNOWN and omitted (defaults to UNKNOWN)
        for val in (None, "", "PRESENT", "absent", "UNKNOWN"):
            code_a, res_a = _post_analyze({
                "query": "Fasting Blood Glucose: 95 mg/dL",
                "gender": "male",
                "age_years": 35,
                **({"inflammation_status": val} if val is not None else {}),
            })
            self.assertEqual(code_a, 200)
            self.assertEqual(res_a["normal_metrics"], 1)

            ctx_doc = {"gender": "male", "age_years": "35"}
            if val is not None:
                ctx_doc["inflammation_status"] = val
            code_d, res_d = web_app.process_document_upload(
                b"Fasting Blood Glucose: 95 mg/dL\n",
                "inf_valid.txt",
                "text/plain",
                ctx_doc,
            )
            self.assertEqual(code_d, 200)
            self.assertEqual(res_d["clinical_report"]["normal_metrics"], 1)

        # Invalid inflammation_status rejected consistently on both endpoints
        code_bad_a, res_bad_a = _post_analyze({
            "query": "Fasting Blood Glucose: 95 mg/dL",
            "gender": "male",
            "age_years": 35,
            "inflammation_status": "ELEVATED",
        })
        self.assertEqual(code_bad_a, 400)
        self.assertEqual(res_bad_a["error"]["code"], "INVALID_INFLAMMATION_STATUS")

        code_bad_d, res_bad_d = web_app.process_document_upload(
            b"Fasting Blood Glucose: 95 mg/dL\n",
            "inf_bad.txt",
            "text/plain",
            {"gender": "male", "age_years": "35", "inflammation_status": "ELEVATED"},
        )
        self.assertEqual(code_bad_d, 400)
        self.assertEqual(res_bad_d["error"]["code"], "INVALID_INFLAMMATION_STATUS")


if __name__ == "__main__":
    unittest.main()
