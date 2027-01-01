"""
PDF Text Extraction & Page-Level Source Tracking (Step 3.4.2).

Extracts digital PDF text and structured tables page-by-page using pdfplumber,
preserves 1-based SourceLocation.page_number, routes extracted content through
Phase 3.2 CompositeReportExtractor, prevents text/table duplicates per page,
and emits explicit diagnostics for scanned/encrypted/corrupted/oversized PDFs.
"""

import io
import math
from contextvars import ContextVar
from typing import Any, Dict, List, Optional, Set, Tuple

import pdfplumber
import pypdfium2 as pdfium
from pdfminer.pdfdocument import PDFEncryptionError, PDFPasswordIncorrect
from pdfminer.pdfparser import PDFSyntaxError

from clinical_engine.domain.schemas import (
    DocumentFormat,
    ExtractionDiagnostic,
    ExtractionResult,
    ExtractionStatus,
    InputSourceType,
    RawDocumentInput,
    RawObservation,
    SourceLocation,
)
from clinical_engine.pipeline.document_detector import (
    DocumentFormatDetector,
    MAX_IMAGE_PIXELS_LIMIT,
)
from clinical_engine.pipeline.ocr_extractor import ImageOCRExtractor, MIN_OCR_CONFIDENCE
from clinical_engine.pipeline.parser import CompositeReportExtractor, extract_patient_demographics

_OCR_CONTEXT_COLLECTOR: ContextVar[Optional[List[Dict[str, Any]]]] = ContextVar(
    "_OCR_CONTEXT_COLLECTOR", default=None
)

# Maximum PDF page limit enforced without silent truncation
MAX_PDF_PAGES: int = 50

# Minimum non-whitespace characters on an image-containing page before flagging OCR required
MIN_TEXT_CHARS_FOR_NON_SCANNED: int = 20

# Default rendering scale for scanned PDF pages (~144 DPI at 72pt base), memory-bounded
SCANNED_PAGE_RENDER_SCALE: float = 2.0


