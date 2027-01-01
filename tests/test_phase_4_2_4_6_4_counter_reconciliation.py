import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tests.test_phase_3_pdf_extractor import _build_technical_pdf
from website import app as web_app


def _make_pdf_from_lines(lines: list) -> bytes:
    cmds = ["BT", "/F1 11 Tf", "50 750 Td", "14 TL"]
    for idx, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx == 0:
            cmds.append(f"({escaped}) Tj")
        else:
            cmds.append(f"T* ({escaped}) Tj")
    cmds.append("ET")
    return _build_technical_pdf(["\n".join(cmds).encode("latin-1")])


class TestPhase42464CounterReconciliation(unittest.TestCase):
    """Regression tests for mutually exclusive, reconciled summary counters."""

    @staticmethod
    def _assert_reconciled(rep: dict):
        reconciled = (
            rep["normal_metrics"]
            + rep["flagged_metrics"]
            + rep["critical_metrics"]
            + rep["categorized_metrics"]
            + rep["inconclusive_metrics"]
        )
        assert reconciled == rep["total_metrics"], (
            f"Summary counters do not reconcile: {reconciled} != {rep['total_metrics']} "
            f"(normal={rep['normal_metrics']}, flagged={rep['flagged_metrics']}, "
            f"critical={rep['critical_metrics']}, categorized={rep['categorized_metrics']}, "
            f"inconclusive={rep['inconclusive_metrics']})"
        )

    def test_01_ten_biomarker_pdf_with_kdigo_g2_reconciles_6_3_0_1(self):
        pdf_bytes = _make_pdf_from_lines([
            "Age: 45 years",
            "Biological Sex: Male",
            "Hemoglobin: 15.0 g/dL",          # Normal (1)
            "WBC Count: 7200 /uL",            # Normal (2)
            "Platelet Count: 250 K/uL",       # Normal (3)
            "Fasting Blood Glucose: 92 mg/dL",# Normal (4)
            "ALT: 25 U/L",                    # Normal (5)
            "uACR: 18 mg/g",                  # Normal A1 (6)
            "Total Cholesterol: 225 mg/dL",   # Flagged (1)
            "LDL Cholesterol: 135 mg/dL",     # Flagged (2)
            "Triglycerides: 190 mg/dL",       # Flagged (3)
            "eGFR: 82 mL/min/1.73m2",         # Categorized G2 (1)
        ])
        code, res = web_app.process_document_upload(pdf_bytes, "reconcile_10.pdf", "application/pdf", {})
        self.assertEqual(code, 200)
        rep = res["clinical_report"]
        self.assertEqual(rep["total_metrics"], 10)
        self.assertEqual(rep["normal_metrics"], 6)
        self.assertEqual(rep["flagged_metrics"], 3)
        self.assertEqual(rep["critical_metrics"], 0)
        self.assertEqual(rep["categorized_metrics"], 1)
        self.assertEqual(rep["inconclusive_metrics"], 0)
        self._assert_reconciled(rep)

        egfr_f = next(f for f in rep["findings"] if f["metric_id"] == "egfr")
        self.assertEqual(egfr_f["clinical_category"], "G2")
        self.assertEqual(egfr_f["status"], "Mildly Decreased")
        self.assertFalse(egfr_f["is_abnormal"])
        self.assertFalse(egfr_f["is_critical"])

    def test_02_mixed_normal_flagged_critical_categorized_and_inconclusive_reconcile(self):
        # Include 1 normal (Glucose), 1 non-critical flagged (LDL), 1 critical (eGFR G5),
        # 1 inconclusive (Ferritin without inflammation context), plus a separate G2 check.
        pdf_bytes = _make_pdf_from_lines([
            "Age: 55 years",
            "Biological Sex: Male",
            "Fasting Blood Glucose: 90 mg/dL",  # Normal
            "LDL Cholesterol: 140 mg/dL",       # Flagged (non-critical)
            "eGFR: 12 mL/min/1.73m2",           # Critical G5
            "Ferritin: 40 ug/L",                # Inconclusive (inflammation UNKNOWN)
        ])
        code, res = web_app.process_document_upload(pdf_bytes, "mixed_critical.pdf", "application/pdf", {})
        self.assertEqual(code, 200)
        rep = res["clinical_report"]
        self.assertEqual(rep["total_metrics"], 4)
        self.assertEqual(rep["normal_metrics"], 1)
        self.assertEqual(rep["flagged_metrics"], 1)
        self.assertEqual(rep["critical_metrics"], 1)
        self.assertEqual(rep["categorized_metrics"], 0)
        self.assertEqual(rep["inconclusive_metrics"], 1)
        self._assert_reconciled(rep)

    def test_03_all_inconclusive_reconciles(self):
        pdf_bytes = _make_pdf_from_lines([
            "eGFR: 82 mL/min/1.73m2",
            "Hemoglobin: 15.0 g/dL",
        ])
        code, res = web_app.process_document_upload(pdf_bytes, "all_inc.pdf", "application/pdf", {})
        self.assertEqual(code, 200)
        rep = res["clinical_report"]
        self.assertEqual(rep["total_metrics"], 2)
        self.assertEqual(rep["normal_metrics"], 0)
        self.assertEqual(rep["flagged_metrics"], 0)
        self.assertEqual(rep["critical_metrics"], 0)
        self.assertEqual(rep["categorized_metrics"], 0)
        self.assertEqual(rep["inconclusive_metrics"], 2)
        self._assert_reconciled(rep)

    def test_04_frontend_contains_categorized_and_inconclusive_counters(self):
        with open(os.path.join(PROJECT_ROOT, "website", "index.html"), "r", encoding="utf-8") as f:
            html = f.read()
        with open(os.path.join(PROJECT_ROOT, "website", "script.js"), "r", encoding="utf-8") as f:
            js = f.read()
        self.assertIn('id="res-categorized-markers"', html)
        self.assertIn('id="res-inconclusive-markers"', html)
        self.assertIn("Categorized", html)
        self.assertIn("Inconclusive", html)
        self.assertIn("flaggedCount", js)
        self.assertIn("categorizedCount", js)
        self.assertIn("inconclusiveCount", js)
        self.assertIn("res-categorized-markers", js)
        self.assertIn("res-inconclusive-markers", js)


if __name__ == "__main__":
    unittest.main()
