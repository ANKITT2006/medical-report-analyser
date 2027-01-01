"""
MediPulse AI — Decoupled Clinical Report Analyzer Backend Service.
REST API service backed by SQLClinicalRepository, Phase 3 Ingestion/Normalization
(DocumentFormatDetector -> Extractors -> ObservationNormalizer), and Phase 2 DiagnosticEngine.
Zero in-memory hardcoded ranges or static medical recommendations.
"""

import json
import os
import sys
from email.parser import BytesParser
from email.policy import default as email_default_policy
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Dict, List, Optional, Tuple

# Add project root directory to python path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from clinical_engine.domain.schemas import (
    DocumentFormat,
    DocumentProcessingStatus,
    ExtractionDiagnostic,
    ExtractionResult,
    ExtractionStatus,
    IngestionStatus,
    InputSourceType,
    NormalizedObservation,
    RawDocumentInput,
)
from clinical_engine.pipeline.document_detector import (
    DocumentFormatDetector,
    MAX_DOCUMENT_BYTES,
)
from clinical_engine.pipeline.engine import DiagnosticEngine
from clinical_engine.pipeline.normalizer import ObservationNormalizer
from clinical_engine.pipeline.ocr_extractor import ImageOCRExtractor
from clinical_engine.pipeline.parser import CompositeReportExtractor
from clinical_engine.pipeline.pdf_extractor import PDFTextExtractor
from clinical_engine.storage.repository import SQLClinicalRepository

PORT = 5000
DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "clinical_knowledge.db"))

# Allow small multipart form-field overhead on top of 10 MB file cap
MAX_MULTIPART_BODY_BYTES = MAX_DOCUMENT_BYTES + (256 * 1024)

# Allowed patient-context form fields in /analyze-document
_ALLOWED_CONTEXT_FIELDS = {
    "gender",
    "age",
    "age_years",
    "pregnancy_status",
    "is_pregnant",
    "gestational_age_weeks",
    "gestational_trimester",
    "institutional_context",
    "inflammation_status",
    "menstrual_status",
    "health_status",
}

MIN_SUPPORTED_AGE_YEARS = 18.0
MAX_SUPPORTED_AGE_YEARS = 120.0

# Ensure database exists and is seeded
repository = SQLClinicalRepository(db_path=DB_PATH)
if len(repository.list_all_metrics()) == 0:
    seed_json = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "data", "canonical_clinical_dataset.json"))
    if os.path.exists(seed_json):
        repository.bulk_load_dataset(seed_json)

engine = DiagnosticEngine(repository=repository)
normalizer = ObservationNormalizer(repository=repository)


def parse_and_validate_age(raw_age: Any) -> Tuple[Optional[float], Optional[Tuple[int, str, str]]]:
    """
    Validates patient age in years against the supported adult contract (18-120).
    - None or empty string -> (None, None) (missing age, never silently defaulted)
    - Non-numeric / boolean / NaN / Inf -> (None, (400, 'INVALID_AGE', ...))
    - Outside [18, 120] -> (None, (400, 'AGE_OUT_OF_SUPPORTED_RANGE', ...))
    """
    if raw_age is None:
        return None, None
    if isinstance(raw_age, bool):
        return None, (400, "INVALID_AGE", "Patient age must be a numeric value in years (18-120).")
    s = str(raw_age).strip()
    if not s:
        return None, None
    try:
        val = float(s)
    except ValueError:
        return None, (400, "INVALID_AGE", f"Invalid non-numeric patient age '{s}'. Expected numeric years (18-120).")
    if val != val or val in (float("inf"), float("-inf")):
        return None, (400, "INVALID_AGE", "Patient age must be a finite numeric value in years (18-120).")
    if val < MIN_SUPPORTED_AGE_YEARS or val > MAX_SUPPORTED_AGE_YEARS:
        return None, (
            400,
            "AGE_OUT_OF_SUPPORTED_RANGE",
            f"Patient age {val:g} is outside the supported adult range (18-120 years).",
        )
    return val, None


