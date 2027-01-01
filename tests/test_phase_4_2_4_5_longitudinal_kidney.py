import datetime
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from clinical_engine.domain.schemas import LongitudinalChronicityStatus
from clinical_engine.pipeline.longitudinal import (
    LongitudinalKidneyEvaluator,
    PERSISTENCE_STATEMENT,
    has_more_than_ninety_days,
    validate_iso_date,
)
from clinical_engine.storage.repository import SQLClinicalRepository
from website import app as web_app


def _dispatch_http(method: str, path: str, body: dict = None, headers: dict = None):
    handler = object.__new__(web_app.MedicalReportHandler)
    raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
    hdrs = {"Content-Length": str(len(raw_body)), "Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    handler.path = path
    handler.headers = hdrs
    handler.rfile = io.BytesIO(raw_body)
    handler.wfile = io.BytesIO()
    status_holder = {"code": None}
    handler.send_response = lambda code, msg=None: status_holder.__setitem__("code", code)
    handler.send_header = lambda k, v: None
    handler.end_headers = lambda: None
    if method == "GET":
        handler.do_GET()
    elif method == "POST":
        handler.do_POST()
    elif method == "DELETE":
        handler.do_DELETE()
    raw_out = handler.wfile.getvalue().decode("utf-8")
    return status_holder["code"], (json.loads(raw_out) if raw_out else {})


class TestPhase4245LongitudinalKidney(unittest.TestCase):
    """Comprehensive tests for Phase 4.2.4.5 Longitudinal Kidney Evidence & Chronicity Tracking."""

    def test_01_date_validation_and_three_calendar_month_boundaries(self):
        ref_today = datetime.date(2026, 12, 20)
        self.assertEqual(validate_iso_date("2026-01-31", "specimen_date", ref_today), ("2026-01-31", None))
        self.assertEqual(validate_iso_date(None, "specimen_date", ref_today), (None, None))

        # Impossible, non-ISO, and future dates rejected
        for bad in ("2026-02-30", "2025-02-29", "2026-13-01", "1899-01-01", "2026-12-21", "01/31/2026", "2026-01-31T10:00:00Z"):
            val, err = validate_iso_date(bad, "specimen_date", ref_today)
            self.assertIsNone(val, f"{bad} should be rejected")
            self.assertIsNotNone(err, f"{bad} should return error")

        # Exact > 90 elapsed calendar days boundaries (KDIGO 2024 Section 1.1.3)
        self.assertFalse(has_more_than_ninety_days("2026-01-31", "2026-04-30"))  # 89 days -> Insufficient
        self.assertFalse(has_more_than_ninety_days("2026-01-01", "2026-04-01"))  # 90 days -> Insufficient
        self.assertTrue(has_more_than_ninety_days("2026-01-01", "2026-04-02"))   # 91 days -> Satisfied
        self.assertFalse(has_more_than_ninety_days("2024-02-29", "2024-05-29"))  # 90 days (leap year) -> Insufficient
        self.assertTrue(has_more_than_ninety_days("2024-02-29", "2024-05-30"))   # 91 days (leap year) -> Satisfied
        self.assertTrue(has_more_than_ninety_days("2026-03-01", "2026-05-31"))   # 91 days -> Satisfied

    def test_02_chronicity_evaluator_states_and_independent_markers(self):
        # 1. Single abnormal eGFR -> SINGLE_ABNORMAL_MEASUREMENT
        s1 = LongitudinalKidneyEvaluator.evaluate_case_history("c1", [
            {"metric_id": "egfr", "original_value": 52.0, "original_unit": "mL/min/1.73m²", "specimen_date": "2026-01-10", "clinical_category": "G3a"},
        ])
        self.assertEqual(s1["overall_status"], LongitudinalChronicityStatus.SINGLE_ABNORMAL_MEASUREMENT.value)
        self.assertFalse(s1["egfr_evidence"]["spans_more_than_ninety_days"])

        # 2. Repeated abnormal at 89 days (2026-01-31 -> 2026-04-30) and 90 days (2026-01-01 -> 2026-04-01) -> Insufficient
        for d_early, d_late, exp_days in (
            ("2026-01-31", "2026-04-30", 89),
            ("2026-01-01", "2026-04-01", 90),
            ("2024-02-29", "2024-05-29", 90),
        ):
            s2 = LongitudinalKidneyEvaluator.evaluate_case_history("c2", [
                {"metric_id": "egfr", "original_value": 52.0, "original_unit": "mL/min/1.73m²", "specimen_date": d_early, "clinical_category": "G3a"},
                {"metric_id": "egfr", "original_value": 49.0, "original_unit": "mL/min/1.73m²", "specimen_date": d_late, "clinical_category": "G3a"},
            ])
            self.assertEqual(s2["overall_status"], LongitudinalChronicityStatus.REPEATED_ABNORMAL_MEASUREMENTS_BEFORE_THREE_MONTHS.value)
            self.assertFalse(s2["egfr_evidence"]["spans_more_than_ninety_days"])
            self.assertEqual(s2["egfr_evidence"]["span_days"], exp_days)

        # 3. Repeated abnormal at >= 91 days (entered out of order) -> Satisfied (> 90 days)
        s3 = LongitudinalKidneyEvaluator.evaluate_case_history("c3", [
            {"metric_id": "uacr", "original_value": 5.5, "original_unit": "mg/mmol", "specimen_date": "2026-04-02", "clinical_category": "A2"},
            {"metric_id": "uacr", "original_value": 4.2, "original_unit": "mg/mmol", "specimen_date": "2026-01-01", "clinical_category": "A2"},
        ])
        self.assertEqual(s3["overall_status"], LongitudinalChronicityStatus.LONGITUDINAL_ABNORMAL_LAB_EVIDENCE_SPANNING_AT_LEAST_THREE_MONTHS.value)
        self.assertEqual(s3["summary_statement"], PERSISTENCE_STATEMENT)
        self.assertTrue(s3["uacr_evidence"]["spans_more_than_ninety_days"])
        self.assertEqual(s3["uacr_evidence"]["span_days"], 91)
        # eGFR remains independent and NOT established by uACR
        self.assertEqual(s3["egfr_evidence"]["status"], LongitudinalChronicityStatus.INSUFFICIENT_COMPARABLE_MEASUREMENTS.value)
        self.assertAlmostEqual(s3["uacr_evidence"]["trend"]["absolute_change"], 1.3, places=2)

        # 4. Report date only (missing specimen_date) -> INSUFFICIENT_DATE_INFORMATION
        s4 = LongitudinalKidneyEvaluator.evaluate_case_history("c4", [
            {"metric_id": "egfr", "original_value": 48.0, "original_unit": "mL/min/1.73m²", "specimen_date": None, "report_date": "2026-01-10", "clinical_category": "G3a"},
            {"metric_id": "egfr", "original_value": 46.0, "original_unit": "mL/min/1.73m²", "specimen_date": None, "report_date": "2026-05-15", "clinical_category": "G3a"},
        ])
        self.assertEqual(s4["overall_status"], LongitudinalChronicityStatus.INSUFFICIENT_DATE_INFORMATION.value)

        # 5. Conflicting / recovered normal history -> CONFLICTING_OR_AMBIGUOUS_HISTORY
        s5 = LongitudinalKidneyEvaluator.evaluate_case_history("c5", [
            {"metric_id": "egfr", "original_value": 48.0, "original_unit": "mL/min/1.73m²", "specimen_date": "2026-01-10", "clinical_category": "G3a"},
            {"metric_id": "egfr", "original_value": 72.0, "original_unit": "mL/min/1.73m²", "specimen_date": "2026-05-15", "clinical_category": "G2"},
        ])
        self.assertEqual(s5["overall_status"], LongitudinalChronicityStatus.CONFLICTING_OR_AMBIGUOUS_HISTORY.value)

        # 6. Normal only -> NO_QUALIFYING_ABNORMAL_LAB_EVIDENCE_IN_AVAILABLE_HISTORY
        s6 = LongitudinalKidneyEvaluator.evaluate_case_history("c6", [
            {"metric_id": "egfr", "original_value": 95.0, "original_unit": "mL/min/1.73m²", "specimen_date": "2026-01-10", "clinical_category": "G1"},
            {"metric_id": "uacr", "original_value": 0.0, "original_unit": "mg/g", "specimen_date": "2026-01-10", "clinical_category": "A1"},
            {"metric_id": "uacr", "original_value": 12.0, "original_unit": "mg/g", "specimen_date": "2026-05-10", "clinical_category": "A1"},
        ])
        self.assertEqual(s6["overall_status"], LongitudinalChronicityStatus.NO_QUALIFYING_ABNORMAL_LAB_EVIDENCE_IN_AVAILABLE_HISTORY.value)
        # Zero baseline avoids division by zero (percent_change=None)
        self.assertIsNone(s6["uacr_evidence"]["trend"]["percent_change"])

        # 7. Mixed mg/g and mg/mmol uACR -> cross-unit numerical trend withheld
        s7 = LongitudinalKidneyEvaluator.evaluate_case_history("c7", [
            {"metric_id": "uacr", "original_value": 45.0, "original_unit": "mg/g", "specimen_date": "2026-01-10", "clinical_category": "A2"},
            {"metric_id": "uacr", "original_value": 5.0, "original_unit": "mg/mmol", "specimen_date": "2026-05-10", "clinical_category": "A2"},
        ])
        self.assertFalse(s7["uacr_evidence"]["trend"]["comparable"])
        self.assertIsNone(s7["uacr_evidence"]["trend"]["absolute_change"])

    def test_03_repository_migrations_case_isolation_duplicates_and_same_day(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "longitudinal_test.db")
            repo = SQLClinicalRepository(db_path=db_path)
            # Re-instantiate repository to verify idempotent schema migration
            repo = SQLClinicalRepository(db_path=db_path)

            c_a = repo.create_longitudinal_case(case_label="Case Alpha")
            c_b = repo.create_longitudinal_case(case_label="Case Beta")

            # Cross-case token isolation
            obs_list_fail, err_fail = repo.list_longitudinal_kidney_observations(c_a["case_id"], c_b["case_token"])
            self.assertIsNone(obs_list_fail)
            self.assertEqual(err_fail, "UNAUTHORIZED_CASE_ACCESS")

            # Duplicate upload with identical source_document_ref detected; same-day distinct measurements preserved
            obs_payload = {
                "metric_id": "uacr",
                "original_value": 4.2,
                "original_unit": "mg/mmol",
                "specimen_date": "2026-02-01",
                "source_loinc_code": "32294-1",
                "resolved_loinc_code": "32294-1",
                "loinc_mapping_basis": "SOURCE_REPORTED_CODE",
                "clinical_category": "A2",
                "source_document_ref": "lab-pdf-001",
            }
            r1, e1 = repo.add_longitudinal_kidney_observation(c_a["case_id"], c_a["case_token"], obs_payload)
            self.assertIsNone(e1)
            r2, e2 = repo.add_longitudinal_kidney_observation(c_a["case_id"], c_a["case_token"], obs_payload)
            self.assertEqual(e2, "DUPLICATE_OBSERVATION")
            self.assertEqual(r1["observation_id"], r2["observation_id"])

            # Different measurement on same date (without duplicate source_document_ref) is NOT silently merged
            obs_same_day = dict(obs_payload)
            obs_same_day["source_document_ref"] = "lab-pdf-002"
            r3, e3 = repo.add_longitudinal_kidney_observation(c_a["case_id"], c_a["case_token"], obs_same_day)
            self.assertIsNone(e3)
            self.assertNotEqual(r1["observation_id"], r3["observation_id"])

            listed, _ = repo.list_longitudinal_kidney_observations(c_a["case_id"], c_a["case_token"])
            self.assertEqual(len(listed), 2)

            # Cannot delete Case A observation using Case B token or Case B ID
            del_ok, del_err = repo.delete_longitudinal_kidney_observation(c_a["case_id"], r1["observation_id"], c_b["case_token"])
            self.assertFalse(del_ok)
            self.assertEqual(del_err, "UNAUTHORIZED_CASE_ACCESS")

            conn = sqlite3.connect(db_path)
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            # Security check: token has >= 32 chars (192-bit secrets.token_urlsafe(24)) and only SHA-256 hash is stored
            self.assertGreaterEqual(len(c_a["case_token"]), 32)
            stored_hash = conn.execute(
                "SELECT access_token_hash FROM longitudinal_cases WHERE case_id = ?", (c_a["case_id"],)
            ).fetchone()[0]
            self.assertNotEqual(stored_hash, c_a["case_token"])
            self.assertEqual(len(stored_hash), 64)
            conn.close()

    def test_04_api_endpoints_and_frontend_integration(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_repo = web_app.repository
            temp_repo = SQLClinicalRepository(db_path=os.path.join(tmpdir, "api_long.db"))
            web_app.repository = temp_repo
            try:
                c_code, c_res = _dispatch_http("POST", "/cases", {"case_label": "Renal Followup"})
                self.assertEqual(c_code, 201)
                cid = c_res["case_id"]
                tok = c_res["case_token"]

                # Unauthorized GET rejected
                g_unauth, _ = _dispatch_http("GET", f"/cases/{cid}/kidney-history", headers={"X-Case-Token": "wrong-token"})
                self.assertEqual(g_unauth, 403)

                # Add dated eGFR & uACR observations spanning >= 3 calendar months
                p_code, p_res = _dispatch_http(
                    "POST",
                    f"/cases/{cid}/observations",
                    {
                        "observations": [
                            {
                                "metric_id": "egfr",
                                "original_value": 54.0,
                                "original_unit": "mL/min/1.73m²",
                                "specimen_date": "2026-01-15",
                                "clinical_category": "G3a",
                            },
                            {
                                "metric_id": "egfr",
                                "original_value": 51.0,
                                "original_unit": "mL/min/1.73m²",
                                "specimen_date": "2026-04-20",
                                "clinical_category": "G3a",
                            },
                        ]
                    },
                    headers={"X-Case-Token": tok},
                )
                self.assertEqual(p_code, 200)
                self.assertEqual(p_res["added_count"], 2)
                self.assertEqual(
                    p_res["chronicity_evaluation"]["overall_status"],
                    LongitudinalChronicityStatus.LONGITUDINAL_ABNORMAL_LAB_EVIDENCE_SPANNING_AT_LEAST_THREE_MONTHS.value,
                )

                # Invalid future date rejected cleanly with 400
                bad_code, _ = _dispatch_http(
                    "POST",
                    f"/cases/{cid}/observations",
                    {
                        "observations": [
                            {
                                "metric_id": "egfr",
                                "original_value": 50.0,
                                "original_unit": "mL/min/1.73m²",
                                "specimen_date": "2099-01-01",
                                "clinical_category": "G3a",
                            }
                        ]
                    },
                    headers={"X-Case-Token": tok},
                )
                self.assertEqual(bad_code, 400)

                # GET history returns chronological observations + chronicity evaluation
                g_code, g_res = _dispatch_http("GET", f"/cases/{cid}/kidney-history", headers={"X-Case-Token": tok})
                self.assertEqual(g_code, 200)
                self.assertEqual(len(g_res["observations"]), 2)

                # DELETE one observation -> drops to SINGLE_ABNORMAL_MEASUREMENT
                obs_to_del = g_res["observations"][0]["observation_id"]
                d_code, d_res = _dispatch_http("DELETE", f"/cases/{cid}/observations/{obs_to_del}", headers={"X-Case-Token": tok})
                self.assertEqual(d_code, 200)
                self.assertTrue(d_res["deleted"])
                self.assertEqual(
                    d_res["chronicity_evaluation"]["overall_status"],
                    LongitudinalChronicityStatus.SINGLE_ABNORMAL_MEASUREMENT.value,
                )
            finally:
                web_app.repository = orig_repo

        # Verify frontend HTML & JS longitudinal hooks
        with open(os.path.join(PROJECT_ROOT, "website", "index.html"), "r", encoding="utf-8") as f:
            html_src = f.read()
        with open(os.path.join(PROJECT_ROOT, "website", "script.js"), "r", encoding="utf-8") as f:
            js_src = f.read()
        self.assertIn("longitudinal-kidney-section", html_src)
        self.assertIn("longitudinal-empty-state", html_src)
        self.assertIn("createLongitudinalCase", js_src)
        self.assertIn("saveCurrentKidneyFindingsToCase", js_src)
        self.assertIn("loadLongitudinalKidneyHistory", js_src)
        self.assertIn("renderLongitudinalKidneyHistory", js_src)

    def test_05_repeated_submissions_without_doc_ref_are_idempotent_and_distinct_same_day_preserved(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            orig_repo = web_app.repository
            web_app.repository = SQLClinicalRepository(db_path=os.path.join(tmpdir, "dup_test.db"))
            try:
                _, c_res = _dispatch_http("POST", "/cases", {"case_label": "Dup Test"})
                cid, tok = c_res["case_id"], c_res["case_token"]
                hdrs = {"X-Case-Token": tok}

                # 1. Aug 01 report (eGFR 58, uACR 45 mg/g)
                s1, p1 = _dispatch_http("POST", f"/cases/{cid}/observations", {
                    "observations": [
                        {"metric_id": "egfr", "original_value": 58, "original_unit": "mL/min/1.73m²", "specimen_date": "2026-08-01", "clinical_category": "G3a"},
                        {"metric_id": "uacr", "original_value": 45, "original_unit": "mg/g", "specimen_date": "2026-08-01", "resolved_loinc_code": "9318-7", "loinc_mapping_basis": "LABEL_AND_UNIT_INFERENCE", "clinical_category": "A2"},
                    ]
                }, headers=hdrs)
                self.assertEqual(s1, 200)
                self.assertEqual(p1["added_count"], 2)

                # 2. Nov 02 report (eGFR 56, uACR 52 mg/g) submitted 3 times without source_document_ref
                nov_payload = {
                    "observations": [
                        {"metric_id": "egfr", "original_value": 56, "original_unit": "mL/min/1.73m²", "specimen_date": "2026-11-02", "clinical_category": "G3a"},
                        {"metric_id": "uacr", "original_value": 52, "original_unit": "mg/g", "specimen_date": "2026-11-02", "resolved_loinc_code": "9318-7", "loinc_mapping_basis": "LABEL_AND_UNIT_INFERENCE", "clinical_category": "A2"},
                    ]
                }
                s2a, p2a = _dispatch_http("POST", f"/cases/{cid}/observations", nov_payload, headers=hdrs)
                s2b, p2b = _dispatch_http("POST", f"/cases/{cid}/observations", nov_payload, headers=hdrs)
                s2c, p2c = _dispatch_http("POST", f"/cases/{cid}/observations", nov_payload, headers=hdrs)
                self.assertEqual((s2a, p2a["added_count"], p2a["duplicate_count"]), (200, 2, 0))
                self.assertEqual((s2b, p2b["added_count"], p2b["duplicate_count"]), (200, 0, 2))
                self.assertEqual((s2c, p2c["added_count"], p2c["duplicate_count"]), (200, 0, 2))

                # Total stored observations must be 4 (not 8), and counts must not be inflated
                _, hist = _dispatch_http("GET", f"/cases/{cid}/kidney-history", headers=hdrs)
                self.assertEqual(len(hist["observations"]), 4)
                ev = hist["chronicity_evaluation"]
                self.assertEqual(ev["total_observations"], 4)
                self.assertEqual(ev["egfr_evidence"]["abnormal_dated_count"], 2)
                self.assertEqual(ev["uacr_evidence"]["abnormal_dated_count"], 2)
                self.assertEqual(ev["egfr_evidence"]["span_days"], 93)

                # 3. Genuinely distinct same-day measurement with distinct source_document_ref is preserved
                s3, p3 = _dispatch_http("POST", f"/cases/{cid}/observations", {
                    "observations": [
                        {"metric_id": "egfr", "original_value": 56, "original_unit": "mL/min/1.73m²", "specimen_date": "2026-11-02", "clinical_category": "G3a", "source_document_ref": "repeat-evening-draw"},
                    ]
                }, headers=hdrs)
                self.assertEqual(s3, 200)
                self.assertEqual(p3["added_count"], 1)
                _, hist2 = _dispatch_http("GET", f"/cases/{cid}/kidney-history", headers=hdrs)
                self.assertEqual(len(hist2["observations"]), 5)
            finally:
                web_app.repository = orig_repo


if __name__ == "__main__":
    unittest.main()
