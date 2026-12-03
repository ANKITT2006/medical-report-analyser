"""
End-to-End Integration Tests for Step 3.4.4:
Frontend Upload -> Backend Binary Validation -> DocumentFormatDetector ->
Appropriate Extractor -> CompositeReportExtractor -> ObservationNormalizer ->
Phase 2 DiagnosticEngine -> Structured API Response -> Frontend.
"""

import io
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer
from unittest.mock import patch

from PIL import Image

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from clinical_engine.domain.schemas import (
    DocumentFormat,
    DocumentProcessingStatus,
    ExtractionDiagnostic,
    ExtractionResult,
    ExtractionStatus,
    IngestionStatus,
    NormalizedObservation,
    SourceLocation,
)
from clinical_engine.pipeline.engine import DiagnosticEngine
from clinical_engine.pipeline.parser import RawObservation
from clinical_engine.storage.repository import SQLClinicalRepository
from website import app as web_app


def _build_multipart_body(
    boundary: str,
    fields: list,
) -> bytes:
    """Build a raw multipart/form-data body from (name, filename, content_type, data_bytes)."""
    parts = []
    for name, filename, ctype, data in fields:
        parts.append(f"--{boundary}\r\n".encode("utf-8"))
        if filename is not None:
            parts.append(
                f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode("utf-8")
            )
            if ctype:
                parts.append(f"Content-Type: {ctype}\r\n".encode("utf-8"))
            parts.append(b"\r\n")
            parts.append(data)
            parts.append(b"\r\n")
        else:
            parts.append(
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8")
            )
            parts.append(data)
            parts.append(b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts)


def _make_png_bytes(width: int = 32, height: int = 32) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 32, height: int = 32) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(255, 255, 255)).save(buf, format="JPEG")
    return buf.getvalue()


def _make_minimal_pdf_bytes() -> bytes:
    return (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >> endobj\n"
        b"xref\n0 4\n0000000000 65535 f \n"
        b"trailer << /Size 4 /Root 1 0 R >>\nstartxref\n180\n%%EOF\n"
    )