def parse_and_validate_inflammation_status(raw_val: Any) -> Tuple[str, Optional[Tuple[int, str, str]]]:
    """
    Validates optional inflammation_status context against controlled values:
    PRESENT, ABSENT, UNKNOWN.
    Missing or empty values remain UNKNOWN (never assumed ABSENT).
    """
    if raw_val is None:
        return "UNKNOWN", None
    if isinstance(raw_val, bool):
        return "UNKNOWN", (
            400,
            "INVALID_INFLAMMATION_STATUS",
            "Invalid inflammation_status boolean. Allowed values: PRESENT, ABSENT, UNKNOWN.",
        )
    s = str(raw_val).strip().upper()
    if not s:
        return "UNKNOWN", None
    if s not in ("PRESENT", "ABSENT", "UNKNOWN"):
        return "UNKNOWN", (
            400,
            "INVALID_INFLAMMATION_STATUS",
            f"Invalid inflammation_status '{raw_val}'. Allowed values: PRESENT, ABSENT, UNKNOWN.",
        )
    return s, None


def parse_and_validate_menstrual_status(raw_val: Any) -> Tuple[str, Optional[Tuple[int, str, str]]]:
    """Validates optional menstrual_status: MENSTRUATING, NOT_MENSTRUATING, UNKNOWN, NOT_APPLICABLE."""
    if raw_val is None:
        return "UNKNOWN", None
    if isinstance(raw_val, bool):
        return "UNKNOWN", (400, "INVALID_MENSTRUAL_STATUS", "Invalid menstrual_status boolean.")
    s = str(raw_val).strip().upper()
    if not s:
        return "UNKNOWN", None
    if s not in ("MENSTRUATING", "NOT_MENSTRUATING", "UNKNOWN", "NOT_APPLICABLE"):
        return "UNKNOWN", (
            400,
            "INVALID_MENSTRUAL_STATUS",
            f"Invalid menstrual_status '{raw_val}'. Allowed values: MENSTRUATING, NOT_MENSTRUATING, UNKNOWN, NOT_APPLICABLE.",
        )
    return s, None


def parse_and_validate_health_status(raw_val: Any) -> Tuple[str, Optional[Tuple[int, str, str]]]:
    """Validates optional health_status: APPARENTLY_HEALTHY, NON_HEALTHY, UNKNOWN."""
    if raw_val is None:
        return "UNKNOWN", None
    if isinstance(raw_val, bool):
        return "UNKNOWN", (400, "INVALID_HEALTH_STATUS", "Invalid health_status boolean.")
    s = str(raw_val).strip().upper()
    if not s:
        return "UNKNOWN", None
    if s not in ("APPARENTLY_HEALTHY", "NON_HEALTHY", "UNKNOWN"):
        return "UNKNOWN", (
            400,
            "INVALID_HEALTH_STATUS",
            f"Invalid health_status '{raw_val}'. Allowed values: APPARENTLY_HEALTHY, NON_HEALTHY, UNKNOWN.",
        )
    return s, None


def _parse_age_value(raw_age: Optional[str]) -> Optional[float]:
    """Backward-compatible wrapper returning numeric age or None if invalid/missing."""
    val, err = parse_and_validate_age(raw_age)
    return None if err is not None else val


def _parse_gestational_weeks(raw_weeks: Optional[str]) -> Optional[float]:
    """Parses gestational age in weeks to float without applying adult 18-120 bounds."""
    if raw_weeks is None:
        return None
    s = str(raw_weeks).strip()
    if not s:
        return None
    try:
        val = float(s)
    except ValueError:
        return None
    if val != val or val in (float("inf"), float("-inf")):
        return None
    return val


def _parse_optional_int(raw_val: Optional[str]) -> Optional[int]:
    if raw_val is None or not str(raw_val).strip():
        return None
    return int(str(raw_val).strip())


def _parse_optional_bool(raw_val: Optional[str]) -> Optional[bool]:
    if raw_val is None or not str(raw_val).strip():
        return None
    low = str(raw_val).strip().lower()
    if low in ("true", "1", "yes"):
        return True
    if low in ("false", "0", "no"):
        return False
    return None


