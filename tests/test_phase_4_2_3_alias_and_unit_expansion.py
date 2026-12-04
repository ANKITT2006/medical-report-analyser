"""
Phase 4.2.3 Regression Tests — Biomarker Alias & Unit Normalization Expansion.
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

from clinical_engine.domain.schemas import IngestionStatus, ParsingStatus, RawObservation
from clinical_engine.pipeline.normalizer import (
    BiomarkerResolutionStatus,
    CanonicalBiomarkerResolver,
    ObservationNormalizer,
    UnitLexicalNormalizer,
)
from clinical_engine.pipeline.parser import ColumnarTableStrategy, DelimitedTextStrategy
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


class TestPhase423AliasAndUnitExpansion(unittest.TestCase):
    """Regression suite for Phase 4.2.3 biomarker aliases and unit normalization."""

    @classmethod
    def setUpClass(cls):
        cls.repo = SQLClinicalRepository()
        cls.resolver = CanonicalBiomarkerResolver(cls.repo)
        cls.normalizer = ObservationNormalizer(cls.repo)

    def test_01_every_newly_supported_alias_resolves_canonically(self):
        expected = {
            "T. Chol": "cholesterol_total",
            "T.Chol": "cholesterol_total",
            "LDL-Cholesterol": "ldl",
            "LDL-C": "ldl",
            "HDL-Cholesterol": "hdl",
            "HDL-C": "hdl",
            "SCr": "creatinine",
            "S. Creatinine": "creatinine",
            "PLT Count": "platelets",
            "Platelet Count": "platelets",
            "Thrombocyte Count": "platelets",
            "WBC": "wbc",
        }
        for label, expected_metric_id in expected.items():
            bio, status, err = self.resolver.resolve(label)
            self.assertEqual(status, BiomarkerResolutionStatus.RESOLVED, f"{label}: {err}")
            self.assertEqual(bio["metric_id"], expected_metric_id)

    def test_02_case_and_whitespace_variations_for_new_aliases(self):
        variants = {
            "  t.   chol  ": "cholesterol_total",
            "t.chol": "cholesterol_total",
            "ldl-cholesterol": "ldl",
            "  HDL-CHOLESTEROL ": "hdl",
            "scr": "creatinine",
            "s.   creatinine": "creatinine",
            "plt   count": "platelets",
            "platelet   count": "platelets",
        }
        for label, expected_metric_id in variants.items():
            bio, status, err = self.resolver.resolve(label)
            self.assertEqual(status, BiomarkerResolutionStatus.RESOLVED, f"{label}: {err}")
            self.assertEqual(bio["metric_id"], expected_metric_id)

    def test_03_ambiguous_aliases_remain_rejected(self):
        for ambiguous in ("TC", "tc", "Tc", "Cr", "cr", "CR", "Glucose", "Blood Glucose", "Blood Sugar"):
            bio, status, _ = self.resolver.resolve(ambiguous)
            self.assertIsNone(bio)
            self.assertEqual(status, BiomarkerResolutionStatus.UNKNOWN)

        # Ambiguous TC examples must remain unrecognized (neither cholesterol_total nor wbc)
        for query in ("TC: 7500 /uL", "TC: 7500 K/uL", "TC: 200 mg/dL", "TC: 200"):
            ext = DelimitedTextStrategy.extract_result(query)
            self.assertEqual(len(ext.observations), 1)
            norm = self.normalizer.normalize_observation(ext.observations[0])
            self.assertEqual(norm.ingestion_status, IngestionStatus.UNKNOWN_BIOMARKER)
            self.assertIsNone(norm.canonical_metric_id)

            code, res = _post_analyze({"query": query, "gender": "male", "age_years": 35})
            self.assertEqual(code, 200)
            self.assertEqual(res["risk_level"], "Inconclusive")
            self.assertIsNone(res["health_score"])
            self.assertEqual(res["findings"][0]["status"], "Unknown Metric")
            self.assertEqual(res["findings"][0]["metric_id"], "unknown_metric")

        # End-to-end /analyze also keeps "Cr" as Unknown without mapping to creatinine
        code, res = _post_analyze({"query": "Cr: 1.0 mg/dL", "gender": "male", "age_years": 35})
        self.assertEqual(code, 200)
        self.assertEqual(res["risk_level"], "Inconclusive")
        self.assertEqual(res["findings"][0]["status"], "Unknown Metric")

    def test_04_supported_unit_variants_lexical_normalization(self):
        cases = {
            "K/uL": "x10^3/uL",
            "k/ul": "x10^3/uL",
            "10*3/uL": "x10^3/uL",
            "10³/uL": "x10^3/uL",
            "10*9/L": "x10^9/L",
            "10⁹/L": "x10^9/L",
            "/mm3": "/uL",
            "/mm³": "/uL",
            "cells/mm3": "/uL",
            "mL/min/1.73m²": "mL/min/1.73m^2",
            "mL/min/1.73 m^2": "mL/min/1.73m^2",
        }
        for raw_u, expected_u in cases.items():
            norm_u, err = UnitLexicalNormalizer.normalize_unit(raw_u)
            self.assertIsNone(err, f"Unexpected error for {raw_u}: {err}")
            self.assertEqual(norm_u, expected_u)

    def test_05_equivalent_unit_normalization_and_conversion(self):
        # WBC in K/uL, 10*3/uL, 10*9/L, /mm3 -> /uL
        for raw_unit, val, expected_val in [
            ("K/uL", 7.5, 7500.0),
            ("10*3/uL", 7.5, 7500.0),
            ("10*9/L", 7.5, 7500.0),
            ("/mm3", 7500.0, 7500.0),
            ("10³/uL", 7.5, 7500.0),
            ("10⁹/L", 7.5, 7500.0),
        ]:
            obs = RawObservation(
                raw_label="WBC",
                raw_value_text=str(val),
                detected_value=val,
                raw_unit=raw_unit,
                parsing_status=ParsingStatus.PARSED,
            )
            norm = self.normalizer.normalize_observation(obs)
            self.assertEqual(norm.ingestion_status, IngestionStatus.VALID, f"{raw_unit}: {norm.inconclusive_reason}")
            self.assertEqual(norm.normalized_unit, "/uL")
            self.assertAlmostEqual(norm.normalized_value, expected_val, places=3)
            self.assertEqual(norm.original_unit, raw_unit)

        # Platelets in 10*3/uL, 10*9/L, /mm3 -> /uL
        for raw_unit, val, expected_val in [
            ("K/uL", 250.0, 250000.0),
            ("10*3/uL", 250.0, 250000.0),
            ("10*9/L", 250.0, 250000.0),
            ("/mm3", 250000.0, 250000.0),
        ]:
            obs = RawObservation(
                raw_label="PLT Count",
                raw_value_text=str(val),
                detected_value=val,
                raw_unit=raw_unit,
                parsing_status=ParsingStatus.PARSED,
            )
            norm = self.normalizer.normalize_observation(obs)
            self.assertEqual(norm.ingestion_status, IngestionStatus.VALID)
            self.assertEqual(norm.canonical_metric_id, "platelets")
            self.assertEqual(norm.normalized_unit, "/uL")
            self.assertAlmostEqual(norm.normalized_value, expected_val, places=3)
            self.assertEqual(norm.original_unit, raw_unit)

        # eGFR in mL/min/1.73m² -> mL/min/1.73m^2
        obs_egfr = RawObservation(
            raw_label="eGFR",
            raw_value_text="95",
            detected_value=95.0,
            raw_unit="mL/min/1.73m²",
            parsing_status=ParsingStatus.PARSED,
        )
        norm_egfr = self.normalizer.normalize_observation(obs_egfr)
        self.assertEqual(norm_egfr.ingestion_status, IngestionStatus.VALID)
        self.assertEqual(norm_egfr.normalized_unit, "mL/min/1.73m^2")
        self.assertEqual(norm_egfr.normalized_value, 95.0)
        self.assertEqual(norm_egfr.original_unit, "mL/min/1.73m²")

    def test_06_unsupported_and_analyte_incompatible_units_remain_rejected(self):
        incompatible_cases = [
            ("Hemoglobin", 14.0, "K/uL"),
            ("Serum Creatinine", 1.0, "/mm3"),
            ("Fasting Blood Glucose", 95.0, "mL/min/1.73m²"),
            ("RBC", 4.5, "m/uL"),  # SI prefix 'm' (milli) must not match 'M' (Mega)
            ("WBC", 7.5, "widgets/L"),
        ]
        for label, val, unit in incompatible_cases:
            obs = RawObservation(
                raw_label=label,
                raw_value_text=str(val),
                detected_value=val,
                raw_unit=unit,
                parsing_status=ParsingStatus.PARSED,
            )
            norm = self.normalizer.normalize_observation(obs)
            self.assertEqual(norm.ingestion_status, IngestionStatus.UNSUPPORTED_UNIT, f"{label} ({unit})")
            self.assertEqual(norm.original_unit, unit)

    def test_07_original_source_unit_preserved_in_provenance(self):
        obs = RawObservation(
            raw_label="SCr",
            raw_value_text="88.4",
            detected_value=88.4,
            raw_unit="µmol/L",
            parsing_status=ParsingStatus.PARSED,
        )
        norm = self.normalizer.normalize_observation(obs)
        self.assertEqual(norm.ingestion_status, IngestionStatus.VALID)
        self.assertEqual(norm.original_unit, "µmol/L")
        self.assertEqual(norm.normalized_unit, "mg/dL")
        self.assertIsNotNone(norm.conversion_audit)

    def test_08_full_text_and_tabular_ingestion_compatibility(self):
        text_report = (
            "T. Chol: 180 mg/dL\n"
            "LDL-Cholesterol: 90 mg/dL\n"
            "HDL-Cholesterol: 55 mg/dL\n"
            "SCr: 0.9 mg/dL\n"
            "PLT Count: 250 10*3/uL\n"
            "WBC: 7.2 10*9/L\n"
            "eGFR: 95 mL/min/1.73m²\n"
        )
        ext = DelimitedTextStrategy.extract_result(text_report)
        norms = self.normalizer.normalize_observations(ext.observations)
        self.assertEqual(len(norms), 7)
        self.assertTrue(all(n.ingestion_status == IngestionStatus.VALID for n in norms))

        tabular_report = (
            "Test Name\tResult\tUnits\tReference Range\n"
            "T. Chol\t180\tmg/dL\t< 200\n"
            "Platelet Count\t250000\t/mm3\t150000 - 450000\n"
            "WBC\t7.2\tK/uL\t4.0 - 11.0\n"
            "eGFR\t95\tmL/min/1.73m²\t>= 60\n"
        )
        tab_ext = ColumnarTableStrategy.extract_result(tabular_report)
        tab_norms = self.normalizer.normalize_observations(tab_ext.observations)
        self.assertEqual(len(tab_norms), 4)
        self.assertTrue(all(n.ingestion_status == IngestionStatus.VALID for n in tab_norms))

        code, doc_res = web_app.process_document_upload(
            tabular_report.encode("utf-8"),
            "phase_4_2_3_tabular.txt",
            "text/plain",
            {"gender": "male", "age_years": "32"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(doc_res["clinical_report"]["normal_metrics"], 4)
        self.assertEqual(doc_res["clinical_report"]["inconclusive_metrics"], 0)

    def test_09_existing_six_panel_compatibility(self):
        code, res = _post_analyze({
            "query": (
                "Hemoglobin: 14.5 g/dL\n"
                "T. Chol: 185 mg/dL\n"
                "Fasting Blood Glucose: 92 mg/dL\n"
                "SCr: 0.95 mg/dL\n"
                "ALT: 25 U/L\n"
                "TSH: 2.1 uIU/mL\n"
            ),
            "gender": "male",
            "age_years": 32,
        })
        self.assertEqual(code, 200)
        self.assertEqual(res["normal_metrics"], 6)
        self.assertEqual(res["abnormal_metrics"], 0)
        self.assertEqual(res["inconclusive_metrics"], 0)
        self.assertEqual(res["health_score"], 100)
        self.assertEqual(res["risk_level"], "Low")


if __name__ == "__main__":
    unittest.main()
