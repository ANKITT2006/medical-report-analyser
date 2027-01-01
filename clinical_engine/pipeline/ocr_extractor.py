"""
Image OCR Extraction & Confidence-Gated Ingestion (Step 3.4.3).

Extracts text observations from PNG/JPEG images and rendered scanned PDF pages
using local offline RapidOCR (3.10.0) + ONNX Runtime (1.32.0) strictly constrained
to CPUExecutionProvider.
"""

import io
import warnings
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from rapidocr import RapidOCR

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
from clinical_engine.pipeline.parser import CompositeReportExtractor

# Provisional technical extraction-quality threshold (NOT a clinical threshold).
# Requires future calibration against representative real-world laboratory documents.
MIN_OCR_CONFIDENCE: float = 0.85

# Explicit CPU-only ONNX Runtime configuration for RapidOCR
CPU_ONLY_RAPIDOCR_PARAMS: Dict[str, Any] = {
    "EngineConfig.onnxruntime.use_dml": False,
    "EngineConfig.onnxruntime.use_cuda": False,
    "EngineConfig.onnxruntime.use_cann": False,
    "EngineConfig.onnxruntime.use_coreml": False,
}


class ImageOCRExtractor:
    """
    Deterministic, offline CPU-only OCR extractor for laboratory images and scanned PDF pages.

    Safety & clinical data-integrity rules:
    - Reuses DocumentFormatDetector (10 MB limit, 40M pixel limit, PNG/JPEG verification).
    - Uses Pillow for EXIF orientation correction and safe mode conversion (RGB/L/RGBA).
    - Enforces CPUExecutionProvider across all active ONNX Runtime sessions (no Azure/remote EP).
    - Preserves actual OCR confidence scores in [0.0, 1.0]; uses min() across multi-line observations.
    - Rejects observations below MIN_OCR_CONFIDENCE (0.85) with explicit LOW_OCR_CONFIDENCE diagnostics.
    - Never silently alters ambiguous characters (O/0, l/1, u/µ) or invents units/values.
    - Never logs or exposes raw image bytes or patient content in diagnostics/exceptions.
    """

    _cached_engine: Optional[RapidOCR] = None

    @classmethod
    def _get_ocr_engine(cls) -> RapidOCR:
        """Lazily initializes and caches the local CPU-only RapidOCR engine."""
        if cls._cached_engine is None:
            cls._cached_engine = RapidOCR(params=CPU_ONLY_RAPIDOCR_PARAMS)
        return cls._cached_engine

    @classmethod
    def _verify_cpu_only_providers(cls, engine: Any) -> None:
        """
        Verifies that every initialized ONNX Runtime session in RapidOCR uses
        CPUExecutionProvider exclusively (never AzureExecutionProvider or remote EPs).
        """
        for attr in ("text_det", "text_cls", "text_rec"):
            sub = getattr(engine, attr, None)
            if sub is None:
                continue
            session_wrapper = getattr(sub, "session", None)
            if session_wrapper is None:
                continue
            ort_session = getattr(session_wrapper, "session", None)
            if ort_session is None or not hasattr(ort_session, "get_providers"):
                continue
            providers = list(ort_session.get_providers())
            if providers != ["CPUExecutionProvider"]:
                raise RuntimeError(
                    f"Unauthorized ONNX Runtime execution provider(s) detected in {attr}: {providers}. "
                    f"Only ['CPUExecutionProvider'] is permitted."
                )

    @classmethod
    def extract_from_bytes(
        cls,
        image_bytes: bytes,
        original_filename: Optional[str] = None,
        declared_mime_type: Optional[str] = None,
        document_id: Optional[str] = None,
        min_confidence: float = MIN_OCR_CONFIDENCE,
        page_number: Optional[int] = None,
    ) -> ExtractionResult:
        """Convenience entry point wrapping raw image bytes into RawDocumentInput."""
        doc = RawDocumentInput(
            raw_content=image_bytes,
            original_filename=original_filename,
            declared_mime_type=declared_mime_type,
            document_id=document_id,
            input_source=InputSourceType.FILE_UPLOAD,
        )
        return cls.extract_result(
            doc_input=doc,
            min_confidence=min_confidence,
            page_number=page_number,
        )

    @classmethod
    def extract_result(
        cls,
        doc_input: RawDocumentInput,
        min_confidence: float = MIN_OCR_CONFIDENCE,
        page_number: Optional[int] = None,
    ) -> ExtractionResult:
        """Validates an image RawDocumentInput and runs confidence-gated local OCR."""
        # 1. Validate format, size (10 MB), and Pillow integrity via Phase 3.4.1 detector
        det = DocumentFormatDetector.detect(doc_input)
        diagnostics: List[ExtractionDiagnostic] = list(det.diagnostics)

        if not det.is_valid_for_ingestion or det.detected_format != DocumentFormat.IMAGE:
            if det.detected_format not in (DocumentFormat.IMAGE, DocumentFormat.UNSUPPORTED):
                diagnostics.append(ExtractionDiagnostic(
                    diagnostic_code="UNEXPECTED_DOCUMENT_FORMAT",
                    diagnostic_message=(
                        f"Expected IMAGE document, but detected format '{det.detected_format.value}'."
                    ),
                    severity="ERROR",
                    source_location=SourceLocation(page_number=page_number) if page_number else None,
                    raw_content=None,
                    strategy_name="RAPIDOCR",
                ))
            status = (
                ExtractionStatus.UNSUPPORTED
                if det.detected_format == DocumentFormat.UNSUPPORTED
                else ExtractionStatus.FAILED
            )
            return ExtractionResult(
                observations=[],
                diagnostics=diagnostics,
                extraction_status=status,
                detected_format=det.detected_format,
            )

        raw_bytes = bytes(doc_input.raw_content)

        # 2. Decode image with Pillow, apply EXIF orientation, and normalize mode safely
        prev_max_pixels = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS_LIMIT
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(raw_bytes)) as img:
                    img = ImageOps.exif_transpose(img)
                    rgb_img = cls._to_safe_rgb(img)
        except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            diagnostics.append(ExtractionDiagnostic(
                diagnostic_code="IMAGE_PIXEL_LIMIT_EXCEEDED",
                diagnostic_message=(
                    f"Image exceeds maximum allowed pixel limit ({MAX_IMAGE_PIXELS_LIMIT} pixels): "
                    f"{type(exc).__name__}."
                ),
                severity="ERROR",
                source_location=SourceLocation(page_number=page_number) if page_number else None,
                raw_content=None,
                strategy_name="RAPIDOCR",
            ))
            return ExtractionResult(
                observations=[],
                diagnostics=diagnostics,
                extraction_status=ExtractionStatus.FAILED,
                detected_format=DocumentFormat.IMAGE,
            )
        except (UnidentifiedImageError, SyntaxError, OSError, ValueError) as exc:
            diagnostics.append(ExtractionDiagnostic(
                diagnostic_code="MALFORMED_IMAGE",
                diagnostic_message=f"Failed to decode image for OCR: {type(exc).__name__}.",
                severity="ERROR",
                source_location=SourceLocation(page_number=page_number) if page_number else None,
                raw_content=None,
                strategy_name="RAPIDOCR",
            ))
            return ExtractionResult(
                observations=[],
                diagnostics=diagnostics,
                extraction_status=ExtractionStatus.FAILED,
                detected_format=DocumentFormat.IMAGE,
            )
        finally:
            Image.MAX_IMAGE_PIXELS = prev_max_pixels

        return cls.extract_from_pil_image(
            pil_image=rgb_img,
            min_confidence=min_confidence,
            page_number=page_number,
            initial_diagnostics=diagnostics,
            detected_format=DocumentFormat.IMAGE,
        )

    @classmethod
    def extract_from_pil_image(
        cls,
        pil_image: Image.Image,
        min_confidence: float = MIN_OCR_CONFIDENCE,
        page_number: Optional[int] = None,
        initial_diagnostics: Optional[List[ExtractionDiagnostic]] = None,
        detected_format: DocumentFormat = DocumentFormat.IMAGE,
    ) -> ExtractionResult:
        """
        Runs CPU-only RapidOCR on an already-decoded PIL Image (used for both
        standalone image uploads and rendered scanned PDF pages).
        """
        diagnostics: List[ExtractionDiagnostic] = list(initial_diagnostics or [])
        base_loc = SourceLocation(page_number=page_number) if page_number else None

        # Pixel limit check for rendered/in-memory PIL images
        w, h = pil_image.size
        if w * h > MAX_IMAGE_PIXELS_LIMIT:
            diagnostics.append(ExtractionDiagnostic(
                diagnostic_code="IMAGE_PIXEL_LIMIT_EXCEEDED",
                diagnostic_message=(
                    f"Image dimensions ({w}x{h} = {w * h} pixels) exceed limit of "
                    f"{MAX_IMAGE_PIXELS_LIMIT} pixels."
                ),
                severity="ERROR",
                source_location=base_loc,
                raw_content=None,
                strategy_name="RAPIDOCR",
            ))
            return ExtractionResult(
                observations=[],
                diagnostics=diagnostics,
                extraction_status=ExtractionStatus.FAILED,
                detected_format=detected_format,
            )

        rgb_img = cls._to_safe_rgb(pil_image)
        img_array = np.array(rgb_img)

        # 3. Initialize OCR engine & run inference
        try:
            engine = cls._get_ocr_engine()
            ocr_out = engine(img_array, use_cls=True)
            cls._verify_cpu_only_providers(engine)
        except Exception as exc:
            diagnostics.append(ExtractionDiagnostic(
                diagnostic_code="OCR_ENGINE_FAILED",
                diagnostic_message=f"Local CPU OCR execution failed: {type(exc).__name__}.",
                severity="ERROR",
                source_location=base_loc,
                raw_content=None,
                strategy_name="RAPIDOCR",
            ))
            return ExtractionResult(
                observations=[],
                diagnostics=diagnostics,
                extraction_status=ExtractionStatus.FAILED,
                detected_format=detected_format,
            )

        # 4. Extract ordered (text, confidence) lines and detect multi-column Y-band layout
        ordered_lines = cls._extract_ordered_lines(ocr_out)
        if not ordered_lines:
            diagnostics.append(ExtractionDiagnostic(
                diagnostic_code="OCR_NO_TEXT_DETECTED",
                diagnostic_message="OCR completed with zero recognized text lines.",
                severity="INFO",
                source_location=base_loc,
                raw_content=None,
                strategy_name="RAPIDOCR",
            ))
            return ExtractionResult(
                observations=[],
                diagnostics=diagnostics,
                extraction_status=ExtractionStatus.SUCCESS_EMPTY,
                detected_format=detected_format,
            )

        # Map 1-based line number -> (raw_text, confidence_or_none)
        line_conf_map: Dict[int, Optional[float]] = {}
        line_text_map: Dict[int, str] = {}
        raw_text_lines: List[str] = []
        for idx, (txt, score) in enumerate(ordered_lines, start=1):
            raw_text_lines.append(txt)
            line_text_map[idx] = txt
            line_conf_map[idx] = cls._normalize_confidence(score)

        joined_text = "\n".join(raw_text_lines)

        # 5. Route preserved OCR lines through Phase 3.2 CompositeReportExtractor
        parsed_res = CompositeReportExtractor.extract_result(
            joined_text,
            document_format=DocumentFormat.PLAIN_TEXT,
        )

        # 5b. Check for unreconstructed multi-column OCR table structure
        table_header_line = cls._detect_unreconstructed_table_line(ocr_out, raw_text_lines, parsed_res.observations)
        if table_header_line is not None:
            # Never allow uncertain/unreconstructed table cells (e.g. via MULTILINE_PAIR)
            # to become trusted numeric observations even if OCR confidence >= 0.85.
            safe_observations = [
                obs for obs in parsed_res.observations
                if obs.extraction_method not in ("MULTILINE_PAIR",)
            ]
            table_loc = SourceLocation(page_number=page_number, line_number=table_header_line)
            diagnostics.append(ExtractionDiagnostic(
                diagnostic_code="OCR_TABLE_STRUCTURE_UNRECONSTRUCTED",
                diagnostic_message=(
                    "OCR output contains multi-column table cues whose original column "
                    "relationships cannot be reliably reconstructed; uncertain table content "
                    "rejected without inventing rows, columns, values, or units."
                ),
                severity="ERROR",
                source_location=table_loc,
                raw_content=joined_text,
                strategy_name="RAPIDOCR",
            ))
            candidate_observations = safe_observations
        else:
            candidate_observations = parsed_res.observations

        # Carry over Phase 3.2 diagnostics with page_number attached
        for diag in parsed_res.diagnostics:
            cls._attach_page(diag, page_number)
            diagnostics.append(diag)

        # 6. Apply strict confidence gating per observation
        accepted_observations: List[RawObservation] = []
        for obs in candidate_observations:
            # Determine contributing lines BEFORE overwriting extraction_method to 'RAPIDOCR'
            contributing_lines = cls._contributing_line_numbers(obs, len(ordered_lines))
            obs.extraction_method = "RAPIDOCR"
            cls._attach_page(obs, page_number)
            line_scores = [line_conf_map.get(ln) for ln in contributing_lines]

            # If any contributing line lacks a valid confidence score, cannot trust observation
            if not line_scores or any(s is None for s in line_scores):
                min_score = None
            else:
                min_score = min(s for s in line_scores if s is not None)

            obs.extraction_confidence = min_score

            if min_score is None or min_score < min_confidence:
                # Never emit low-confidence or unmapped observations as trusted parsed observations
                raw_snippet = " | ".join(
                    line_text_map[ln] for ln in contributing_lines if ln in line_text_map
                )
                conf_repr = f"{min_score:.4f}" if min_score is not None else "None"
                diagnostics.append(ExtractionDiagnostic(
                    diagnostic_code="LOW_OCR_CONFIDENCE",
                    diagnostic_message=(
                        f"OCR observation '{obs.raw_label}' rejected by confidence gate "
                        f"(min line confidence {conf_repr} < {min_confidence:.2f})."
                    ),
                    severity="ERROR",
                    source_location=obs.source_location,
                    raw_content=raw_snippet or f"{obs.raw_label}: {obs.raw_value_text}",
                    strategy_name="RAPIDOCR",
                ))
                continue

            accepted_observations.append(obs)

        # 7. Determine final ExtractionStatus per ExtractionResult invariants
        has_error = any(d.severity == "ERROR" for d in diagnostics)
        if accepted_observations and diagnostics:
            final_status = ExtractionStatus.PARTIAL_SUCCESS
        elif accepted_observations:
            final_status = ExtractionStatus.SUCCESS
        elif has_error:
            final_status = ExtractionStatus.FAILED
        else:
            # Lines were recognized (e.g. only headings/footers), but zero observations extracted
            final_status = ExtractionStatus.SUCCESS_EMPTY

        return ExtractionResult(
            observations=accepted_observations,
            diagnostics=diagnostics,
            extraction_status=final_status,
            detected_format=detected_format,
            extracted_patient_context=parsed_res.extracted_patient_context,
        )

    @staticmethod
    def _to_safe_rgb(img: Image.Image) -> Image.Image:
        """Converts RGB, L, RGBA, LA, CMYK, P, etc. safely to RGB."""
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            return bg
        if img.mode != "RGB":
            return img.convert("RGB")
        return img

    @staticmethod
    def _normalize_confidence(score: Any) -> Optional[float]:
        """Validates OCR confidence in [0.0, 1.0]; returns None if absent or invalid."""
        if score is None:
            return None
        try:
            val = float(score)
        except (TypeError, ValueError):
            return None
        if val < 0.0 or val > 1.0:
            return None
        return val

    @staticmethod
    def _extract_ordered_lines(ocr_out: Any) -> List[Tuple[str, Any]]:
        """
        Extracts (text, score) pairs from RapidOCR output in natural top-to-bottom,
        left-to-right reading order using bounding box coordinates when present.
        """
        if ocr_out is None:
            return []

        txts = getattr(ocr_out, "txts", None)
        scores = getattr(ocr_out, "scores", None)
        boxes = getattr(ocr_out, "boxes", None)

        if txts is None:
            # Handle tuple/list style fallback if mocked
            if isinstance(ocr_out, (list, tuple)) and ocr_out and isinstance(ocr_out[0], (list, tuple)):
                items = []
                for entry in ocr_out:
                    if len(entry) >= 3:
                        items.append((entry[0], str(entry[1]), entry[2]))
                if items:
                    items.sort(key=lambda it: (min(p[1] for p in it[0]), min(p[0] for p in it[0])) if it[0] is not None else (0, 0))
                    return [(t, s) for _, t, s in items if t.strip()]
            return []

        txts_list = list(txts)
        scores_list = list(scores) if scores is not None else [None] * len(txts_list)
        if len(scores_list) < len(txts_list):
            scores_list.extend([None] * (len(txts_list) - len(scores_list)))

        if boxes is not None and len(boxes) == len(txts_list):
            indexed: List[Tuple[float, float, int, str, Any]] = []
            for idx, (box, txt, sc) in enumerate(zip(boxes, txts_list, scores_list)):
                if not str(txt).strip():
                    continue
                try:
                    ys = [float(pt[1]) for pt in box]
                    xs = [float(pt[0]) for pt in box]
                    y_top = min(ys)
                    x_left = min(xs)
                except Exception:
                    y_top, x_left = float(idx), 0.0
                indexed.append((y_top, x_left, idx, str(txt), sc))
            indexed.sort(key=lambda item: (round(item[0] / 10.0), item[1], item[2]))
            return [(t, s) for _, _, _, t, s in indexed]

        return [(str(t), s) for t, s in zip(txts_list, scores_list) if str(t).strip()]

    @staticmethod
    def _contributing_line_numbers(obs: RawObservation, total_lines: int) -> List[int]:
        """Determines which 1-based OCR source lines contributed to an observation."""
        loc = obs.source_location
        if loc is None or loc.line_number is None:
            return []
        ln = loc.line_number
        if ln < 1 or ln > total_lines:
            return []
        # MultilinePairStrategy emits line_number = label line, consuming label (ln) + value (ln + 1)
        if obs.extraction_method == "MULTILINE_PAIR" and ln + 1 <= total_lines:
            return [ln, ln + 1]
        return [ln]

    @staticmethod
    def _detect_unreconstructed_table_line(
        ocr_out: Any,
        raw_text_lines: List[str],
        parsed_observations: List[RawObservation],
    ) -> Optional[int]:
        """
        Detects when OCR text exhibits multi-column table cues (table header keywords
        or multi-box horizontal Y-rows) whose column relationships could not be
        reliably reconstructed by ColumnarTableStrategy / CSVTableStrategy / DelimitedTextStrategy.
        Returns the 1-based starting line number if unreconstructed, else None.
        """
        # If structured table or delimited extraction succeeded cleanly, no table failure
        structured_methods = {"COLUMNAR_TABLE", "CSV_TABLE", "REGEX_DELIMITED"}
        if any(obs.extraction_method in structured_methods for obs in parsed_observations):
            return None

        test_header_cues = {"test", "test name", "biomarker", "analyte", "parameter", "investigation"}
        col_header_cues = {"result", "value", "results", "unit", "units", "reference", "ref range", "normal range", "flag"}

        first_header_line: Optional[int] = None
        saw_test_cue = False
        saw_col_cue = False

        for idx, line in enumerate(raw_text_lines, start=1):
            low = line.strip().lower()
            if any(cue in low for cue in test_header_cues):
                saw_test_cue = True
                if first_header_line is None:
                    first_header_line = idx
            if any(cue in low for cue in col_header_cues):
                saw_col_cue = True
                if first_header_line is None:
                    first_header_line = idx

        if saw_test_cue and saw_col_cue:
            return first_header_line or 1

        # Also check if RapidOCR bounding boxes show >= 2 multi-box horizontal rows
        boxes = getattr(ocr_out, "boxes", None)
        if boxes is not None and len(boxes) >= 4:
            y_buckets: Dict[int, int] = {}
            for box in boxes:
                try:
                    y_top = min(float(pt[1]) for pt in box)
                    bucket = round(y_top / 10.0)
                    y_buckets[bucket] = y_buckets.get(bucket, 0) + 1
                except Exception:
                    continue
            multi_col_rows = sum(1 for cnt in y_buckets.values() if cnt >= 2)
            if multi_col_rows >= 2:
                return 1

        return None

    @staticmethod
    def _attach_page(obj: Any, page_number: Optional[int]) -> None:
        if page_number is None:
            return
        if obj.source_location is None:
            obj.source_location = SourceLocation(page_number=page_number)
        else:
            obj.source_location.page_number = page_number