def parse_multipart_upload(
    content_type: str,
    body: bytes,
) -> Tuple[Optional[bytes], Optional[str], Optional[str], Dict[str, str], Optional[Tuple[int, str, str]]]:
    """
    Parses a multipart/form-data request body without writing to disk.
    Enforces:
    - Valid multipart/form-data Content-Type with boundary.
    - Exactly one file part (rejects missing file or duplicate file fields).
    - Rejects unexpected payload fields.
    Returns: (file_bytes, filename, declared_mime, context_fields, error_tuple)
    where error_tuple is (http_status, error_code, error_message) or None.
    """
    if not content_type or "multipart/form-data" not in content_type.lower() or "boundary=" not in content_type.lower():
        return None, None, None, {}, (400, "INVALID_MULTIPART_REQUEST", "Expected multipart/form-data with boundary.")

    header_block = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1", errors="replace")
    try:
        msg = BytesParser(policy=email_default_policy).parsebytes(header_block + body)
    except Exception:
        return None, None, None, {}, (400, "MALFORMED_MULTIPART_REQUEST", "Unable to parse multipart/form-data payload.")

    if not msg.is_multipart():
        return None, None, None, {}, (400, "MALFORMED_MULTIPART_REQUEST", "Payload is not a valid multipart message.")

    file_parts: List[Tuple[bytes, Optional[str], Optional[str]]] = []
    context_fields: Dict[str, str] = {}

    for part in msg.iter_parts():
        field_name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        payload = part.get_payload(decode=True)
        if payload is None:
            payload = b""

        # Treat any part with a filename OR field name 'file'/'document' as a file upload part
        if filename is not None or field_name in ("file", "document"):
            declared_mime = part.get_content_type()
            file_parts.append((payload, filename, declared_mime))
        elif field_name in _ALLOWED_CONTEXT_FIELDS:
            charset = part.get_content_charset() or "utf-8"
            context_fields[field_name] = payload.decode(charset, errors="replace").strip()
        else:
            return None, None, None, {}, (
                400,
                "UNEXPECTED_FORM_FIELD",
                f"Unexpected form field '{field_name or 'unknown'}' in document upload.",
            )

    if len(file_parts) == 0:
        return None, None, None, context_fields, (400, "MISSING_FILE", "No document file was provided in the upload.")
    if len(file_parts) > 1:
        return None, None, None, context_fields, (
            400,
            "DUPLICATE_FILE_FIELD",
            "Multiple file fields detected; exactly one document per request is permitted.",
        )

    file_bytes, filename, declared_mime = file_parts[0]
    return file_bytes, filename, declared_mime, context_fields, None


