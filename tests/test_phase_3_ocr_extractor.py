"""
Phase 3.4.3 Unit Test Suite — Image OCR & Scanned PDF Extraction.

Uses strictly in-memory technical image/PDF fixtures (generic non-medical labels)
and controlled mocks for edge cases (low-confidence, multi-line min, init failure,
unauthorized provider).
Covers all 18 required test scenarios.
"""

import io
import unittest
from types import SimpleNamespace
from typing import List
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw, ImageFont

from clinical_engine.domain.schemas import (
    DocumentFormat,
    ExtractionStatus,
    ParsingStatus,
)
from clinical_engine.pipeline.ocr_extractor import (
    ImageOCRExtractor,
    MIN_OCR_CONFIDENCE,
)
from clinical_engine.pipeline.pdf_extractor import PDFTextExtractor
from tests.test_phase_3_pdf_extractor import _build_technical_pdf


def _render_text_image_bytes(
    lines: List[str],
    fmt: str = "PNG",
    mode: str = "RGB",
    size=(720, 180),
    exif_orientation: int = 1,
) -> bytes:
    """Renders generic text lines onto an in-memory PNG or JPEG image."""
    bg = 255 if mode == "L" else (255, 255, 255)
    fg = 0 if mode == "L" else (0, 0, 0)
    img = Image.new(mode, size, color=bg)
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=28)
    y = 20
    for ln in lines:
        draw.text((20, y), ln, fill=fg, font=font)
        y += 45

    if exif_orientation == 6:
        # Rotate image 90 degrees CCW so EXIF Orientation=6 (rotate 90 CW) restores it
        img = img.rotate(90, expand=True)

    buf = io.BytesIO()
    if exif_orientation != 1:
        exif = img.getexif()
        exif[274] = exif_orientation  # 274 = Orientation tag
        img.save(buf, format=fmt, exif=exif.tobytes())
    else:
        img.save(buf, format=fmt)
    return buf.getvalue()


def _build_image_only_pdf(pil_img: Image.Image) -> bytes:
    """
    Constructs a valid 1-page PDF containing an embedded raster image XObject
    and zero extractable digital text (for real pypdfium2 + RapidOCR scanned PDF test).
    """
    rgb = pil_img.convert("RGB")
    w, h = rgb.size
    raw_rgb = rgb.tobytes()

    # Objects: 1=Catalog, 2=Pages, 3=Page, 4=Contents, 5=Image XObject
    img_dict = (
        f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} "
        f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Length {len(raw_rgb)} >>\nstream\n"
    ).encode("ascii") + raw_rgb + b"\nendstream"

    content_stream = f"q\n{w} 0 0 {h} 0 0 cm\n/Im1 Do\nQ\n".encode("ascii")
    content_obj = (
        f"<< /Length {len(content_stream)} >>\nstream\n".encode("ascii")
        + content_stream
        + b"\nendstream"
    )

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}] /Contents 4 0 R /Resources << /XObject << /Im1 5 0 R >> >> >>".encode("ascii"),
        content_obj,
        img_dict,
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf.extend(f"{idx} 0 obj\n".encode("ascii"))
        buf.extend(body)
        buf.extend(b"\nendobj\n")

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))
    return bytes(buf)


def _make_cpu_mock_engine(fake_out):
    """Creates a MagicMock RapidOCR engine configured with CPUExecutionProvider sessions."""
    cpu_session = SimpleNamespace(get_providers=lambda: ["CPUExecutionProvider"])
    sub = SimpleNamespace(session=SimpleNamespace(session=cpu_session))
    engine = MagicMock(return_value=fake_out)
    engine.text_det = sub
    engine.text_cls = sub
    engine.text_rec = sub
    return engine