class TestStep344EndToEndIntegration(unittest.TestCase):
    """Comprehensive integration tests for Step 3.4.4 end-to-end document ingestion."""

    # 1. Valid TXT upload
    def test_01_valid_txt_upload_end_to_end(self):
        payload = b"Fasting Blood Glucose: 95 mg/dL\nHbA1c: 5.4 %\n"
        code, res = web_app.process_document_upload(
            payload, "lab_report.txt", "text/plain", {"gender": "Male", "age": "35"}
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["detected_format"], DocumentFormat.PLAIN_TEXT.value)
        self.assertEqual(res["document_processing_status"], DocumentProcessingStatus.EXTRACTED.value)
        self.assertGreaterEqual(res["eligible_observation_count"], 2)
        self.assertIsNotNone(res["clinical_report"])
        self.assertGreaterEqual(len(res["clinical_findings"]), 2)

    # 2. Valid CSV upload
    def test_02_valid_csv_upload_end_to_end(self):
        payload = b"Test,Value,Unit\nFasting Blood Glucose,110,mg/dL\nCreatinine,1.0,mg/dL\n"
        code, res = web_app.process_document_upload(
            payload, "lab_report.csv", "text/csv", {"gender": "Female", "age": "40"}
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["detected_format"], DocumentFormat.CSV.value)
        self.assertGreaterEqual(res["eligible_observation_count"], 2)
        self.assertIsNotNone(res["clinical_report"])

    # 3. Valid TSV upload
    def test_03_valid_tsv_upload_end_to_end(self):
        payload = b"Test\tValue\tUnit\nFasting Blood Glucose\t92\tmg/dL\n"
        code, res = web_app.process_document_upload(
            payload, "lab_report.tsv", "text/tab-separated-values", {"gender": "Male", "age": "30"}
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["detected_format"], DocumentFormat.TSV.value)
        self.assertEqual(res["eligible_observation_count"], 1)
        self.assertIsNotNone(res["clinical_report"])

    # 4. Valid digital PDF upload
    def test_04_valid_digital_pdf_upload(self):
        pdf_bytes = _make_minimal_pdf_bytes()
        mock_extraction = ExtractionResult(
            observations=[
                RawObservation(
                    raw_label="Fasting Blood Glucose",
                    raw_value_text="98",
                    raw_unit="mg/dL",
                    detected_value=98.0,
                    source_location=SourceLocation(page_number=1, line_number=1, extraction_method="pdf_text"),
                )
            ],
            diagnostics=[],
            extraction_status=ExtractionStatus.SUCCESS,
            detected_format=DocumentFormat.PDF,
        )
        with patch.object(web_app.PDFTextExtractor, "extract_result", return_value=mock_extraction) as mocked_pdf:
            code, res = web_app.process_document_upload(
                pdf_bytes, "digital.pdf", "application/pdf", {"gender": "Male", "age": "45"}
            )
            mocked_pdf.assert_called_once()
        self.assertEqual(code, 200)
        self.assertEqual(res["detected_format"], DocumentFormat.PDF.value)
        self.assertEqual(res["eligible_observation_count"], 1)
        self.assertIsNotNone(res["clinical_report"])

    # 5. Valid scanned PDF upload (OCR fallback path)
    def test_05_valid_scanned_pdf_upload(self):
        pdf_bytes = _make_minimal_pdf_bytes()
        mock_extraction = ExtractionResult(
            observations=[
                RawObservation(
                    raw_label="HbA1c",
                    raw_value_text="5.6",
                    raw_unit="%",
                    detected_value=5.6,
                    source_location=SourceLocation(page_number=1, line_number=2, extraction_method="pdf_ocr"),
                )
            ],
            diagnostics=[
                ExtractionDiagnostic(
                    diagnostic_code="PDF_OCR_FALLBACK_APPLIED",
                    diagnostic_message="Used OCR fallback on scanned PDF page 1.",
                    severity="info",
                    source_location=SourceLocation(page_number=1),
                )
            ],
            extraction_status=ExtractionStatus.PARTIAL_SUCCESS,
            detected_format=DocumentFormat.PDF,
        )
        with patch.object(web_app.PDFTextExtractor, "extract_result", return_value=mock_extraction):
            code, res = web_app.process_document_upload(
                pdf_bytes, "scanned.pdf", "application/pdf", {"gender": "Male", "age": "40"}
            )
        self.assertEqual(code, 200)
        self.assertEqual(res["detected_format"], DocumentFormat.PDF.value)
        self.assertEqual(res["eligible_observation_count"], 1)
        self.assertTrue(len(res["extraction_diagnostics"]) >= 1)

    # 6. Valid PNG image upload
    def test_06_valid_png_upload(self):
        png_bytes = _make_png_bytes()
        mock_extraction = ExtractionResult(
            observations=[
                RawObservation(
                    raw_label="Fasting Blood Glucose",
                    raw_value_text="101",
                    raw_unit="mg/dL",
                    detected_value=101.0,
                    source_location=SourceLocation(page_number=1, line_number=1, extraction_method="image_ocr"),
                )
            ],
            diagnostics=[],
            extraction_status=ExtractionStatus.SUCCESS,
            detected_format=DocumentFormat.IMAGE,
        )
        with patch.object(web_app.ImageOCRExtractor, "extract_result", return_value=mock_extraction) as mocked_ocr:
            code, res = web_app.process_document_upload(
                png_bytes, "scan.png", "image/png", {"gender": "Female", "age": "32"}
            )
            mocked_ocr.assert_called_once()
        self.assertEqual(code, 200)
        self.assertEqual(res["detected_format"], DocumentFormat.IMAGE.value)
        self.assertEqual(res["eligible_observation_count"], 1)

    # 7. Valid JPEG image upload
    def test_07_valid_jpeg_upload(self):
        jpg_bytes = _make_jpeg_bytes()
        mock_extraction = ExtractionResult(
            observations=[
                RawObservation(
                    raw_label="Creatinine",
                    raw_value_text="0.9",
                    raw_unit="mg/dL",
                    detected_value=0.9,
                    source_location=SourceLocation(page_number=1, line_number=1, extraction_method="image_ocr"),
                )
            ],
            diagnostics=[],
            extraction_status=ExtractionStatus.SUCCESS,
            detected_format=DocumentFormat.IMAGE,
        )
        with patch.object(web_app.ImageOCRExtractor, "extract_result", return_value=mock_extraction):
            code, res = web_app.process_document_upload(
                jpg_bytes, "scan.jpg", "image/jpeg", {"gender": "Male", "age": "28"}
            )
        self.assertEqual(code, 200)
        self.assertEqual(res["detected_format"], DocumentFormat.IMAGE.value)
        self.assertEqual(res["eligible_observation_count"], 1)

    # 8. Malformed multipart request
    def test_08_malformed_multipart_rejected(self):
        _, _, _, _, err = web_app.parse_multipart_upload(
            "multipart/form-data; boundary=abc", b"not-a-valid-multipart-payload"
        )
        self.assertIsNotNone(err)
        self.assertEqual(err[0], 400)

    # 9. Missing file field in multipart upload
    def test_09_missing_file_field_rejected(self):
        boundary = "testboundary9"
        body = _build_multipart_body(boundary, [("gender", None, None, b"Male")])
        _, _, _, _, err = web_app.parse_multipart_upload(
            f"multipart/form-data; boundary={boundary}", body
        )
        self.assertIsNotNone(err)
        self.assertEqual(err[0], 400)
        self.assertEqual(err[1], "MISSING_FILE")

    # 10. Duplicate file fields in multipart upload
    def test_10_duplicate_file_fields_rejected(self):
        boundary = "testboundary10"
        body = _build_multipart_body(
            boundary,
            [
                ("file", "a.txt", "text/plain", b"Glucose: 90 mg/dL"),
                ("file", "b.txt", "text/plain", b"Glucose: 95 mg/dL"),
            ],
        )
        _, _, _, _, err = web_app.parse_multipart_upload(
            f"multipart/form-data; boundary={boundary}", body
        )
        self.assertIsNotNone(err)
        self.assertEqual(err[0], 400)
        self.assertEqual(err[1], "DUPLICATE_FILE_FIELD")

    # 11. Unexpected fields in multipart upload
    def test_11_unexpected_field_rejected(self):
        boundary = "testboundary11"
        body = _build_multipart_body(
            boundary,
            [
                ("file", "a.txt", "text/plain", b"Glucose: 90 mg/dL"),
                ("unexpected_field", None, None, b"bad"),
            ],
        )
        _, _, _, _, err = web_app.parse_multipart_upload(
            f"multipart/form-data; boundary={boundary}", body
        )
        self.assertIsNotNone(err)
        self.assertEqual(err[0], 400)
        self.assertEqual(err[1], "UNEXPECTED_FORM_FIELD")

    # 12. Unsupported binary format
    def test_12_unsupported_binary_rejected(self):
        code, res = web_app.process_document_upload(
            b"MZ\x90\x00\x03\x00\x00\x00", "program.exe", "application/octet-stream", {}
        )
        self.assertEqual(code, 400)
        self.assertEqual(res["status"], "error")
        self.assertIsNone(res["clinical_report"])

    # 13. Spoofed extension (PDF bytes named .png)
    def test_13_spoofed_extension_detected(self):
        pdf_bytes = _make_minimal_pdf_bytes()
        mock_extraction = ExtractionResult(
            observations=[],
            diagnostics=[],
            extraction_status=ExtractionStatus.FAILED,
            detected_format=DocumentFormat.PDF,
        )
        with patch.object(web_app.PDFTextExtractor, "extract_result", return_value=mock_extraction):
            code, res = web_app.process_document_upload(
                pdf_bytes, "fake_image.png", "image/png", {}
            )
        # Either rejected as mismatch or routed by magic bytes to PDF, never blindly trusted as PNG
        self.assertIn(res["detected_format"], (DocumentFormat.PDF.value, DocumentFormat.UNSUPPORTED.value))
        self.assertTrue(len(res["extraction_diagnostics"]) >= 1 or code >= 400)

    # 14. Oversized file (> 10 MB)
    def test_14_oversized_file_rejected(self):
        oversized = b"A" * (10 * 1024 * 1024 + 1)
        code, res = web_app.process_document_upload(oversized, "big.txt", "text/plain", {})
        self.assertEqual(code, 413)
        self.assertEqual(res["status"], "error")
        self.assertIsNone(res["clinical_report"])

    # 15. Empty file
    def test_15_empty_file_rejected(self):
        code, res = web_app.process_document_upload(b"", "empty.txt", "text/plain", {})
        self.assertEqual(code, 400)
        self.assertEqual(res["status"], "error")
        self.assertIsNone(res["clinical_report"])

    # 16. Low-confidence OCR observation produces diagnostic and zero clinical evaluation
    def test_16_low_confidence_ocr_ineligible(self):
        png_bytes = _make_png_bytes()
        mock_extraction = ExtractionResult(
            observations=[],
            diagnostics=[
                ExtractionDiagnostic(
                    diagnostic_code="OCR_LOW_CONFIDENCE",
                    diagnostic_message="OCR confidence 0.42 below threshold 0.85.",
                    severity="warning",
                    source_location=SourceLocation(page_number=1),
                )
            ],
            extraction_status=ExtractionStatus.FAILED,
            detected_format=DocumentFormat.IMAGE,
        )
        with patch.object(web_app.ImageOCRExtractor, "extract_result", return_value=mock_extraction):
            code, res = web_app.process_document_upload(png_bytes, "blurry.png", "image/png", {})
        self.assertEqual(code, 422)
        self.assertEqual(res["eligible_observation_count"], 0)
        self.assertIsNone(res["clinical_report"])
        self.assertTrue(any(d["diagnostic_code"] == "OCR_LOW_CONFIDENCE" for d in res["extraction_diagnostics"]))

    # 17. Unsupported unit rejected by ObservationNormalizer
    def test_17_unsupported_unit_not_evaluated(self):
        payload = b"Fasting Blood Glucose: 100 blobs/L\n"
        code, res = web_app.process_document_upload(payload, "unit_err.txt", "text/plain", {})
        self.assertEqual(code, 200)
        self.assertEqual(res["eligible_observation_count"], 0)
        self.assertIsNone(res["clinical_report"])
        self.assertTrue(
            any(d["ingestion_status"] == IngestionStatus.UNSUPPORTED_UNIT.value for d in res["ingestion_diagnostics"])
        )

    # 18. Missing unit rejected by ObservationNormalizer
    def test_18_missing_unit_not_evaluated(self):
        payload = b"Fasting Blood Glucose: 100\n"
        code, res = web_app.process_document_upload(payload, "no_unit.txt", "text/plain", {})
        self.assertEqual(code, 200)
        self.assertEqual(res["eligible_observation_count"], 0)
        self.assertIsNone(res["clinical_report"])
        self.assertTrue(
            any(d["ingestion_status"] == IngestionStatus.MISSING_UNIT.value for d in res["ingestion_diagnostics"])
        )

    # 19. Unknown biomarker rejected by ObservationNormalizer
    def test_19_unknown_biomarker_not_evaluated(self):
        payload = b"XyzNonExistentBiomarker: 42 mg/dL\n"
        code, res = web_app.process_document_upload(payload, "unknown.txt", "text/plain", {})
        self.assertEqual(code, 200)
        self.assertEqual(res["eligible_observation_count"], 0)
        self.assertIsNone(res["clinical_report"])
        self.assertTrue(
            any(d["ingestion_status"] == IngestionStatus.UNKNOWN_BIOMARKER.value for d in res["ingestion_diagnostics"])
        )

    # 20. Mixed valid and invalid observations -> partial_success, only VALID enters Phase 2
    def test_20_mixed_valid_and_invalid_observations(self):
        payload = b"Fasting Blood Glucose: 95 mg/dL\nXyzUnknown: 42 mg/dL\nCreatinine: 1.0 blobs/L\n"
        code, res = web_app.process_document_upload(
            payload, "mixed.txt", "text/plain", {"gender": "Male", "age": "35"}
        )
        self.assertEqual(code, 200)
        self.assertEqual(res["status"], "partial_success")
        self.assertEqual(res["eligible_observation_count"], 1)
        self.assertEqual(len(res["clinical_findings"]), 1)
        self.assertEqual(len(res["ingestion_diagnostics"]), 2)

    # 21. Direct DiagnosticEngine.analyze_normalized_observations rejects non-VALID
    def test_21_diagnostic_engine_ignores_non_valid_normalized_observations(self):
        repo = SQLClinicalRepository()
        engine = DiagnosticEngine(repo)
        invalid_obs = NormalizedObservation(
            canonical_biomarker_id="glucose",
            raw_label="Glucose",
            original_value_text="100",
            numeric_value=100.0,
            original_unit="blobs/L",
            canonical_unit="mg/dL",
            converted_value=None,
            ingestion_status=IngestionStatus.UNSUPPORTED_UNIT,
            inconclusive_reason="Unsupported unit blobs/L",
        )
        report = engine.analyze_normalized_observations([invalid_obs])
        self.assertEqual(report.total_metrics, 0)
        self.assertEqual(len(report.findings), 0)

    # 22. HTTP handler compatibility for /health, /metrics, /analyze, and /analyze-document
    def test_22_http_handler_endpoints_compatible(self):
        from email.message import Message

        def _dispatch(method: str, path: str, headers_dict: dict, body: bytes = b""):
            handler = web_app.MedicalReportHandler.__new__(web_app.MedicalReportHandler)
            handler.path = path
            handler.command = method
            handler.request_version = "HTTP/1.1"
            handler.headers = Message()
            for k, v in headers_dict.items():
                handler.headers[k] = v
            handler.rfile = io.BytesIO(body)
            handler.wfile = io.BytesIO()
            handler._headers_buffer = []
            status_holder = {}

            def _send_response(code, message=None):
                status_holder["code"] = code

            handler.send_response = _send_response
            handler.send_header = lambda k, v: None
            handler.end_headers = lambda: None
            if method == "GET":
                handler.do_GET()
            else:
                handler.do_POST()
            return status_holder.get("code"), json.loads(handler.wfile.getvalue().decode("utf-8"))

        code, health = _dispatch("GET", "/health", {})
        self.assertEqual(code, 200)
        self.assertIn("registered_biomarkers", health)

        code, metrics = _dispatch("GET", "/metrics", {})
        self.assertEqual(code, 200)
        self.assertIn("metrics", metrics)

        analyze_body = json.dumps(
            {"query": "Fasting Blood Glucose: 95 mg/dL", "gender": "Male", "age_years": 35}
        ).encode("utf-8")
        code, analyze_data = _dispatch(
            "POST",
            "/analyze",
            {"Content-Type": "application/json", "Content-Length": str(len(analyze_body))},
            analyze_body,
        )
        self.assertEqual(code, 200)
        self.assertEqual(analyze_data["total_metrics"], 1)

        boundary = "livehttpboundary"
        mp_body = _build_multipart_body(
            boundary,
            [
                ("file", "live.txt", "text/plain", b"Fasting Blood Glucose: 95 mg/dL\n"),
                ("gender", None, None, b"Male"),
                ("age", None, None, b"35"),
            ],
        )
        code, doc_data = _dispatch(
            "POST",
            "/analyze-document",
            {
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Content-Length": str(len(mp_body)),
            },
            mp_body,
        )
        self.assertEqual(code, 200)
        self.assertEqual(doc_data["eligible_observation_count"], 1)
        self.assertIsNotNone(doc_data["clinical_report"])

    # 23. No permanent uploaded files stored on disk
    def test_23_no_permanent_file_storage_on_disk(self):
        website_dir = os.path.join(PROJECT_ROOT, "website")
        before = set(os.listdir(website_dir))
        unique_name = "ephemeral_upload_probe_9911.txt"
        code, _ = web_app.process_document_upload(
            b"Glucose: 95 mg/dL\n", unique_name, "text/plain", {}
        )
        after = set(os.listdir(website_dir))
        self.assertEqual(code, 200)
        self.assertEqual(before, after)
        self.assertNotIn(unique_name, after)

    # 24. Frontend HTML/JS contract verification
    def test_24_frontend_binary_upload_and_no_offline_fabrication(self):
        js_path = os.path.join(PROJECT_ROOT, "website", "script.js")
        html_path = os.path.join(PROJECT_ROOT, "website", "index.html")
        with open(js_path, "r", encoding="utf-8") as f:
            js_src = f.read()
        with open(html_path, "r", encoding="utf-8") as f:
            html_src = f.read()

        self.assertNotIn("executeClientSideTokenizer", js_src)
        self.assertNotIn("readAsText", js_src)
        self.assertIn("/analyze-document", js_src)
        self.assertIn("FormData", js_src)
        self.assertIn("MAX_UPLOAD_BYTES", js_src)
        self.assertIn(".tsv", html_src)
        self.assertIn("diagnostics-panel", html_src)
        self.assertIn("error-state", html_src)

    # 25. Legacy /analyze: Exact unknown biomarker payload -> health_score=None, inconclusive, no reassuring narrative
    def test_25_legacy_analyze_unknown_biomarker_only_inconclusive(self):
        from email.message import Message

        def _post_analyze(payload_dict):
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

        code, res = _post_analyze({
            "query": "Technical Metric A: 123",
            "gender": "male",
            "age": 30,
            "category": "all",
        })
        self.assertEqual(code, 200)
        self.assertIsNone(res["health_score"])
        self.assertEqual(res["status"], "inconclusive")
        self.assertEqual(res["risk_level"], "Inconclusive")
        self.assertNotIn("Optimal Physiological", res["risk_description"])
        self.assertEqual(res["normal_metrics"], 0)
        self.assertEqual(res["inconclusive_metrics"], 1)
        self.assertEqual(res["dietary_recommendations"], [])
        self.assertEqual(res["activity_recommendations"], [])
        self.assertEqual(res["contraindications_to_avoid"], [])
        self.assertEqual(res["physician_escalations"], [])
        self.assertNotIn("comfortably reside", res["clinical_narrative"])

        # All-inconclusive observations over HTTP handler
        code2, res2 = _post_analyze({
            "query": "Technical Metric A: 123\nFasting Blood Glucose: 95 blobs/L\nHbA1c: 5.5\n",
            "gender": "male",
            "age": 30,
        })
        self.assertEqual(code2, 200)
        self.assertIsNone(res2["health_score"])
        self.assertEqual(res2["status"], "inconclusive")
        self.assertEqual(res2["normal_metrics"], 0)
        self.assertEqual(res2["inconclusive_metrics"], 3)
        self.assertEqual(res2["dietary_recommendations"], [])

        # Mixed valid and inconclusive observations over HTTP handler (1 evaluated + 1 inconclusive)
        code3, res3 = _post_analyze({
            "query": "Fasting Blood Glucose: 95 mg/dL\nTechnical Metric A: 123\n",
            "gender": "male",
            "age": 30,
        })
        self.assertEqual(code3, 200)
        self.assertIsNone(res3["health_score"])
        self.assertEqual(res3["risk_level"], "Inconclusive")
        self.assertEqual(res3["normal_metrics"], 1)
        self.assertEqual(res3["inconclusive_metrics"], 1)
        self.assertNotIn("Optimal Physiological Baseline", res3["risk_description"])
        self.assertNotIn("All tested parameters", res3["clinical_narrative"])

        # Existing multi-marker valid clinical evaluation over HTTP handler remains unchanged
        code4, res4 = _post_analyze({
            "query": "Fasting Blood Glucose: 95 mg/dL\nALT: 25 U/L\n",
            "gender": "male",
            "age": 30,
        })
        self.assertEqual(code4, 200)
        self.assertEqual(res4["health_score"], 100)
        self.assertEqual(res4["risk_level"], "Low")
        self.assertEqual(res4["risk_description"], "Optimal Physiological Baseline")
        self.assertEqual(res4["normal_metrics"], 2)
        self.assertEqual(res4["inconclusive_metrics"], 0)

    # 26. Legacy analyze_report: All observations inconclusive (unknown + unsupported unit + missing unit)
    def test_26_legacy_analyze_all_inconclusive_no_artificial_score(self):
        repo = SQLClinicalRepository()
        engine = DiagnosticEngine(repo)
        report = engine.analyze_report(
            report_text="Technical Metric A: 123\nFasting Blood Glucose: 95 blobs/L\nHbA1c: 5.5\n",
            gender="Male",
            age=35,
        )
        self.assertIsNone(report.health_score)
        self.assertEqual(report.status, "inconclusive")
        self.assertEqual(report.risk_level, "Inconclusive")
        self.assertEqual(report.normal_metrics, 0)
        self.assertEqual(report.inconclusive_metrics, 3)
        self.assertEqual(report.dietary_recommendations, [])
        self.assertIn("No recognized biomarkers could be clinically evaluated", report.clinical_narrative)

    # 27. Legacy analyze_report: Mixed multi-marker valid + inconclusive never claims all parameters are normal
    def test_27_legacy_analyze_mixed_valid_and_inconclusive(self):
        repo = SQLClinicalRepository()
        engine = DiagnosticEngine(repo)
        report = engine.analyze_report(
            report_text="Fasting Blood Glucose: 95 mg/dL\nALT: 25 U/L\nTechnical Metric A: 123\n",
            gender="Male",
            age=35,
        )
        self.assertIsNone(report.health_score)
        self.assertEqual(report.risk_level, "Inconclusive")
        self.assertEqual(report.normal_metrics, 2)
        self.assertEqual(report.inconclusive_metrics, 1)
        self.assertNotIn("Optimal Physiological Baseline", report.risk_description)
        self.assertNotIn("All tested parameters", report.clinical_narrative)
        self.assertIn("inconclusive or unknown", report.clinical_narrative)

    # 28. Existing multi-marker valid clinical evaluation remains unchanged
    def test_28_legacy_analyze_valid_evaluation_unchanged(self):
        repo = SQLClinicalRepository()
        engine = DiagnosticEngine(repo)
        report = engine.analyze_report(
            report_text="Fasting Blood Glucose: 95 mg/dL\nALT: 25 U/L\n",
            gender="Male",
            age=35,
        )
        self.assertEqual(report.health_score, 100)
        self.assertEqual(report.risk_level, "Low")
        self.assertEqual(report.risk_description, "Optimal Physiological Baseline")
        self.assertEqual(report.normal_metrics, 2)
        self.assertEqual(report.inconclusive_metrics, 0)
        self.assertIn("All tested parameters comfortably reside", report.clinical_narrative)

    # 29. Frontend diagnostics DOM rendering across all 7 required scenarios
    def test_29_frontend_diagnostics_rendering_all_scenarios(self):
        import shutil
        import subprocess

        node_bin = shutil.which("node")
        self.assertIsNotNone(node_bin, "Node.js is required to execute frontend JS rendering tests.")

        js_path = os.path.join(PROJECT_ROOT, "website", "script.js")
        html_path = os.path.join(PROJECT_ROOT, "website", "index.html")
        with open(html_path, "r", encoding="utf-8") as f:
            html_src = f.read()

        # Verify section placement: after Patient Summary (res-narrative-summary) and before Biomarkers Breakdown (results-subtabs)
        pos_summary = html_src.index("res-narrative-summary")
        pos_diag = html_src.index("id=\"diagnostics-panel\"")
        pos_subtabs = html_src.index("results-subtabs")
        self.assertLess(pos_summary, pos_diag)
        self.assertLess(pos_diag, pos_subtabs)

        node_test_script = r"""
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

function makeClassList(initial = []) {
    const set = new Set(initial);
    return {
        add: (...cls) => cls.forEach(c => set.add(c)),
        remove: (...cls) => cls.forEach(c => set.delete(c)),
        contains: (c) => set.has(c)
    };
}

function makeElement(id, initialHidden = false) {
    const el = {
        id,
        textContent: '',
        value: '',
        className: '',
        children: [],
        style: {},
        classList: makeClassList(initialHidden ? ['hidden'] : []),
        appendChild: (child) => { el.children.push(child); },
        querySelector: () => makeElement('q'),
        addEventListener: () => {},
        scrollIntoView: () => {},
        setAttribute: () => {},
        getAttribute: () => null,
        _innerHTML: ''
    };
    Object.defineProperty(el, 'innerHTML', {
        get: () => el._innerHTML,
        set: (v) => {
            el._innerHTML = String(v);
            if (v === '') el.children = [];
        }
    });
    return el;
}

const elements = {};
const ids = [
    'empty-state', 'loading-state', 'result-state', 'error-state',
    'diagnostics-panel', 'diag-status-badge', 'diag-summary-text',
    'diagnostics-empty-state', 'extraction-diagnostics-section', 'extraction-diagnostics-list',
    'ingestion-diagnostics-section', 'ingestion-diagnostics-list',
    'res-health-score', 'res-total-markers', 'res-normal-markers', 'res-abnormal-markers',
    'res-critical-markers', 'res-risk-badge', 'res-narrative-summary', 'res-timestamp',
    'count-all', 'count-flagged', 'count-normal', 'biomarkers-table-body',
    'rec-diet-list', 'rec-activity-list', 'rec-avoid-list', 'doctor-questions-list',
    'results-panel', 'chat-messages', 'chat-input', 'toast-container'
];
ids.forEach(id => { elements[id] = makeElement(id, id === 'diagnostics-panel'); });

const sandbox = {
    console,
    Date,
    Math,
    Array,
    String,
    Number,
    Object,
    JSON,
    setTimeout: () => {},
    FormData: function() {},
    localStorage: { getItem: () => 'light', setItem: () => {} },
    fetch: async () => ({ ok: false }),
    window: {},
    document: {
        addEventListener: () => {},
        getElementById: (id) => {
            if (!elements[id]) elements[id] = makeElement(id);
            return elements[id];
        },
        querySelectorAll: () => [],
        querySelector: () => makeElement('qs'),
        createElement: (tag) => makeElement(tag)
    }
};
sandbox.window = sandbox;

const jsCode = fs.readFileSync(process.argv[1], 'utf8');
vm.runInNewContext(jsCode, sandbox);

function renderEnvelope(env) {
    const model = sandbox.mapDocumentResponseToClientModel(env);
    sandbox.renderAnalysisResults(model);
}

// 1 & 6. Unknown biomarker diagnostic appears even when clinical_report is null (0 eligible)
renderEnvelope({
    detected_format: 'PLAIN_TEXT',
    document_processing_status: 'EXTRACTED',
    extraction_status: 'SUCCESS',
    extracted_observation_count: 1,
    eligible_observation_count: 0,
    extraction_diagnostics: [],
    ingestion_diagnostics: [{
        raw_label: 'Technical Metric A',
        original_value_text: '123',
        original_unit: null,
        ingestion_status: 'UNKNOWN_BIOMARKER',
        reason: "Unrecognized biomarker label: 'Technical Metric A'.",
        source_location: { page_number: 1, line_number: 1 }
    }],
    clinical_report: null
});
assert.strictEqual(elements['diagnostics-panel'].classList.contains('hidden'), false);
assert.strictEqual(elements['ingestion-diagnostics-section'].classList.contains('hidden'), false);
assert.strictEqual(elements['diagnostics-empty-state'].classList.contains('hidden'), true);
const unkHtml = elements['ingestion-diagnostics-list'].children[0].innerHTML;
assert(unkHtml.includes('UNKNOWN_BIOMARKER'));
assert(unkHtml.includes('Technical Metric A'));
assert(unkHtml.includes('123'));
assert(unkHtml.includes('Page 1, Line 1'));

// 2. Missing-unit diagnostic appears
renderEnvelope({
    detected_format: 'PLAIN_TEXT',
    document_processing_status: 'EXTRACTED',
    extraction_status: 'SUCCESS',
    extracted_observation_count: 1,
    eligible_observation_count: 0,
    extraction_diagnostics: [],
    ingestion_diagnostics: [{
        raw_label: 'Fasting Blood Glucose',
        original_value_text: '100',
        original_unit: null,
        ingestion_status: 'MISSING_UNIT',
        reason: 'Missing unit for observation.',
        source_location: { line_number: 2 }
    }],
    clinical_report: null
});
assert(elements['ingestion-diagnostics-list'].children[0].innerHTML.includes('MISSING_UNIT'));

// 3. Unsupported-unit diagnostic appears
renderEnvelope({
    detected_format: 'CSV',
    document_processing_status: 'EXTRACTED',
    extraction_status: 'SUCCESS',
    extracted_observation_count: 1,
    eligible_observation_count: 0,
    extraction_diagnostics: [],
    ingestion_diagnostics: [{
        raw_label: 'Fasting Blood Glucose',
        original_value_text: '100',
        original_unit: 'blobs/L',
        ingestion_status: 'UNSUPPORTED_UNIT',
        reason: 'Unsupported unit blobs/L.',
        source_location: { row_number: 2 }
    }],
    clinical_report: null
});
const unsupHtml = elements['ingestion-diagnostics-list'].children[0].innerHTML;
assert(unsupHtml.includes('UNSUPPORTED_UNIT'));
assert(unsupHtml.includes('blobs/L'));

// 4 & 5. Low-confidence OCR & extraction warnings appear separately
renderEnvelope({
    detected_format: 'IMAGE',
    document_processing_status: 'EXTRACTION_FAILED',
    extraction_status: 'FAILED',
    extracted_observation_count: 0,
    eligible_observation_count: 0,
    extraction_diagnostics: [
        {
            diagnostic_code: 'OCR_LOW_CONFIDENCE',
            diagnostic_message: 'OCR confidence 0.42 below threshold 0.85.',
            severity: 'warning',
            source_location: { page_number: 1 }
        },
        {
            diagnostic_code: 'OCR_TABLE_STRUCTURE_UNCERTAIN',
            diagnostic_message: 'Table columns could not be reconstructed.',
            severity: 'error',
            source_location: { page_number: 1 }
        }
    ],
    ingestion_diagnostics: [],
    clinical_report: null
});
assert.strictEqual(elements['extraction-diagnostics-section'].classList.contains('hidden'), false);
assert.strictEqual(elements['ingestion-diagnostics-section'].classList.contains('hidden'), true);
assert.strictEqual(elements['extraction-diagnostics-list'].children.length, 2);
assert(elements['extraction-diagnostics-list'].children[0].innerHTML.includes('OCR_LOW_CONFIDENCE'));
assert(elements['extraction-diagnostics-list'].children[1].innerHTML.includes('OCR_TABLE_STRUCTURE_UNCERTAIN'));

// 7. Empty diagnostics produce appropriate empty state
renderEnvelope({
    detected_format: 'PLAIN_TEXT',
    document_processing_status: 'EXTRACTED',
    extraction_status: 'SUCCESS',
    extracted_observation_count: 1,
    eligible_observation_count: 1,
    extraction_diagnostics: [],
    ingestion_diagnostics: [],
    clinical_report: {
        status: 'success',
        health_score: 100,
        risk_level: 'Low',
        risk_description: 'Optimal Physiological Baseline',
        total_metrics: 1,
        normal_metrics: 1,
        abnormal_metrics: 0,
        critical_metrics: 0,
        inconclusive_metrics: 0,
        findings: [],
        clinical_narrative: 'All good.',
        dietary_recommendations: [],
        activity_recommendations: [],
        contraindications_to_avoid: [],
        physician_escalations: []
    }
});
assert.strictEqual(elements['diagnostics-panel'].classList.contains('hidden'), false);
assert.strictEqual(elements['diagnostics-empty-state'].classList.contains('hidden'), false);
assert.strictEqual(elements['extraction-diagnostics-section'].classList.contains('hidden'), true);
assert.strictEqual(elements['ingestion-diagnostics-section'].classList.contains('hidden'), true);
console.log('FRONTEND_DIAGNOSTICS_OK');
"""
        proc = subprocess.run(
            [node_bin, "-e", node_test_script, js_path],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, f"Node frontend test failed: {proc.stderr}\n{proc.stdout}")
        self.assertIn("FRONTEND_DIAGNOSTICS_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