def process_document_upload(
    file_bytes: bytes,
    filename: Optional[str],
    declared_mime: Optional[str],
    context_fields: Dict[str, str],
    diag_engine: DiagnosticEngine = engine,
    obs_normalizer: ObservationNormalizer = normalizer,
) -> Tuple[int, Dict[str, Any]]:
    """
    Executes the full Step 3.4.4 pipeline without bypassing any stage:
    RawDocumentInput -> DocumentFormatDetector -> Appropriate Extractor
    -> ObservationNormalizer -> Phase 2 DiagnosticEngine -> Structured Response.
    """
    raw_age_input = (
        context_fields.get("age_years")
        if context_fields.get("age_years") not in (None, "")
        else context_fields.get("age")
    )
    age_val, age_err = parse_and_validate_age(raw_age_input)
    if age_err is not None:
        err_http, err_code, err_msg = age_err
        return err_http, {
            "status": "error",
            "document_processing_status": DocumentProcessingStatus.EXTRACTION_FAILED.value,
            "detected_format": DocumentFormat.UNDETECTED.value,
            "extraction_status": ExtractionStatus.FAILED.value,
            "extracted_observation_count": 0,
            "eligible_observation_count": 0,
            "normalization_statuses": {},
            "normalized_observations": [],
            "extraction_diagnostics": [],
            "ingestion_diagnostics": [],
            "clinical_report": None,
            "clinical_findings": [],
            "error": {"code": err_code, "message": err_msg},
        }

    doc_input = RawDocumentInput(
        raw_content=file_bytes,
        original_filename=filename,
        declared_mime_type=declared_mime,
        input_source=InputSourceType.FILE_UPLOAD,
    )

    # 1. Binary format & size validation
    det = DocumentFormatDetector.detect(doc_input)
    detector_diags = [
        d for d in det.diagnostics
        if d.diagnostic_code != "PDF_CANDIDATE_NOT_STRUCTURALLY_VALIDATED"
    ]

    if not det.is_valid_for_ingestion or det.detected_format == DocumentFormat.UNSUPPORTED:
        codes = {d.diagnostic_code for d in det.diagnostics}
        http_status = 413 if "DOCUMENT_TOO_LARGE" in codes else 400
        err_msg = det.diagnostics[0].diagnostic_message if det.diagnostics else "Unsupported or invalid document."
        err_code = det.diagnostics[0].diagnostic_code if det.diagnostics else "UNSUPPORTED_DOCUMENT"
        return http_status, {
            "status": "error",
            "document_processing_status": det.processing_status.value,
            "detected_format": det.detected_format.value,
            "extraction_status": ExtractionStatus.UNSUPPORTED.value if det.detected_format == DocumentFormat.UNSUPPORTED else ExtractionStatus.FAILED.value,
            "extracted_observation_count": 0,
            "eligible_observation_count": 0,
            "normalization_statuses": {},
            "normalized_observations": [],
            "extraction_diagnostics": [d.to_dict() for d in det.diagnostics],
            "ingestion_diagnostics": [],
            "clinical_report": None,
            "clinical_findings": [],
            "error": {"code": err_code, "message": err_msg},
        }

    # 2. Deterministic dispatch to appropriate extractor
    if det.detected_format in (DocumentFormat.PLAIN_TEXT, DocumentFormat.CSV, DocumentFormat.TSV):
        extraction_result: ExtractionResult = CompositeReportExtractor.extract_result(
            det.decoded_text or "",
            document_format=det.detected_format,
        )
        # Merge detector mismatch warnings without duplicating
        combined_diags = list(detector_diags) + list(extraction_result.diagnostics)
        if extraction_result.observations and combined_diags:
            merged_status = ExtractionStatus.PARTIAL_SUCCESS
        else:
            merged_status = extraction_result.extraction_status
        extraction_result = ExtractionResult(
            observations=extraction_result.observations,
            diagnostics=combined_diags,
            extraction_status=merged_status,
            detected_format=det.detected_format,
            extracted_patient_context=extraction_result.extracted_patient_context,
        )
    elif det.detected_format == DocumentFormat.PDF:
        extraction_result = PDFTextExtractor.extract_result(doc_input)
    elif det.detected_format == DocumentFormat.IMAGE:
        extraction_result = ImageOCRExtractor.extract_result(doc_input)
    else:
        return 400, {
            "status": "error",
            "document_processing_status": DocumentProcessingStatus.UNSUPPORTED_FORMAT.value,
            "detected_format": det.detected_format.value,
            "extraction_status": ExtractionStatus.UNSUPPORTED.value,
            "extracted_observation_count": 0,
            "eligible_observation_count": 0,
            "normalization_statuses": {},
            "normalized_observations": [],
            "extraction_diagnostics": [d.to_dict() for d in detector_diags],
            "ingestion_diagnostics": [],
            "clinical_report": None,
            "clinical_findings": [],
            "error": {"code": "UNSUPPORTED_FORMAT", "message": f"Unsupported format: {det.detected_format.value}"},
        }

    # 3. Phase 3.3 Deterministic Normalization
    normalized_list: List[NormalizedObservation] = obs_normalizer.normalize_observations(
        extraction_result.observations
    )

    norm_status_counts: Dict[str, int] = {}
    ingestion_diagnostics: List[Dict[str, Any]] = []
    for n_obs in normalized_list:
        st_val = n_obs.ingestion_status.value
        norm_status_counts[st_val] = norm_status_counts.get(st_val, 0) + 1
        if n_obs.ingestion_status != IngestionStatus.VALID:
            ingestion_diagnostics.append({
                "raw_label": n_obs.raw_label,
                "original_value_text": n_obs.original_value_text,
                "original_unit": n_obs.original_unit,
                "ingestion_status": st_val,
                "reason": n_obs.inconclusive_reason or f"Observation ineligible ({st_val}).",
                "source_location": n_obs.source_location.to_dict() if n_obs.source_location else None,
            })

    # 4. Phase 2 Clinical Evaluation (ONLY IngestionStatus.VALID observations enter)
    gender = context_fields.get("gender") or None
    doc_ctx = extraction_result.extracted_patient_context or {}
    context_conflicts: List[str] = []

    eff_age = age_val
    if eff_age is None:
        if doc_ctx.get("age_years") is not None:
            eff_age = doc_ctx["age_years"]
        elif doc_ctx.get("age_invalid_reason"):
            context_conflicts.append(doc_ctx["age_invalid_reason"])
    elif doc_ctx.get("age_years") is not None and abs(float(eff_age) - float(doc_ctx["age_years"])) > 1e-6:
        context_conflicts.append(
            f"Conflicting patient age: user entered {eff_age}, document states {doc_ctx['age_years']}."
        )
        eff_age = None

    user_sex = gender.strip().lower() if (gender and gender.strip().lower() in ("male", "female")) else None
    eff_gender = user_sex
    context_notes: List[str] = []
    if eff_gender is None:
        if doc_ctx.get("biological_sex") is not None:
            eff_gender = doc_ctx["biological_sex"]
        elif doc_ctx.get("sex_invalid_reason"):
            context_conflicts.append(doc_ctx["sex_invalid_reason"])
        elif doc_ctx.get("sex_ambiguity_reason"):
            context_notes.append(doc_ctx["sex_ambiguity_reason"])
    elif doc_ctx.get("biological_sex") is not None and eff_gender != doc_ctx["biological_sex"]:
        context_conflicts.append(
            f"Conflicting biological sex: user selected '{eff_gender}', document states '{doc_ctx['biological_sex']}'."
        )
        eff_gender = None

    pregnancy_status = context_fields.get("pregnancy_status") or None
    is_pregnant = _parse_optional_bool(context_fields.get("is_pregnant"))
    gest_weeks = _parse_gestational_weeks(context_fields.get("gestational_age_weeks"))
    gest_tri = _parse_optional_int(context_fields.get("gestational_trimester"))
    inst_ctx = context_fields.get("institutional_context") or None
    inf_status, inf_err = parse_and_validate_inflammation_status(context_fields.get("inflammation_status"))
    if inf_err is not None:
        err_http, err_code, err_msg = inf_err
        return err_http, {
            "status": "error",
            "document_processing_status": DocumentProcessingStatus.EXTRACTION_FAILED.value,
            "error": {"code": err_code, "message": err_msg},
            "message": err_msg,
            "clinical_report": None,
        }
    ms_status, ms_err = parse_and_validate_menstrual_status(context_fields.get("menstrual_status"))
    if ms_err is not None:
        err_http, err_code, err_msg = ms_err
        return err_http, {
            "status": "error",
            "document_processing_status": DocumentProcessingStatus.EXTRACTION_FAILED.value,
            "error": {"code": err_code, "message": err_msg},
            "message": err_msg,
            "clinical_report": None,
        }
    hs_status, hs_err = parse_and_validate_health_status(context_fields.get("health_status"))
    if hs_err is not None:
        err_http, err_code, err_msg = hs_err
        return err_http, {
            "status": "error",
            "document_processing_status": DocumentProcessingStatus.EXTRACTION_FAILED.value,
            "error": {"code": err_code, "message": err_msg},
            "message": err_msg,
            "clinical_report": None,
        }

    eligible_count = norm_status_counts.get(IngestionStatus.VALID.value, 0)
    clinical_report_dict: Optional[Dict[str, Any]] = None
    clinical_findings: List[Dict[str, Any]] = []

    if eligible_count > 0:
        report = diag_engine.analyze_normalized_observations(
            normalized_observations=normalized_list,
            gender=eff_gender,
            age=eff_age,
            is_pregnant=is_pregnant,
            institutional_context=inst_ctx,
            pregnancy_status=pregnancy_status,
            gestational_age_weeks=gest_weeks,
            gestational_trimester=gest_tri,
            inflammation_status=inf_status,
            menstrual_status=ms_status,
            health_status=hs_status,
        )
        clinical_report_dict = report.to_dict()
        if context_conflicts:
            conflict_txt = " ".join(context_conflicts)
            clinical_report_dict["clinical_narrative"] = (
                f"{clinical_report_dict.get('clinical_narrative', '')} [CONTEXT CONFLICT] {conflict_txt}"
            ).strip()
        if context_notes:
            clinical_report_dict["clinical_narrative"] = (
                f"{clinical_report_dict.get('clinical_narrative', '')} {' '.join(context_notes)}"
            ).strip()
        clinical_findings = clinical_report_dict.get("findings", [])

    # Determine document_processing_status and overall status
    if extraction_result.extraction_status == ExtractionStatus.FAILED:
        doc_proc_status = DocumentProcessingStatus.EXTRACTION_FAILED
        overall_status = "error"
        http_code = 422
        err_obj = {
            "code": extraction_result.diagnostics[0].diagnostic_code if extraction_result.diagnostics else "EXTRACTION_FAILED",
            "message": extraction_result.diagnostics[0].diagnostic_message if extraction_result.diagnostics else "Document extraction failed.",
        }
    elif extraction_result.extraction_status == ExtractionStatus.UNSUPPORTED:
        doc_proc_status = DocumentProcessingStatus.UNSUPPORTED_FORMAT
        overall_status = "error"
        http_code = 400
        err_obj = {
            "code": "UNSUPPORTED_FORMAT",
            "message": "Document format is not supported.",
        }
    else:
        doc_proc_status = DocumentProcessingStatus.EXTRACTED
        overall_status = (
            "partial_success"
            if (extraction_result.extraction_status == ExtractionStatus.PARTIAL_SUCCESS or ingestion_diagnostics)
            else "success"
        )
        http_code = 200
        err_obj = None

    return http_code, {
        "status": overall_status,
        "document_processing_status": doc_proc_status.value,
        "detected_format": extraction_result.detected_format.value,
        "extraction_status": extraction_result.extraction_status.value,
        "extracted_observation_count": len(extraction_result.observations),
        "eligible_observation_count": eligible_count,
        "normalization_statuses": norm_status_counts,
        "normalized_observations": [n.to_dict() for n in normalized_list],
        "extraction_diagnostics": [d.to_dict() for d in extraction_result.diagnostics],
        "ingestion_diagnostics": ingestion_diagnostics,
        "extracted_patient_context": doc_ctx,
        "clinical_report": clinical_report_dict,
        "clinical_findings": clinical_findings,
        "error": err_obj,
    }