class PDFTextExtractor:
    """
    Deterministic digital PDF text and table extractor.

    Safety & clinical data-integrity rules:
    - Accepts validated PDF bytes via RawDocumentInput (verified with DocumentFormatDetector).
    - Uses pdfplumber.open() with an in-memory io.BytesIO stream.
    - Preserves 1-based page_number, line_number, and row_number in SourceLocation.
    - Never assigns artificial extraction_confidence to digital PDF text (remains None).
    - Never infers missing units or fabricates missing cells/values.
    - Never exposes raw PDF bytes or patient content in exception messages.
    - Flags image-only/scanned pages with SCANNED_PAGE_OCR_REQUIRED (never silent SUCCESS_EMPTY).
    - Rejects PDFs exceeding MAX_PDF_PAGES (50) with an explicit diagnostic.
    """

    @classmethod
    def extract_from_bytes(
        cls,
        pdf_bytes: bytes,
        original_filename: Optional[str] = None,
        declared_mime_type: Optional[str] = None,
    ) -> ExtractionResult:
        """Convenience entry point wrapping raw bytes into RawDocumentInput."""
        doc = RawDocumentInput(
            raw_content=pdf_bytes,
            original_filename=original_filename,
            declared_mime_type=declared_mime_type,
            input_source=InputSourceType.FILE_UPLOAD,
        )
        return cls.extract_result(doc)

    @classmethod
    def extract_result(cls, doc_input: RawDocumentInput) -> ExtractionResult:
        """Extracts observations and diagnostics from a PDF RawDocumentInput."""
        # 1. Validate format and size via Phase 3.4.1 DocumentFormatDetector
        det = DocumentFormatDetector.detect(doc_input)
        carried_diagnostics = [
            d for d in det.diagnostics
            if d.diagnostic_code != "PDF_CANDIDATE_NOT_STRUCTURALLY_VALIDATED"
        ]

        if not det.is_valid_for_ingestion or det.detected_format != DocumentFormat.PDF:
            if det.detected_format not in (DocumentFormat.PDF, DocumentFormat.UNSUPPORTED):
                carried_diagnostics.append(ExtractionDiagnostic(
                    diagnostic_code="UNEXPECTED_DOCUMENT_FORMAT",
                    diagnostic_message=(
                        f"Expected PDF document, but detected format '{det.detected_format.value}'."
                    ),
                    severity="ERROR",
                    raw_content=None,
                    strategy_name="PDF_TEXT_EXTRACTOR",
                ))
            status = (
                ExtractionStatus.UNSUPPORTED
                if det.detected_format == DocumentFormat.UNSUPPORTED
                else ExtractionStatus.FAILED
            )
            return ExtractionResult(
                observations=[],
                diagnostics=carried_diagnostics,
                extraction_status=status,
                detected_format=det.detected_format,
            )

        raw_bytes = (
            doc_input.raw_content.encode("utf-8")
            if isinstance(doc_input.raw_content, str)
            else bytes(doc_input.raw_content)
        )

        # 2. Open PDF via pdfplumber with explicit encrypted/corrupted handling
        try:
            with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
                total_pages = len(pdf.pages)

                if total_pages == 0:
                    carried_diagnostics.append(ExtractionDiagnostic(
                        diagnostic_code="EMPTY_PDF",
                        diagnostic_message="PDF document contains 0 pages.",
                        severity="ERROR",
                        raw_content=None,
                        strategy_name="PDF_TEXT_EXTRACTOR",
                    ))
                    return ExtractionResult(
                        observations=[],
                        diagnostics=carried_diagnostics,
                        extraction_status=ExtractionStatus.FAILED,
                        detected_format=DocumentFormat.PDF,
                    )

                if total_pages > MAX_PDF_PAGES:
                    carried_diagnostics.append(ExtractionDiagnostic(
                        diagnostic_code="PDF_PAGE_LIMIT_EXCEEDED",
                        diagnostic_message=(
                            f"PDF page count ({total_pages}) exceeds maximum allowed limit "
                            f"of {MAX_PDF_PAGES} pages. Document rejected without truncation."
                        ),
                        severity="ERROR",
                        raw_content=None,
                        strategy_name="PDF_TEXT_EXTRACTOR",
                    ))
                    return ExtractionResult(
                        observations=[],
                        diagnostics=carried_diagnostics,
                        extraction_status=ExtractionStatus.FAILED,
                        detected_format=DocumentFormat.PDF,
                    )

                all_observations: List[RawObservation] = []
                all_diagnostics: List[ExtractionDiagnostic] = list(carried_diagnostics)
                all_page_texts: List[str] = []
                ocr_contexts: List[Dict[str, Any]] = []
                scanned_pages_detected = 0
                failed_pages = 0

                collector_token = _OCR_CONTEXT_COLLECTOR.set(ocr_contexts)
                try:
                    for page_num, page in enumerate(pdf.pages, start=1):
                        try:
                            page_obs, page_diags, is_scanned_failed = cls._extract_single_page(
                                page=page,
                                page_num=page_num,
                                raw_pdf_bytes=raw_bytes,
                            )
                            raw_p_txt = (page.extract_text(layout=True) or page.extract_text() or "")
                            if isinstance(raw_p_txt, str) and raw_p_txt.strip():
                                all_page_texts.append(raw_p_txt)
                            all_observations.extend(page_obs)
                            all_diagnostics.extend(page_diags)
                            if is_scanned_failed:
                                scanned_pages_detected += 1
                        except Exception as exc:
                            failed_pages += 1
                            all_diagnostics.append(ExtractionDiagnostic(
                                diagnostic_code="PDF_PAGE_EXTRACTION_FAILED",
                                diagnostic_message=(
                                    f"Failed to extract content from PDF page {page_num}: {type(exc).__name__}."
                                ),
                                severity="ERROR",
                                source_location=SourceLocation(page_number=page_num),
                                raw_content=None,
                                strategy_name="PDF_TEXT_EXTRACTOR",
                            ))
                finally:
                    _OCR_CONTEXT_COLLECTOR.reset(collector_token)

        except (PDFPasswordIncorrect, PDFEncryptionError):
            carried_diagnostics.append(ExtractionDiagnostic(
                diagnostic_code="ENCRYPTED_PDF",
                diagnostic_message="PDF document is encrypted or password-protected and cannot be read.",
                severity="ERROR",
                raw_content=None,
                strategy_name="PDF_TEXT_EXTRACTOR",
            ))
            return ExtractionResult(
                observations=[],
                diagnostics=carried_diagnostics,
                extraction_status=ExtractionStatus.FAILED,
                detected_format=DocumentFormat.PDF,
            )
        except (PDFSyntaxError, OSError, ValueError, TypeError) as exc:
            carried_diagnostics.append(ExtractionDiagnostic(
                diagnostic_code="CORRUPTED_PDF",
                diagnostic_message=f"Malformed or corrupted PDF structure: {type(exc).__name__}.",
                severity="ERROR",
                raw_content=None,
                strategy_name="PDF_TEXT_EXTRACTOR",
            ))
            return ExtractionResult(
                observations=[],
                diagnostics=carried_diagnostics,
                extraction_status=ExtractionStatus.FAILED,
                detected_format=DocumentFormat.PDF,
            )
        except Exception as exc:
            carried_diagnostics.append(ExtractionDiagnostic(
                diagnostic_code="CORRUPTED_PDF",
                diagnostic_message=f"Unexpected PDF parsing failure: {type(exc).__name__}.",
                severity="ERROR",
                raw_content=None,
                strategy_name="PDF_TEXT_EXTRACTOR",
            ))
            return ExtractionResult(
                observations=[],
                diagnostics=carried_diagnostics,
                extraction_status=ExtractionStatus.FAILED,
                detected_format=DocumentFormat.PDF,
            )

        # 3. Determine final ExtractionStatus per ExtractionResult invariants
        has_error_diag = any(d.severity == "ERROR" for d in all_diagnostics)

        if all_observations and (all_diagnostics and (has_error_diag or scanned_pages_detected > 0 or failed_pages > 0)):
            final_status = ExtractionStatus.PARTIAL_SUCCESS
        elif all_observations and all_diagnostics:
            # Non-error diagnostics (e.g. WARNING) with valid observations -> PARTIAL_SUCCESS or SUCCESS
            final_status = ExtractionStatus.PARTIAL_SUCCESS
        elif all_observations:
            final_status = ExtractionStatus.SUCCESS
        elif has_error_diag or scanned_pages_detected > 0 or failed_pages > 0:
            final_status = ExtractionStatus.FAILED
        else:
            all_diagnostics.append(ExtractionDiagnostic(
                diagnostic_code="PDF_NO_EXTRACTABLE_TEXT",
                diagnostic_message="PDF contains no extractable text or structured observations.",
                severity="INFO",
                raw_content=None,
                strategy_name="PDF_TEXT_EXTRACTOR",
            ))
            final_status = ExtractionStatus.SUCCESS_EMPTY

        merged_ctx = extract_patient_demographics("\n".join(all_page_texts)) if all_page_texts else None
        for o_ctx in ocr_contexts:
            if not o_ctx:
                continue
            if merged_ctx is None:
                merged_ctx = dict(o_ctx)
            else:
                if merged_ctx.get("age_years") is None and o_ctx.get("age_years") is not None:
                    merged_ctx["age_years"] = o_ctx["age_years"]
                    merged_ctx["age_source_location"] = o_ctx.get("age_source_location")
                if merged_ctx.get("biological_sex") is None and o_ctx.get("biological_sex") is not None:
                    merged_ctx["biological_sex"] = o_ctx["biological_sex"]
                    merged_ctx["raw_sex_field"] = o_ctx.get("raw_sex_field")
                    merged_ctx["raw_sex_value"] = o_ctx.get("raw_sex_value")
                    merged_ctx["sex_source_location"] = o_ctx.get("sex_source_location")
                if not merged_ctx.get("sex_ambiguous") and o_ctx.get("sex_ambiguous"):
                    merged_ctx["sex_ambiguous"] = True
                    merged_ctx["sex_ambiguity_reason"] = o_ctx.get("sex_ambiguity_reason")
                    merged_ctx["raw_sex_field"] = o_ctx.get("raw_sex_field")
                    merged_ctx["raw_sex_value"] = o_ctx.get("raw_sex_value")
                    merged_ctx["sex_source_location"] = o_ctx.get("sex_source_location")

        return ExtractionResult(
            observations=all_observations,
            diagnostics=all_diagnostics,
            extraction_status=final_status,
            detected_format=DocumentFormat.PDF,
            extracted_patient_context=merged_ctx,
        )

    @classmethod
    def _extract_single_page(
        cls,
        page: Any,
        page_num: int,
        raw_pdf_bytes: Optional[bytes] = None,
    ) -> Tuple[List[RawObservation], List[ExtractionDiagnostic], bool]:
        """
        Extracts observations and diagnostics from one pdfplumber page.
        Runs table extraction first, then layout-preserving text extraction,
        preventing duplicate observations on the same page.
        If a page is scanned/image-only, renders that page via pypdfium2 and
        routes it through ImageOCRExtractor.
        """
        page_obs: List[RawObservation] = []
        page_diags: List[ExtractionDiagnostic] = []
        seen_signatures: Set[Tuple[str, str, str]] = set()

        # 1. Structured table extraction via pdfplumber
        tables = page.extract_tables() or []
        for table in tables:
            tsv_lines: List[str] = []
            for row in table or []:
                if not row:
                    continue
                cleaned_cells = [
                    (cell or "").replace("\r", " ").replace("\n", " ").strip()
                    for cell in row
                ]
                if any(cleaned_cells):
                    tsv_lines.append("\t".join(cleaned_cells))

            if not tsv_lines:
                continue

            tsv_payload = "\n".join(tsv_lines)
            table_res = CompositeReportExtractor.extract_result(
                tsv_payload,
                document_format=DocumentFormat.TSV,
            )
            for obs in table_res.observations:
                cls._attach_page_location_to_observation(obs, page_num)
                sig = cls._observation_signature(obs)
                if sig not in seen_signatures:
                    seen_signatures.add(sig)
                    page_obs.append(obs)
            for diag in table_res.diagnostics:
                # Ignore missing-header diagnostics from non-lab bordered boxes (e.g. patient/clinic metadata tables)
                if (
                    not table_res.observations
                    and diag.diagnostic_code in ("MISSING_BIOMARKER_HEADER", "MISSING_RESULT_COLUMN")
                ):
                    continue
                cls._attach_page_location_to_diagnostic(diag, page_num)
                page_diags.append(diag)

        # 2. Layout-preserving text extraction
        page_text = page.extract_text(layout=True) or ""
        non_ws_chars = len("".join(page_text.split()))
        has_images = bool(getattr(page, "images", None))

        # Check for scanned / image-only page -> render and OCR only this page
        if non_ws_chars < MIN_TEXT_CHARS_FOR_NON_SCANNED and has_images and not page_obs:
            if raw_pdf_bytes is not None:
                ocr_obs, ocr_diags, ocr_succeeded = cls._ocr_scanned_pdf_page(
                    raw_pdf_bytes=raw_pdf_bytes,
                    page_num=page_num,
                )
                page_obs.extend(ocr_obs)
                page_diags.extend(ocr_diags)
                if ocr_succeeded:
                    return page_obs, page_diags, False

            page_diags.append(ExtractionDiagnostic(
                diagnostic_code="SCANNED_PAGE_OCR_REQUIRED",
                diagnostic_message=(
                    f"Page {page_num} contains embedded image(s) with insufficient extractable "
                    f"digital text ({non_ws_chars} non-whitespace characters) and OCR produced no valid observations."
                ),
                severity="ERROR",
                source_location=SourceLocation(page_number=page_num),
                raw_content=None,
                strategy_name="PDF_TEXT_EXTRACTOR",
            ))
            return page_obs, page_diags, True

        if page_text.strip():
            text_res = CompositeReportExtractor.extract_result(
                page_text,
                document_format=DocumentFormat.PLAIN_TEXT,
            )
            for obs in text_res.observations:
                cls._attach_page_location_to_observation(obs, page_num)
                sig = cls._observation_signature(obs)
                if sig not in seen_signatures:
                    seen_signatures.add(sig)
                    page_obs.append(obs)
            for diag in text_res.diagnostics:
                cls._attach_page_location_to_diagnostic(diag, page_num)
                page_diags.append(diag)

        return page_obs, page_diags, False

    @classmethod
    def _ocr_scanned_pdf_page(
        cls,
        raw_pdf_bytes: bytes,
        page_num: int,
    ) -> Tuple[List[RawObservation], List[ExtractionDiagnostic], bool]:
        """
        Renders a single scanned PDF page via pypdfium2 within memory/pixel bounds
        and runs ImageOCRExtractor on the rendered image.
        """
        pdf_doc = None
        pdf_page = None
        bitmap = None
        try:
            pdf_doc = pdfium.PdfDocument(raw_pdf_bytes)
            pdf_page = pdf_doc[page_num - 1]
            page_w, page_h = pdf_page.get_size()
            scale = SCANNED_PAGE_RENDER_SCALE
            if page_w > 0 and page_h > 0:
                est_pixels = (page_w * scale) * (page_h * scale)
                if est_pixels > MAX_IMAGE_PIXELS_LIMIT:
                    scale = max(0.5, math.sqrt(MAX_IMAGE_PIXELS_LIMIT / (page_w * page_h)) * 0.95)

            bitmap = pdf_page.render(scale=scale)
            pil_img = bitmap.to_pil()
            ocr_res = ImageOCRExtractor.extract_from_pil_image(
                pil_image=pil_img,
                min_confidence=MIN_OCR_CONFIDENCE,
                page_number=page_num,
                detected_format=DocumentFormat.PDF,
            )
            collector = _OCR_CONTEXT_COLLECTOR.get()
            if collector is not None and ocr_res.extracted_patient_context:
                collector.append(ocr_res.extracted_patient_context)
            return ocr_res.observations, ocr_res.diagnostics, bool(ocr_res.observations)
        except Exception as exc:
            diag = ExtractionDiagnostic(
                diagnostic_code="SCANNED_PAGE_OCR_FAILED",
                diagnostic_message=f"Failed to render or OCR PDF page {page_num}: {type(exc).__name__}.",
                severity="ERROR",
                source_location=SourceLocation(page_number=page_num),
                raw_content=None,
                strategy_name="PDF_TEXT_EXTRACTOR",
            )
            return [], [diag], False
        finally:
            if bitmap is not None and hasattr(bitmap, "close"):
                try:
                    bitmap.close()
                except Exception:
                    pass
            if pdf_page is not None and hasattr(pdf_page, "close"):
                try:
                    pdf_page.close()
                except Exception:
                    pass
            if pdf_doc is not None and hasattr(pdf_doc, "close"):
                try:
                    pdf_doc.close()
                except Exception:
                    pass

    @staticmethod
    def _observation_signature(obs: RawObservation) -> Tuple[str, str, str]:
        """Deterministic per-page deduplication key preserving exact case-sensitive raw_unit."""
        return (
            obs.raw_label.strip().lower(),
            obs.raw_value_text.strip(),
            (obs.raw_unit or "").strip(),
        )

    @staticmethod
    def _attach_page_location_to_observation(obs: RawObservation, page_num: int) -> None:
        obs.extraction_confidence = None  # Never assign artificial confidence to digital PDF text
        if obs.source_location is None:
            obs.source_location = SourceLocation(page_number=page_num)
        else:
            obs.source_location.page_number = page_num

    @staticmethod
    def _attach_page_location_to_diagnostic(diag: ExtractionDiagnostic, page_num: int) -> None:
        if diag.source_location is None:
            diag.source_location = SourceLocation(page_number=page_num)
        else:
            diag.source_location.page_number = page_num
