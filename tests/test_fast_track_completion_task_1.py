import io
import json
import os
import sys
import unittest
from PIL import Image, ImageDraw, ImageFont

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from tests.test_phase_3_pdf_extractor import _build_technical_pdf
from tests.test_phase_3_ocr_extractor import _build_image_only_pdf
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


def _make_pdf_from_pages(pages_lines: list) -> bytes:
    streams = []
    for lines in pages_lines:
        cmds = ["BT", "/F1 11 Tf", "50 750 Td", "14 TL"]
        for idx, line in enumerate(lines):
            escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            if idx == 0:
                cmds.append(f"({escaped}) Tj")
            else:
                cmds.append(f"T* ({escaped}) Tj")
        cmds.append("ET")
        streams.append("\n".join(cmds).encode("latin-1"))
    return _build_technical_pdf(streams)


def _render_lab_image(lines: list, fmt: str = "PNG") -> bytes:
    img = Image.new("RGB", (900, max(260, 70 + len(lines) * 48)), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 26)
    except Exception:
        font = ImageFont.load_default()
    y = 30
    for line in lines:
        draw.text((35, y), line, fill=(0, 0, 0), font=font)
        y += 46
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


class TestFastTrackCompletionTask1(unittest.TestCase):
    """End-to-end reliability audit tests for Fast-Track Completion Task 1."""

    # ------------------------------------------------------------------
    # PART A: Summary Counter Reconciliation
    # ------------------------------------------------------------------
    def test_part_a_summary_counter_reconciliation(self):
        pdf_bytes = _make_pdf_from_pages([[
            "Age: 45 years",
            "Biological Sex: Male",
            "Hemoglobin: 15.0 g/dL",
            "WBC Count: 7200 /uL",
            "Platelet Count: 250 K/uL",
            "Fasting Blood Glucose: 92 mg/dL",
            "ALT: 25 U/L",
            "uACR: 18 mg/g",
            "Total Cholesterol: 225 mg/dL",
            "LDL Cholesterol: 135 mg/dL",
            "Triglycerides: 190 mg/dL",
            "eGFR: 82 mL/min/1.73m2",
        ]])
        code, res = web_app.process_document_upload(pdf_bytes, "part_a.pdf", "application/pdf", {})
        self.assertEqual(code, 200)
        rep = res["clinical_report"]
        self.assertEqual(rep["total_metrics"], 10)
        self.assertEqual(rep["normal_metrics"], 6)
        self.assertEqual(rep["flagged_metrics"], 3)
        self.assertEqual(rep["critical_metrics"], 0)
        self.assertEqual(rep["categorized_metrics"], 1)
        self.assertEqual(rep["inconclusive_metrics"], 0)
        self.assertEqual(
            rep["normal_metrics"]
            + rep["flagged_metrics"]
            + rep["critical_metrics"]
            + rep["categorized_metrics"]
            + rep["inconclusive_metrics"],
            rep["total_metrics"],
        )
        egfr_f = next(f for f in rep["findings"] if f["metric_id"] == "egfr")
        self.assertEqual(egfr_f["clinical_category"], "G2")
        self.assertEqual(egfr_f["status"], "Mildly Decreased")
        self.assertFalse(egfr_f["is_abnormal"])

    # ------------------------------------------------------------------
    # PART B: Demographic Extraction Regression (/analyze & /analyze-document)
    # ------------------------------------------------------------------
    def test_part_b_demographic_extraction_both_endpoints(self):
        # 1. Explicit Age 45 + Biological Sex: Male -> eGFR G2 & uACR A1 evaluated
        text_bio = "Age: 45 years\nBiological Sex: Male\neGFR: 82 mL/min/1.73m2\nuACR: 18 mg/g"
        c_an, r_an = _post_analyze({"query": text_bio})
        self.assertEqual(c_an, 200)
        self.assertFalse(any(f["status"] == "Unknown Metric" for f in r_an["findings"]))
        self.assertEqual(next(f for f in r_an["findings"] if f["metric_id"] == "egfr")["clinical_category"], "G2")
        self.assertEqual(next(f for f in r_an["findings"] if f["metric_id"] == "uacr")["clinical_category"], "A1")

        pdf_bio = _make_pdf_from_pages([text_bio.splitlines()])
        c_doc, r_doc = web_app.process_document_upload(pdf_bio, "bio.pdf", "application/pdf", {})
        self.assertEqual(c_doc, 200)
        self.assertEqual(r_doc["ingestion_diagnostics"], [])
        self.assertEqual(r_doc["extracted_patient_context"]["age_years"], 45.0)
        self.assertEqual(r_doc["extracted_patient_context"]["biological_sex"], "male")

        # 2. Generic Gender: Male -> NOT treated as biological sex; eGFR & uACR remain Inconclusive
        text_gen = "Age: 45 years\nGender: Male\neGFR: 82 mL/min/1.73m2\nuACR: 18 mg/g"
        c_an_g, r_an_g = _post_analyze({"query": text_gen})
        self.assertEqual(c_an_g, 200)
        self.assertFalse(any(f["status"] == "Unknown Metric" for f in r_an_g["findings"]))
        self.assertTrue(all(f["status"] == "Inconclusive" for f in r_an_g["findings"]))

        pdf_gen = _make_pdf_from_pages([text_gen.splitlines()])
        c_doc_g, r_doc_g = web_app.process_document_upload(pdf_gen, "gen.pdf", "application/pdf", {})
        self.assertEqual(c_doc_g, 200)
        self.assertEqual(r_doc_g["ingestion_diagnostics"], [])
        self.assertIsNone(r_doc_g["extracted_patient_context"]["biological_sex"])
        self.assertTrue(r_doc_g["extracted_patient_context"]["sex_ambiguous"])
        self.assertTrue(all(f["status"] == "Inconclusive" for f in r_doc_g["clinical_report"]["findings"]))

        # 3. Conflicting UI vs Document context -> Inconclusive + CONTEXT CONFLICT
        c_conf, r_conf = web_app.process_document_upload(
            pdf_bio, "conf.pdf", "application/pdf", {"age_years": "35", "gender": "male"}
        )
        self.assertEqual(c_conf, 200)
        self.assertIn("CONTEXT CONFLICT", r_conf["clinical_report"]["clinical_narrative"])
        self.assertTrue(all(f["status"] == "Inconclusive" for f in r_conf["clinical_report"]["findings"]))

    # ------------------------------------------------------------------
    # PART C: Document Ingestion Acceptance (8 Formats)
    # ------------------------------------------------------------------
    def test_part_c_all_eight_document_formats(self):
        ctx = {"age_years": "45", "gender": "male"}

        # 1. Digital PDF
        digital_pdf = _make_pdf_from_pages([[
            "Age: 45 years",
            "Biological Sex: Male",
            "Fasting Blood Glucose: 94 mg/dL",
            "Hemoglobin: 15.1 g/dL",
        ]])
        c1, r1 = web_app.process_document_upload(digital_pdf, "digital.pdf", "application/pdf", {})
        self.assertEqual(c1, 200)
        self.assertEqual(r1["detected_format"], "PDF")
        self.assertEqual(r1["eligible_observation_count"], 2)
        self.assertEqual(r1["clinical_report"]["normal_metrics"], 2)

        # 2. Scanned PDF (rendered image embedded in PDF -> pypdfium2 + RapidOCR)
        scan_img = _render_lab_image([
            "Age: 45 years",
            "Biological Sex: Male",
            "Fasting Blood Glucose: 94 mg/dL",
            "Hemoglobin: 15.1 g/dL",
        ], fmt="PNG")
        scanned_pdf = _build_image_only_pdf(Image.open(io.BytesIO(scan_img)))
        c2, r2 = web_app.process_document_upload(scanned_pdf, "scanned.pdf", "application/pdf", {})
        self.assertEqual(c2, 200)
        self.assertEqual(r2["detected_format"], "PDF")
        self.assertGreaterEqual(r2["eligible_observation_count"], 2)
        self.assertIsNotNone(r2["clinical_report"])
        self.assertGreaterEqual(r2["clinical_report"]["normal_metrics"], 2)

        # 3. Multipage PDF
        multipage_pdf = _make_pdf_from_pages([
            ["Age: 45 years", "Biological Sex: Male", "Fasting Blood Glucose: 94 mg/dL"],
            ["Hemoglobin: 15.1 g/dL", "ALT: 28 U/L"],
        ])
        c3, r3 = web_app.process_document_upload(multipage_pdf, "multipage.pdf", "application/pdf", {})
        self.assertEqual(c3, 200)
        self.assertEqual(r3["eligible_observation_count"], 3)
        self.assertEqual(r3["clinical_report"]["normal_metrics"], 3)

        # 4. JPG/JPEG
        jpg_bytes = _render_lab_image([
            "Fasting Blood Glucose: 94 mg/dL",
            "Hemoglobin: 15.1 g/dL",
        ], fmt="JPEG")
        c4, r4 = web_app.process_document_upload(jpg_bytes, "lab.jpg", "image/jpeg", ctx)
        self.assertEqual(c4, 200)
        self.assertEqual(r4["detected_format"], "IMAGE")
        self.assertGreaterEqual(r4["eligible_observation_count"], 2)
        self.assertGreaterEqual(r4["clinical_report"]["normal_metrics"], 2)

        # 5. PNG
        png_bytes = _render_lab_image([
            "Fasting Blood Glucose: 94 mg/dL",
            "Hemoglobin: 15.1 g/dL",
        ], fmt="PNG")
        c5, r5 = web_app.process_document_upload(png_bytes, "lab.png", "image/png", ctx)
        self.assertEqual(c5, 200)
        self.assertEqual(r5["detected_format"], "IMAGE")
        self.assertGreaterEqual(r5["eligible_observation_count"], 2)
        self.assertGreaterEqual(r5["clinical_report"]["normal_metrics"], 2)

        # 6. CSV
        csv_bytes = b"Biomarker,Result,Unit\nFasting Blood Glucose,94,mg/dL\nHemoglobin,15.1,g/dL\n"
        c6, r6 = web_app.process_document_upload(csv_bytes, "lab.csv", "text/csv", ctx)
        self.assertEqual(c6, 200)
        self.assertEqual(r6["detected_format"], "CSV")
        self.assertEqual(r6["eligible_observation_count"], 2)
        self.assertEqual(r6["clinical_report"]["normal_metrics"], 2)

        # 7. TSV
        tsv_bytes = b"Biomarker\tResult\tUnit\nFasting Blood Glucose\t94\tmg/dL\nHemoglobin\t15.1\tg/dL\n"
        c7, r7 = web_app.process_document_upload(tsv_bytes, "lab.tsv", "text/tab-separated-values", ctx)
        self.assertEqual(c7, 200)
        self.assertEqual(r7["detected_format"], "TSV")
        self.assertEqual(r7["eligible_observation_count"], 2)
        self.assertEqual(r7["clinical_report"]["normal_metrics"], 2)

        # 8. TXT
        txt_bytes = b"Age: 45 years\nBiological Sex: Male\nFasting Blood Glucose: 94 mg/dL\nHemoglobin: 15.1 g/dL\n"
        c8, r8 = web_app.process_document_upload(txt_bytes, "lab.txt", "text/plain", {})
        self.assertEqual(c8, 200)
        self.assertEqual(r8["detected_format"], "PLAIN_TEXT")
        self.assertEqual(r8["eligible_observation_count"], 2)
        self.assertEqual(r8["clinical_report"]["normal_metrics"], 2)

    # ------------------------------------------------------------------
    # PART D: Error Handling
    # ------------------------------------------------------------------
    def test_part_d_error_handling_matrix(self):
        # 1. Corrupted PDF
        c_corr, r_corr = web_app.process_document_upload(b"%PDF-1.4\nCORRUPTED_GARBAGE", "bad.pdf", "application/pdf", {})
        self.assertEqual(c_corr, 422)
        self.assertEqual(r_corr["status"], "error")
        self.assertIsNone(r_corr["clinical_report"])

        # 2. Empty image (blank white PNG)
        blank_buf = io.BytesIO()
        Image.new("RGB", (400, 200), color=(255, 255, 255)).save(blank_buf, format="PNG")
        c_blank, r_blank = web_app.process_document_upload(blank_buf.getvalue(), "blank.png", "image/png", {})
        self.assertEqual(c_blank, 200)
        self.assertEqual(r_blank["eligible_observation_count"], 0)
        self.assertIsNone(r_blank["clinical_report"])

        # 3. Unsupported file type
        c_unsup, r_unsup = web_app.process_document_upload(b"MZ\x90\x00", "evil.exe", "application/octet-stream", {})
        self.assertEqual(c_unsup, 400)
        self.assertEqual(r_unsup["status"], "error")

        # 4. Poor-quality scan (tiny unreadable text)
        tiny_img = Image.new("RGB", (300, 120), color=(240, 240, 240))
        d_tiny = ImageDraw.Draw(tiny_img)
        d_tiny.text((10, 10), "Hb 14", fill=(230, 230, 230))
        tiny_buf = io.BytesIO()
        tiny_img.save(tiny_buf, format="PNG")
        c_poor, r_poor = web_app.process_document_upload(tiny_buf.getvalue(), "poor.png", "image/png", {})
        self.assertEqual(c_poor, 200)
        self.assertEqual(r_poor["eligible_observation_count"], 0)
        self.assertIsNone(r_poor["clinical_report"])

        # 5. Missing demographic context -> Inconclusive, no score
        txt_no_demo = b"eGFR: 82 mL/min/1.73m2\nHemoglobin: 15.0 g/dL\n"
        c_nd, r_nd = web_app.process_document_upload(txt_no_demo, "no_demo.txt", "text/plain", {})
        self.assertEqual(c_nd, 200)
        self.assertTrue(all(f["status"] == "Inconclusive" for f in r_nd["clinical_report"]["findings"]))
        self.assertIsNone(r_nd["clinical_report"]["health_score"])

        # 6. Invalid measurement units -> rejected from clinical scoring
        txt_bad_unit = b"Age: 45 years\nBiological Sex: Male\nHemoglobin: 15.0 bananas\n"
        c_bu, r_bu = web_app.process_document_upload(txt_bad_unit, "bad_unit.txt", "text/plain", {})
        self.assertEqual(c_bu, 200)
        self.assertEqual(r_bu["eligible_observation_count"], 0)
        self.assertIsNone(r_bu["clinical_report"])
        self.assertTrue(len(r_bu["ingestion_diagnostics"]) >= 1)

        # 7. Partial laboratory reports (1 valid + 1 malformed)
        txt_part = b"Age: 45 years\nBiological Sex: Male\nFasting Blood Glucose: 92 mg/dL\nUnknownMarker: 42 mg/dL\n"
        c_pt, r_pt = web_app.process_document_upload(txt_part, "partial.txt", "text/plain", {})
        self.assertEqual(c_pt, 200)
        self.assertEqual(r_pt["eligible_observation_count"], 1)
        self.assertEqual(r_pt["clinical_report"]["normal_metrics"], 1)
        self.assertTrue(len(r_pt["ingestion_diagnostics"]) >= 1)

        # 8. Duplicate observations in same report -> deduplicated in clinical evaluation
        txt_dup = b"Age: 45 years\nBiological Sex: Male\nFasting Blood Glucose: 92 mg/dL\nFasting Blood Glucose: 92 mg/dL\n"
        c_dp, r_dp = web_app.process_document_upload(txt_dup, "dup.txt", "text/plain", {})
        self.assertEqual(c_dp, 200)
        self.assertEqual(r_dp["clinical_report"]["total_metrics"], 1)


if __name__ == "__main__":
    unittest.main()