class MedicalReportHandler(BaseHTTPRequestHandler):
    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Case-Token")

    def _get_case_token(self, data: Optional[Dict[str, Any]] = None) -> Optional[str]:
        hdr = self.headers.get("X-Case-Token") if self.headers else None
        if hdr and hdr.strip():
            return hdr.strip()
        if data and data.get("case_token"):
            return str(data["case_token"]).strip()
        return None

    def _send_json(self, status_code: int, payload: Dict[str, Any]):
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self._send_cors_headers()
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode("utf-8"))

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress sensitive request details in server logs."""
        return

    def do_OPTIONS(self):
        self.send_response(200)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self):
        if self.path == "/health":
            metric_count = len(repository.list_all_metrics())
            protocol_count = len(repository.list_all_protocols())
            self._send_json(200, {
                "status": "ok",
                "service": "MediPulse Schema-Driven Clinical Engine",
                "database_connected": True,
                "registered_biomarkers": metric_count,
                "active_clinical_protocols": protocol_count,
            })
        elif self.path == "/metrics":
            metrics = [m.to_dict() for m in repository.list_all_metrics()]
            self._send_json(200, {"status": "success", "metrics": metrics})
        elif self.path.startswith("/cases/") and self.path.endswith("/kidney-history"):
            parts = [p for p in self.path.split("/") if p]
            if len(parts) != 3 or parts[0] != "cases" or parts[2] != "kidney-history":
                self._send_json(404, {"status": "error", "message": "Invalid case history path."})
                return
            case_id = parts[1]
            token = self._get_case_token()
            try:
                obs_list, err = repository.list_longitudinal_kidney_observations(case_id, token)
                if err == "CASE_NOT_FOUND":
                    self._send_json(404, {"status": "error", "error": {"code": err, "message": "Case workspace not found."}})
                    return
                if err == "UNAUTHORIZED_CASE_ACCESS":
                    self._send_json(403, {"status": "error", "error": {"code": err, "message": "Valid case access token required."}})
                    return
                from clinical_engine.pipeline.longitudinal import LongitudinalKidneyEvaluator
                evaluation = LongitudinalKidneyEvaluator.evaluate_case_history(case_id, obs_list or [])
                self._send_json(200, {
                    "status": "success",
                    "case_id": case_id,
                    "observations": obs_list or [],
                    "chronicity_evaluation": evaluation,
                })
            except Exception:
                self._send_json(500, {"status": "error", "message": "Internal server error."})
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == "/analyze":
            content_length = int(self.headers.get("Content-Length", 0))
            if content_length > MAX_DOCUMENT_BYTES:
                self._send_json(413, {"status": "error", "message": "Payload exceeds maximum allowed size of 10 MB."})
                return
            body = self.rfile.read(content_length)
            try:
                data = json.loads(body.decode("utf-8"))
                query = data.get("query") or data.get("report_text") or ""
                gender = data.get("gender") or None
                raw_age_input = (
                    data.get("age_years")
                    if data.get("age_years") not in (None, "")
                    else data.get("age")
                )
                age_val, age_err = parse_and_validate_age(raw_age_input)
                if age_err is not None:
                    err_http, err_code, err_msg = age_err
                    self._send_json(
                        err_http,
                        {"status": "error", "error": {"code": err_code, "message": err_msg}, "message": err_msg},
                    )
                    return

                inf_status, inf_err = parse_and_validate_inflammation_status(data.get("inflammation_status"))
                if inf_err is not None:
                    err_http, err_code, err_msg = inf_err
                    self._send_json(
                        err_http,
                        {"status": "error", "error": {"code": err_code, "message": err_msg}, "message": err_msg},
                    )
                    return

                ms_status, ms_err = parse_and_validate_menstrual_status(data.get("menstrual_status"))
                if ms_err is not None:
                    err_http, err_code, err_msg = ms_err
                    self._send_json(
                        err_http,
                        {"status": "error", "error": {"code": err_code, "message": err_msg}, "message": err_msg},
                    )
                    return

                hs_status, hs_err = parse_and_validate_health_status(data.get("health_status"))
                if hs_err is not None:
                    err_http, err_code, err_msg = hs_err
                    self._send_json(
                        err_http,
                        {"status": "error", "error": {"code": err_code, "message": err_msg}, "message": err_msg},
                    )
                    return

                # Core execution via database-backed diagnostic engine
                analysis_report = engine.analyze_report(
                    report_text=query,
                    gender=gender,
                    age=age_val,
                    is_pregnant=_parse_optional_bool(data.get("is_pregnant")),
                    pregnancy_status=data.get("pregnancy_status") or None,
                    gestational_age_weeks=data.get("gestational_age_weeks"),
                    gestational_trimester=data.get("gestational_trimester"),
                    inflammation_status=inf_status,
                    menstrual_status=ms_status,
                    health_status=hs_status,
                )
                self._send_json(200, analysis_report.to_dict())
            except Exception as e:
                self._send_json(400, {"status": "error", "message": f"Invalid request payload: {type(e).__name__}"})

        elif self.path == "/analyze-document":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
            except ValueError:
                self._send_json(400, {"status": "error", "error": {"code": "INVALID_CONTENT_LENGTH", "message": "Invalid Content-Length header."}})
                return

            if content_length <= 0:
                self._send_json(400, {"status": "error", "error": {"code": "EMPTY_REQUEST", "message": "Request body is empty."}})
                return

            if content_length > MAX_MULTIPART_BODY_BYTES:
                self._send_json(413, {
                    "status": "error",
                    "error": {"code": "DOCUMENT_TOO_LARGE", "message": "Uploaded payload exceeds maximum 10 MB limit."},
                })
                return

            body = self.rfile.read(content_length)
            content_type = self.headers.get("Content-Type", "")
            file_bytes, filename, declared_mime, ctx_fields, parse_err = parse_multipart_upload(content_type, body)
            if parse_err is not None:
                err_http, err_code, err_msg = parse_err
                self._send_json(err_http, {
                    "status": "error",
                    "document_processing_status": DocumentProcessingStatus.EXTRACTION_FAILED.value,
                    "detected_format": DocumentFormat.UNDETECTED.value,
                    "extraction_status": ExtractionStatus.FAILED.value,
                    "extracted_observation_count": 0,
                    "eligible_observation_count": 0,
                    "normalization_statuses": {},
                    "normalized_observations": [],
                    "extraction_diagnostics": [],
                    "ingestion_diagnostics": [],
                    "clinical_report": None,
                    "clinical_findings": [],
                    "error": {"code": err_code, "message": err_msg},
                })
                return

            http_code, response_payload = process_document_upload(
                file_bytes=file_bytes or b"",
                filename=filename,
                declared_mime=declared_mime,
                context_fields=ctx_fields,
            )
            self._send_json(http_code, response_payload)

        elif self.path == "/cases":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(content_length) if content_length > 0 else b"{}"
                data = json.loads(body.decode("utf-8")) if body else {}
                created = repository.create_longitudinal_case(
                    case_id=data.get("case_id"),
                    case_label=data.get("case_label"),
                )
                self._send_json(201, {"status": "success", **created})
            except ValueError as ve:
                self._send_json(400, {"status": "error", "error": {"code": "INVALID_CASE_REQUEST", "message": str(ve)}})
            except Exception:
                self._send_json(500, {"status": "error", "message": "Internal server error."})

        elif self.path.startswith("/cases/") and self.path.endswith("/observations"):
            parts = [p for p in self.path.split("/") if p]
            if len(parts) != 3 or parts[0] != "cases" or parts[2] != "observations":
                self._send_json(404, {"status": "error", "message": "Invalid case observations path."})
                return
            case_id = parts[1]
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                if content_length <= 0 or content_length > MAX_DOCUMENT_BYTES:
                    self._send_json(400, {"status": "error", "message": "Invalid request body size."})
                    return
                data = json.loads(self.rfile.read(content_length).decode("utf-8"))
                token = self._get_case_token(data)
                ok, auth_err = repository.verify_case_access(case_id, token)
                if not ok:
                    code = 404 if auth_err == "CASE_NOT_FOUND" else 403
                    self._send_json(code, {"status": "error", "error": {"code": auth_err, "message": "Case access denied or not found."}})
                    return

                raw_items = data.get("observations")
                if raw_items is None and "observation" in data:
                    raw_items = [data["observation"]]
                if not isinstance(raw_items, list) or not raw_items:
                    self._send_json(400, {"status": "error", "error": {"code": "MISSING_OBSERVATIONS", "message": "Provide non-empty observations list."}})
                    return

                added = []
                duplicates = []
                rejected = []
                for item in raw_items:
                    if not isinstance(item, dict):
                        rejected.append({"reason": "Observation entry must be an object."})
                        continue
                    rec, err = repository.add_longitudinal_kidney_observation(case_id, token, item)
                    if err == "DUPLICATE_OBSERVATION" and rec is not None:
                        duplicates.append(rec)
                    elif err is not None:
                        rejected.append({"metric_id": item.get("metric_id"), "reason": err})
                    else:
                        added.append(rec)

                if not added and not duplicates and rejected:
                    self._send_json(400, {
                        "status": "error",
                        "error": {"code": "OBSERVATIONS_REJECTED", "message": rejected[0]["reason"]},
                        "rejected": rejected,
                    })
                    return

                from clinical_engine.pipeline.longitudinal import LongitudinalKidneyEvaluator
                obs_list, _ = repository.list_longitudinal_kidney_observations(case_id, token)
                evaluation = LongitudinalKidneyEvaluator.evaluate_case_history(case_id, obs_list or [])
                self._send_json(200, {
                    "status": "success",
                    "case_id": case_id,
                    "added_count": len(added),
                    "duplicate_count": len(duplicates),
                    "rejected_count": len(rejected),
                    "added": added,
                    "duplicates": duplicates,
                    "rejected": rejected,
                    "chronicity_evaluation": evaluation,
                })
            except json.JSONDecodeError:
                self._send_json(400, {"status": "error", "message": "Invalid JSON payload."})
            except Exception:
                self._send_json(500, {"status": "error", "message": "Internal server error."})

        else:
            self.send_response(404)
            self.end_headers()

    def do_DELETE(self):
        parts = [p for p in self.path.split("/") if p]
        if len(parts) == 4 and parts[0] == "cases" and parts[2] == "observations":
            case_id, obs_id = parts[1], parts[3]
            token = self._get_case_token()
            try:
                deleted, err = repository.delete_longitudinal_kidney_observation(case_id, obs_id, token)
                if err == "CASE_NOT_FOUND" or err == "OBSERVATION_NOT_FOUND":
                    self._send_json(404, {"status": "error", "error": {"code": err, "message": "Resource not found."}})
                    return
                if err == "UNAUTHORIZED_CASE_ACCESS":
                    self._send_json(403, {"status": "error", "error": {"code": err, "message": "Valid case access token required."}})
                    return
                from clinical_engine.pipeline.longitudinal import LongitudinalKidneyEvaluator
                obs_list, _ = repository.list_longitudinal_kidney_observations(case_id, token)
                evaluation = LongitudinalKidneyEvaluator.evaluate_case_history(case_id, obs_list or [])
                self._send_json(200, {
                    "status": "success",
                    "deleted": deleted,
                    "observation_id": obs_id,
                    "chronicity_evaluation": evaluation,
                })
            except Exception:
                self._send_json(500, {"status": "error", "message": "Internal server error."})
        else:
            self.send_response(404)
            self.end_headers()


def run(port=PORT):
    server_address = ("", port)
    httpd = HTTPServer(server_address, MedicalReportHandler)
    print(f"[OK] MediPulse Clinical Engine API running on http://127.0.0.1:{port}")
    print(f"[OK] Connected to SQLite database: {DB_PATH}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    httpd.server_close()


if __name__ == "__main__":
    run()