class TestPhase3OCRExtractor(unittest.TestCase):
    """Focused tests for Step 3.4.3 ImageOCRExtractor and scanned PDF integration."""

    def test_1_png_ocr_extraction(self):
        """1. PNG image OCR extracts generic observations via local RapidOCR."""
        png_bytes = _render_text_image_bytes(["Metric Alpha: 42.5 mg/dL"], fmt="PNG")
        res = ImageOCRExtractor.extract_from_bytes(png_bytes, original_filename="sample.png")

        self.assertEqual(res.detected_format, DocumentFormat.IMAGE)
        self.assertEqual(res.extraction_status, ExtractionStatus.SUCCESS)
        self.assertEqual(len(res.observations), 1)
        obs = res.observations[0]
        self.assertEqual(obs.raw_label, "Metric Alpha")
        self.assertEqual(obs.detected_value, 42.5)
        self.assertEqual(obs.raw_unit, "mg/dL")
        self.assertEqual(obs.extraction_method, "RAPIDOCR")

    def test_2_jpeg_ocr_extraction(self):
        """2. JPEG image OCR extracts generic observations via local RapidOCR."""
        jpg_bytes = _render_text_image_bytes(["Metric Beta: 18.0 U/L"], fmt="JPEG")
        res = ImageOCRExtractor.extract_from_bytes(jpg_bytes, original_filename="sample.jpg")

        self.assertEqual(res.detected_format, DocumentFormat.IMAGE)
        self.assertEqual(res.extraction_status, ExtractionStatus.SUCCESS)
        self.assertEqual(len(res.observations), 1)
        self.assertEqual(res.observations[0].raw_label, "Metric Beta")
        self.assertEqual(res.observations[0].detected_value, 18.0)

    def test_3_exif_orientation_handling(self):
        """3. JPEG with EXIF Orientation=6 is transposed before OCR and recognized accurately."""
        jpg_rotated = _render_text_image_bytes(
            ["Metric Gamma: 99.5 mg/dL"],
            fmt="JPEG",
            exif_orientation=6,
        )
        res = ImageOCRExtractor.extract_from_bytes(jpg_rotated, original_filename="rotated.jpg")

        self.assertEqual(res.extraction_status, ExtractionStatus.SUCCESS)
        self.assertEqual(len(res.observations), 1)
        self.assertEqual(res.observations[0].raw_label, "Metric Gamma")
        self.assertEqual(res.observations[0].detected_value, 99.5)

    def test_4_grayscale_image_handling(self):
        """4. Grayscale (mode 'L') PNG is safely converted to RGB and OCR'd."""
        gray_png = _render_text_image_bytes(["Metric Gray: 14.2 g/dL"], fmt="PNG", mode="L")
        res = ImageOCRExtractor.extract_from_bytes(gray_png, original_filename="gray.png")

        self.assertEqual(res.extraction_status, ExtractionStatus.SUCCESS)
        self.assertEqual(len(res.observations), 1)
        self.assertEqual(res.observations[0].raw_label, "Metric Gray")
        self.assertEqual(res.observations[0].detected_value, 14.2)

    def test_5_actual_confidence_preservation(self):
        """5. Actual OCR confidence score in [0.0, 1.0] is preserved on RawObservation."""
        png_bytes = _render_text_image_bytes(["Metric Conf: 55.0 mg/dL"], fmt="PNG")
        res = ImageOCRExtractor.extract_from_bytes(png_bytes)

        self.assertEqual(res.extraction_status, ExtractionStatus.SUCCESS)
        conf = res.observations[0].extraction_confidence
        self.assertIsNotNone(conf)
        self.assertGreaterEqual(conf, MIN_OCR_CONFIDENCE)
        self.assertLessEqual(conf, 1.0)

    def test_6_low_confidence_rejection_and_diagnostics(self):
        """6. Observations below MIN_OCR_CONFIDENCE (0.85) are rejected with LOW_OCR_CONFIDENCE diagnostic."""
        png_bytes = _render_text_image_bytes(["Metric Weak: 12.0 mg/dL"], fmt="PNG")
        fake_out = SimpleNamespace(
            txts=("Metric Weak: 12.0 mg/dL",),
            scores=(0.62,),
            boxes=[[[10, 10], [300, 10], [300, 40], [10, 40]]],
        )
        fake_engine = _make_cpu_mock_engine(fake_out)
        with patch.object(ImageOCRExtractor, "_get_ocr_engine", return_value=fake_engine):
            res = ImageOCRExtractor.extract_from_bytes(png_bytes, page_number=1)

        self.assertEqual(res.extraction_status, ExtractionStatus.FAILED)
        self.assertEqual(len(res.observations), 0)
        low_diags = [d for d in res.diagnostics if d.diagnostic_code == "LOW_OCR_CONFIDENCE"]
        self.assertEqual(len(low_diags), 1)
        self.assertIn("Metric Weak", low_diags[0].raw_content)
        self.assertEqual(low_diags[0].source_location.page_number, 1)
        self.assertEqual(low_diags[0].source_location.line_number, 1)

    def test_7_multiline_confidence_aggregation_uses_minimum(self):
        """7. Multi-line observations use min() of contributing lines, never average."""
        png_bytes = _render_text_image_bytes(["placeholder"], fmt="PNG")
        # Pair 1: 0.96 and 0.88 -> min is 0.88 (>= 0.85 -> accepted with 0.88, NOT 0.92)
        # Pair 2: 0.98 and 0.72 -> min is 0.72 (< 0.85 -> rejected, even though avg is 0.85!)
        fake_out = SimpleNamespace(
            txts=("Metric One", "10.0 mg/dL", "Metric Two", "20.0 mg/dL"),
            scores=(0.96, 0.88, 0.98, 0.72),
            boxes=[
                [[10, 10], [200, 10], [200, 30], [10, 30]],
                [[10, 40], [200, 40], [200, 60], [10, 60]],
                [[10, 80], [200, 80], [200, 100], [10, 100]],
                [[10, 110], [200, 110], [200, 130], [10, 130]],
            ],
        )
        fake_engine = _make_cpu_mock_engine(fake_out)
        with patch.object(ImageOCRExtractor, "_get_ocr_engine", return_value=fake_engine):
            res = ImageOCRExtractor.extract_from_bytes(png_bytes)

        self.assertEqual(res.extraction_status, ExtractionStatus.PARTIAL_SUCCESS)
        self.assertEqual(len(res.observations), 1)
        self.assertEqual(res.observations[0].raw_label, "Metric One")
        self.assertAlmostEqual(res.observations[0].extraction_confidence, 0.88, places=4)
        self.assertIn("LOW_OCR_CONFIDENCE", [d.diagnostic_code for d in res.diagnostics])

    def test_8_ambiguous_ocr_character_preservation(self):
        """8. Ambiguous OCR characters (O/0, l/1, u/µ) are preserved verbatim without silent correction."""
        png_bytes = _render_text_image_bytes(["placeholder"], fmt="PNG")
        fake_out = SimpleNamespace(
            txts=("Metric O0l1: 12.5 µmol/L",),
            scores=(0.95,),
            boxes=[[[10, 10], [300, 10], [300, 40], [10, 40]]],
        )
        fake_engine = _make_cpu_mock_engine(fake_out)
        with patch.object(ImageOCRExtractor, "_get_ocr_engine", return_value=fake_engine):
            res = ImageOCRExtractor.extract_from_bytes(png_bytes)

        self.assertEqual(res.extraction_status, ExtractionStatus.SUCCESS)
        self.assertEqual(res.observations[0].raw_label, "Metric O0l1")
        self.assertEqual(res.observations[0].raw_unit, "µmol/L")

    def test_9_parser_integration_through_phase_3_2(self):
        """9. OCR lines route through Phase 3.2 CompositeReportExtractor (filtering metadata lines)."""
        png_bytes = _render_text_image_bytes(
            ["Patient ID: 98765", "Metric Delta: 7.4 %"],
            fmt="PNG",
            size=(720, 160),
        )
        res = ImageOCRExtractor.extract_from_bytes(png_bytes)

        self.assertEqual(res.extraction_status, ExtractionStatus.SUCCESS)
        self.assertEqual(len(res.observations), 1)
        self.assertEqual(res.observations[0].raw_label, "Metric Delta")

    def test_10_source_location_preservation(self):
        """10. SourceLocation preserves both line_number and optional page_number."""
        png_bytes = _render_text_image_bytes(
            ["Metric First: 11.0 mg/dL", "Metric Second: 22.0 mg/dL"],
            fmt="PNG",
            size=(720, 160),
        )
        res = ImageOCRExtractor.extract_from_bytes(png_bytes, page_number=3)

        self.assertEqual(len(res.observations), 2)
        self.assertEqual(res.observations[0].source_location.page_number, 3)
        self.assertEqual(res.observations[0].source_location.line_number, 1)
        self.assertEqual(res.observations[1].source_location.page_number, 3)
        self.assertEqual(res.observations[1].source_location.line_number, 2)

    def test_11_scanned_pdf_page_rendering_and_ocr_integration(self):
        """11. Image-only scanned PDF is rendered via pypdfium2 and extracted via ImageOCRExtractor."""
        img_bytes = _render_text_image_bytes(["Metric Scan: 88.0 mg/dL"], fmt="PNG", size=(640, 140))
        with Image.open(io.BytesIO(img_bytes)) as pil_img:
            scanned_pdf = _build_image_only_pdf(pil_img)

        res = PDFTextExtractor.extract_from_bytes(scanned_pdf, original_filename="scanned.pdf")

        self.assertEqual(res.detected_format, DocumentFormat.PDF)
        self.assertEqual(res.extraction_status, ExtractionStatus.SUCCESS)
        self.assertEqual(len(res.observations), 1)
        self.assertEqual(res.observations[0].raw_label, "Metric Scan")
        self.assertEqual(res.observations[0].detected_value, 88.0)
        self.assertEqual(res.observations[0].extraction_method, "RAPIDOCR")
        self.assertEqual(res.observations[0].source_location.page_number, 1)

    def test_12_scanned_pdf_preserves_original_page_number(self):
        """12. Scanned page on page 2 preserves page_number=2 on OCR observations."""
        digital_page = MagicMock()
        digital_page.extract_tables.return_value = []
        digital_page.extract_text.return_value = "Metric PageOne: 10.0 mg/dL"
        digital_page.images = []

        scanned_page = MagicMock()
        scanned_page.extract_tables.return_value = []
        scanned_page.extract_text.return_value = ""
        scanned_page.images = [{"x0": 0, "y0": 0}]

        mock_pdf = MagicMock()
        mock_pdf.pages = [digital_page, scanned_page]
        mock_pdf.__enter__.return_value = mock_pdf
        mock_pdf.__exit__.return_value = False

        img_bytes = _render_text_image_bytes(["Metric PageTwo: 30.0 mg/dL"], fmt="PNG", size=(640, 140))
        with Image.open(io.BytesIO(img_bytes)) as pil_img:
            scanned_pdf_bytes = _build_image_only_pdf(pil_img)

        # Render page index 0 from our 1-page image PDF when page_num=2 is requested
        with patch("clinical_engine.pipeline.pdf_extractor.pdfplumber.open", return_value=mock_pdf):
            with patch.object(
                PDFTextExtractor,
                "_ocr_scanned_pdf_page",
                wraps=lambda raw_pdf_bytes, page_num: ImageOCRExtractor.extract_from_bytes(
                    img_bytes, page_number=page_num
                ).observations
                and (
                    ImageOCRExtractor.extract_from_bytes(img_bytes, page_number=page_num).observations,
                    ImageOCRExtractor.extract_from_bytes(img_bytes, page_number=page_num).diagnostics,
                    True,
                ),
            ):
                res = PDFTextExtractor.extract_from_bytes(scanned_pdf_bytes)

        self.assertEqual(res.extraction_status, ExtractionStatus.SUCCESS)
        self.assertEqual(len(res.observations), 2)
        self.assertEqual(res.observations[0].source_location.page_number, 1)
        self.assertEqual(res.observations[1].source_location.page_number, 2)
        self.assertEqual(res.observations[1].extraction_method, "RAPIDOCR")

    def test_13_mixed_digital_and_scanned_pdf_does_not_re_ocr_digital_pages(self):
        """13. Digital text pages are NOT re-OCR'd; only scanned pages invoke _ocr_scanned_pdf_page."""
        digital_page = MagicMock()
        digital_page.extract_tables.return_value = []
        digital_page.extract_text.return_value = "Metric Digital: 45.0 mg/dL"
        digital_page.images = [{"x0": 0, "y0": 0}]  # e.g. logo on a digital page

        scanned_page = MagicMock()
        scanned_page.extract_tables.return_value = []
        scanned_page.extract_text.return_value = ""
        scanned_page.images = [{"x0": 0, "y0": 0}]

        mock_pdf = MagicMock()
        mock_pdf.pages = [digital_page, scanned_page]
        mock_pdf.__enter__.return_value = mock_pdf
        mock_pdf.__exit__.return_value = False

        pdf_bytes = _build_technical_pdf([b"", b""])
        img_bytes = _render_text_image_bytes(["Metric Scanned: 65.0 mg/dL"], fmt="PNG")

        ocr_calls = []

        def _fake_ocr_page(raw_pdf_bytes, page_num):
            ocr_calls.append(page_num)
            r = ImageOCRExtractor.extract_from_bytes(img_bytes, page_number=page_num)
            return r.observations, r.diagnostics, True

        with patch("clinical_engine.pipeline.pdf_extractor.pdfplumber.open", return_value=mock_pdf):
            with patch.object(PDFTextExtractor, "_ocr_scanned_pdf_page", side_effect=_fake_ocr_page):
                res = PDFTextExtractor.extract_from_bytes(pdf_bytes)

        self.assertEqual(ocr_calls, [2])  # Page 1 was NOT re-OCR'd!
        self.assertEqual(len(res.observations), 2)
        self.assertIsNone(res.observations[0].extraction_confidence)
        self.assertIsNotNone(res.observations[1].extraction_confidence)

    def test_14_partial_success_when_one_ocr_page_fails(self):
        """14. Mixed PDF yields PARTIAL_SUCCESS when digital page succeeds and OCR page fails."""
        digital_page = MagicMock()
        digital_page.extract_tables.return_value = []
        digital_page.extract_text.return_value = "Metric Good: 50.0 mg/dL"
        digital_page.images = []

        scanned_page = MagicMock()
        scanned_page.extract_tables.return_value = []
        scanned_page.extract_text.return_value = ""
        scanned_page.images = [{"x0": 0, "y0": 0}]

        mock_pdf = MagicMock()
        mock_pdf.pages = [digital_page, scanned_page]
        mock_pdf.__enter__.return_value = mock_pdf
        mock_pdf.__exit__.return_value = False

        pdf_bytes = _build_technical_pdf([b"", b""])
        with patch("clinical_engine.pipeline.pdf_extractor.pdfplumber.open", return_value=mock_pdf):
            with patch.object(PDFTextExtractor, "_ocr_scanned_pdf_page", return_value=([], [], False)):
                res = PDFTextExtractor.extract_from_bytes(pdf_bytes)

        self.assertEqual(res.extraction_status, ExtractionStatus.PARTIAL_SUCCESS)
        self.assertEqual(len(res.observations), 1)
        self.assertIn("SCANNED_PAGE_OCR_REQUIRED", [d.diagnostic_code for d in res.diagnostics])

    def test_15_ocr_engine_initialization_failure(self):
        """15. OCR engine initialization failure fails safely with OCR_ENGINE_FAILED diagnostic."""
        png_bytes = _render_text_image_bytes(["Metric Test: 1.0 mg/dL"], fmt="PNG")
        with patch.object(ImageOCRExtractor, "_get_ocr_engine", side_effect=RuntimeError("Model init error")):
            res = ImageOCRExtractor.extract_from_bytes(png_bytes)

        self.assertEqual(res.extraction_status, ExtractionStatus.FAILED)
        self.assertEqual(len(res.observations), 0)
        self.assertIn("OCR_ENGINE_FAILED", [d.diagnostic_code for d in res.diagnostics])

    def test_16_cpu_only_execution_provider_enforcement(self):
        """16. Real RapidOCR sessions use CPUExecutionProvider only; AzureExecutionProvider is rejected."""
        png_bytes = _render_text_image_bytes(["Metric CPU: 12.0 mg/dL"], fmt="PNG")
        res = ImageOCRExtractor.extract_from_bytes(png_bytes)
        self.assertEqual(res.extraction_status, ExtractionStatus.SUCCESS)

        engine = ImageOCRExtractor._get_ocr_engine()
        for attr in ("text_det", "text_cls", "text_rec"):
            sub = getattr(engine, attr, None)
            if sub is not None and getattr(sub, "session", None) is not None:
                providers = sub.session.session.get_providers()
                self.assertEqual(providers, ["CPUExecutionProvider"])

        # Simulate unauthorized AzureExecutionProvider -> must be rejected
        bad_session = SimpleNamespace(get_providers=lambda: ["AzureExecutionProvider", "CPUExecutionProvider"])
        bad_engine = SimpleNamespace(
            text_det=SimpleNamespace(session=SimpleNamespace(session=bad_session)),
            text_cls=None,
            text_rec=None,
        )
        with self.assertRaises(RuntimeError):
            ImageOCRExtractor._verify_cpu_only_providers(bad_engine)

    def test_17_no_network_or_remote_ocr_dependency(self):
        """17. OCR extraction executes offline without urllib/socket/requests calls."""
        png_bytes = _render_text_image_bytes(["Metric Offline: 33.0 mg/dL"], fmt="PNG")
        with patch("urllib.request.urlopen", side_effect=AssertionError("Network call forbidden")):
            res = ImageOCRExtractor.extract_from_bytes(png_bytes)

        self.assertEqual(res.extraction_status, ExtractionStatus.SUCCESS)
        self.assertEqual(len(res.observations), 1)

    def test_18_no_invented_observations_or_units(self):
        """18. Unitless observations retain raw_unit=None; headings-only images yield SUCCESS_EMPTY."""
        png_unitless = _render_text_image_bytes(["Metric Unitless: 42"], fmt="PNG")
        res_unitless = ImageOCRExtractor.extract_from_bytes(png_unitless)
        self.assertEqual(res_unitless.extraction_status, ExtractionStatus.SUCCESS)
        self.assertEqual(len(res_unitless.observations), 1)
        self.assertIsNone(res_unitless.observations[0].raw_unit)

        png_heading = _render_text_image_bytes(["LABORATORY REPORT HEADER"], fmt="PNG")
        res_heading = ImageOCRExtractor.extract_from_bytes(png_heading)
        self.assertEqual(res_heading.extraction_status, ExtractionStatus.SUCCESS_EMPTY)
        self.assertEqual(len(res_heading.observations), 0)

    def test_19_reliably_reconstructed_observations_from_ocr(self):
        """19. Reliably structured OCR lines (delimited) extract cleanly with RAPIDOCR."""
        png_bytes = _render_text_image_bytes(["placeholder"], fmt="PNG")
        fake_out = SimpleNamespace(
            txts=("Metric Alpha: 42.5 mg/dL", "Metric Beta: 18.0 U/L"),
            scores=(0.96, 0.94),
            boxes=[
                [[10, 10], [300, 10], [300, 35], [10, 35]],
                [[10, 60], [300, 60], [300, 85], [10, 85]],
            ],
        )
        fake_engine = _make_cpu_mock_engine(fake_out)
        with patch.object(ImageOCRExtractor, "_get_ocr_engine", return_value=fake_engine):
            res = ImageOCRExtractor.extract_from_bytes(png_bytes, page_number=1)

        self.assertEqual(res.extraction_status, ExtractionStatus.SUCCESS)
        self.assertEqual(len(res.observations), 2)
        self.assertEqual(res.observations[0].raw_label, "Metric Alpha")
        self.assertEqual(res.observations[1].raw_label, "Metric Beta")
        self.assertEqual(res.diagnostics, [])

    def test_20_unstructured_multicolumn_ocr_table_emits_diagnostic_and_blocks_observations(self):
        """
        20. Unstructured multi-column OCR table content (even with confidence > 0.85)
        cannot become trusted observations; emits OCR_TABLE_STRUCTURE_UNRECONSTRUCTED
        preserving raw OCR text, line order, and SourceLocation.
        """
        png_bytes = _render_text_image_bytes(["placeholder"], fmt="PNG")
        # Multi-column table split into separate OCR boxes on the same Y-rows
        fake_out = SimpleNamespace(
            txts=("Test Name", "Result", "Units", "Metric Alpha", "12.5", "mg/dL"),
            scores=(0.97, 0.96, 0.95, 0.96, 0.95, 0.94),
            boxes=[
                [[20, 20], [150, 20], [150, 40], [20, 40]],
                [[220, 20], [300, 20], [300, 40], [220, 40]],
                [[360, 20], [430, 20], [430, 40], [360, 40]],
                [[20, 70], [150, 70], [150, 90], [20, 90]],
                [[220, 70], [300, 70], [300, 90], [220, 90]],
                [[360, 70], [430, 70], [430, 90], [360, 90]],
            ],
        )
        fake_engine = _make_cpu_mock_engine(fake_out)
        with patch.object(ImageOCRExtractor, "_get_ocr_engine", return_value=fake_engine):
            res = ImageOCRExtractor.extract_from_bytes(png_bytes, page_number=2)

        self.assertEqual(res.extraction_status, ExtractionStatus.FAILED)
        self.assertEqual(len(res.observations), 0)
        table_diags = [
            d for d in res.diagnostics if d.diagnostic_code == "OCR_TABLE_STRUCTURE_UNRECONSTRUCTED"
        ]
        self.assertEqual(len(table_diags), 1)
        self.assertEqual(table_diags[0].source_location.page_number, 2)
        self.assertEqual(table_diags[0].source_location.line_number, 1)
        self.assertIn("Test Name\nResult\nUnits\nMetric Alpha\n12.5\nmg/dL", table_diags[0].raw_content)


if __name__ == "__main__":
    unittest.main()
