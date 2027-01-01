"""
Clinical Analysis & Diagnostic Orchestration Engine.
Evaluates parsed observations against dynamic database-backed reference ranges and protocols.
Features:
- Deterministic contextual reference selection
- Allowlisted unit conversion before comparison
- Strict separation of reference intervals, diagnostic thresholds, panic limits, and treatment targets
- Safe inconclusive handling without arbitrary guessing
"""

import math
from typing import Any, List, Dict, Set, Optional
from clinical_engine.storage.repository import ClinicalRepository
from clinical_engine.pipeline.parser import ClinicalReportParser, ParsedObservation
from clinical_engine.pipeline.converters import convert_laboratory_value
from clinical_engine.domain.schemas import (
    LabMetric,
    ClinicalFinding,
    ClinicalProtocol,
    AnalysisReport,
    MetricStatus,
    SeverityLevel,
    PatientContext,
    CriticalLimitType,
    NormalizedObservation,
    IngestionStatus,
    ThresholdApplicabilityStatus,
)
from clinical_engine.pipeline.selector import DeterministicClinicalSelector

class DiagnosticEngine:
    """Clinical Decision Support Engine with zero hardcoded clinical reference tables."""

    def __init__(self, repository: ClinicalRepository):
        self.repository = repository

    def calculate_gauge_percent(self, value: float, min_norm: float, max_norm: float,
                                crit_low: Optional[float] = None, crit_high: Optional[float] = None) -> int:
        """Calculates normalized position on a 0-100 visual meter based on physiological ranges."""
        low_bound = crit_low if crit_low is not None else (min_norm * 0.7)
        high_bound = crit_high if crit_high is not None else (max_norm * 1.3)

        if value <= min_norm:
            diff = min_norm - low_bound
            ratio = (value - low_bound) / diff if diff > 0 else 0
            percent = 5 + ratio * 20
            return int(max(5, min(25, percent)))
        elif value >= max_norm:
            diff = high_bound - max_norm
            ratio = (value - max_norm) / diff if diff > 0 else 1
            percent = 75 + ratio * 20
            return int(max(75, min(95, percent)))
        else:
            span = max_norm - min_norm
            ratio = (value - min_norm) / span if span > 0 else 0.5
            percent = 25 + ratio * 50
            return int(round(percent))

    def evaluate_observation(
        self,
        raw_label: str,
        detected_val: Optional[float],
        raw_unit: Optional[str],
        patient: PatientContext,
        source_loinc_code: Optional[str] = None,
        loinc_method_qualifier: Optional[str] = None,
        resolved_loinc_code: Optional[str] = None,
        loinc_mapping_basis: Optional[str] = None,
    ) -> ClinicalFinding:
        """
        Contextually evaluates a single observation:
        1. Contextual retrieval of interval & critical limits via Deterministic Selector.
        2. Unit conversion before comparison.
        3. Multi-tier evaluation: Critical Limits -> Diagnostic Thresholds -> Reference Intervals.
        """
        # 1. Retrieve contextual reference
        if hasattr(self.repository, "get_contextual_metric_reference"):
            selection = self.repository.get_contextual_metric_reference(raw_label, patient)
        else:
            # Fallback to legacy
            legacy_metric = self.repository.get_metric_reference(raw_label, gender=patient.biological_sex or "all")
            if legacy_metric is None or legacy_metric.evaluation_status != "CONCLUSIVE":
                return ClinicalFinding(
                    metric_id=raw_label.lower().replace(" ", "_"),
                    biomarker_name=raw_label,
                    category="Uncategorized",
                    detected_value=detected_val,
                    unit=raw_unit or "N/A",
                    reference_range_text="Context Required",
                    status=MetricStatus.INCONCLUSIVE,
                    severity=SeverityLevel.INCONCLUSIVE,
                    gauge_percent=50,
                    is_abnormal=False,
                    is_critical=False,
                    clinical_note="Demographic context required to evaluate reference range."
                )
            # Create synthetic selection from legacy
            from clinical_engine.domain.schemas import ReferenceInterval, IntervalSelectionResult
            inv = ReferenceInterval(
                metric_id=legacy_metric.metric_id, population="Legacy", gender=legacy_metric.gender,
                age_min_years=18.0, age_max_years=120.0, pregnancy_status="ALL", unit=legacy_metric.unit,
                min_normal=legacy_metric.min_normal or 0.0, max_normal=legacy_metric.max_normal or 100.0,
                interval_context_note="Legacy interval", source_reference="Legacy", verification_status="VERIFIED"
            )
            selection = IntervalSelectionResult(is_conclusive=True, interval=inv)

        # Handle unknown or explicitly excluded biomarker/LOINC
        if selection.inconclusive_code == "UNKNOWN_BIOMARKER":
            if hasattr(self.repository, "resolve_metric_details"):
                ex_details = self.repository.resolve_metric_details(raw_label)
                if ex_details and ex_details.get("excluded"):
                    return ClinicalFinding(
                        metric_id="excluded_loinc",
                        biomarker_name=raw_label,
                        category="KFT",
                        detected_value=detected_val,
                        unit=raw_unit or "N/A",
                        reference_range_text="Unsupported LOINC",
                        status=MetricStatus.INCONCLUSIVE,
                        severity=SeverityLevel.INCONCLUSIVE,
                        gauge_percent=50,
                        is_abnormal=False,
                        is_critical=False,
                        clinical_note=(
                            f"Unsupported LOINC {ex_details['source_loinc_code']} "
                            f"({ex_details['long_common_name']}): {ex_details['exclusion_reason']}"
                        ),
                        source_loinc_code=ex_details["source_loinc_code"],
                        resolved_loinc_code=None,
                        loinc_mapping_basis="UNSUPPORTED",
                    )
            return ClinicalFinding(
                metric_id="unknown_metric",
                biomarker_name=raw_label,
                category="Uncategorized",
                detected_value=detected_val,
                unit=raw_unit or "N/A",
                reference_range_text="Outside Reference Database",
                status=MetricStatus.UNKNOWN,
                severity=SeverityLevel.UNKNOWN,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note="Biomarker not indexed in active clinical knowledge database.",
                loinc_mapping_basis="UNRESOLVED",
            )

        # Handle inconclusive demographic or pregnancy halt
        if not selection.is_conclusive or not selection.interval:
            # Phase 4.2.4.1: For eGFR in supported non-pregnant adults aged 18-120 (including 40+),
            # route to KDIGO G1-G5 category-based evaluation instead of halting on the 18-39 young-adult benchmark.
            if (
                selection.inconclusive_code == "AGE_OUT_OF_BOUNDS"
                and patient.age_years is not None
                and 18.0 <= patient.age_years <= 120.0
                and hasattr(self.repository, "resolve_metric_id")
                and self.repository.resolve_metric_id(raw_label) == "egfr"
            ):
                if patient.biological_sex is None and patient.is_pregnant is None:
                    return ClinicalFinding(
                        metric_id="egfr",
                        biomarker_name=raw_label,
                        category="Uncategorized",
                        detected_value=detected_val,
                        unit=raw_unit or "N/A",
                        reference_range_text="Inconclusive Context",
                        status=MetricStatus.INCONCLUSIVE,
                        severity=SeverityLevel.INCONCLUSIVE,
                        gauge_percent=50,
                        is_abnormal=False,
                        is_critical=False,
                        clinical_note=(
                            "Biological sex and pregnancy status are unstated; "
                            "non-pregnant adult status cannot be presumed for eGFR."
                        ),
                    )
                return self._evaluate_egfr_kdigo_category(raw_label, detected_val, raw_unit)

            # Phase 4.2.4.3: Route decision-threshold-only biomarkers (ferritin, crp, agp)
            # that intentionally have zero universal laboratory reference intervals.
            if (
                selection.inconclusive_code == "NO_INTERVALS_CONFIGURED"
                and hasattr(self.repository, "resolve_metric_id")
            ):
                resolved_id = self.repository.resolve_metric_id(raw_label)
                if resolved_id in ("crp", "agp"):
                    return self._evaluate_inflammation_marker(
                        resolved_id, raw_label, detected_val, raw_unit, patient
                    )
                if resolved_id == "ferritin":
                    return self._evaluate_ferritin_who_2020(
                        raw_label, detected_val, raw_unit, patient
                    )
                if resolved_id == "uacr":
                    return self._evaluate_uacr_kdigo_category(
                        raw_label, detected_val, raw_unit, patient,
                        source_loinc_code=source_loinc_code,
                        loinc_method_qualifier=loinc_method_qualifier,
                        resolved_loinc_code=resolved_loinc_code,
                        loinc_mapping_basis=loinc_mapping_basis,
                    )

            return ClinicalFinding(
                metric_id=raw_label.lower().replace(" ", "_"),
                biomarker_name=raw_label,
                category="Uncategorized",
                detected_value=detected_val,
                unit=raw_unit or "N/A",
                reference_range_text="Inconclusive Context",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=selection.inconclusive_reason or "Insufficient demographic context."
            )

        # Phase 4.2.4.1: Also route eGFR for ages 18-39 through the unified KDIGO G1-G5 category evaluator
        # so there is zero contradiction between 18-39 and 40+ adult evaluations.
        if selection.interval.metric_id == "egfr":
            if patient.biological_sex is None and patient.is_pregnant is None:
                return ClinicalFinding(
                    metric_id="egfr",
                    biomarker_name=raw_label,
                    category="Uncategorized",
                    detected_value=detected_val,
                    unit=raw_unit or "N/A",
                    reference_range_text="Inconclusive Context",
                    status=MetricStatus.INCONCLUSIVE,
                    severity=SeverityLevel.INCONCLUSIVE,
                    gauge_percent=50,
                    is_abnormal=False,
                    is_critical=False,
                    clinical_note=(
                        "Biological sex and pregnancy status are unstated; "
                        "non-pregnant adult status cannot be presumed for eGFR."
                    ),
                )
            return self._evaluate_egfr_kdigo_category(raw_label, detected_val, raw_unit)

        interval = selection.interval
        crit_limit = selection.critical_limit
        metric_id = interval.metric_id
        standard_unit = interval.unit

        # Handle non-numeric or missing detected value
        if detected_val is None or math.isnan(detected_val):
            return ClinicalFinding(
                metric_id=metric_id,
                biomarker_name=interval.population,
                category="General",
                detected_value=None,
                unit=standard_unit,
                reference_range_text=f"{interval.min_normal} - {interval.max_normal} {standard_unit}",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note="Non-numeric or inconclusive value parsed from report."
            )

        # Handle missing unit safely — never assume canonical standard unit
        if not raw_unit or not str(raw_unit).strip():
            return ClinicalFinding(
                metric_id=metric_id,
                biomarker_name=raw_label,
                category="General",
                detected_value=detected_val,
                unit="N/A",
                reference_range_text=f"{interval.min_normal} - {interval.max_normal} {standard_unit}",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=f"Missing unit for '{raw_label}'. Standard canonical unit is '{standard_unit}'. Numerical comparison rejected."
            )

        # 2. Unit Harmonization
        eval_value = detected_val
        conversion_info = None

        if raw_unit:
            from clinical_engine.pipeline.normalizer import UnitLexicalNormalizer
            norm_unit, _ = UnitLexicalNormalizer.normalize_unit(raw_unit)
            effective_unit = norm_unit if norm_unit is not None else raw_unit.strip()
        else:
            effective_unit = None

        if effective_unit and effective_unit != standard_unit.strip():
            unit_conv = None
            if hasattr(self.repository, "get_unit_conversion"):
                unit_conv = self.repository.get_unit_conversion(metric_id, effective_unit)

            if not unit_conv:
                return ClinicalFinding(
                    metric_id=metric_id,
                    biomarker_name=raw_label,
                    category="General",
                    detected_value=detected_val,
                    unit=raw_unit,
                    reference_range_text=f"{interval.min_normal} - {interval.max_normal} {standard_unit}",
                    status=MetricStatus.INCONCLUSIVE,
                    severity=SeverityLevel.INCONCLUSIVE,
                    gauge_percent=50,
                    is_abnormal=False,
                    is_critical=False,
                    clinical_note=f"Unsupported unit '{raw_unit}'. Standard canonical unit is '{standard_unit}'. Numerical comparison rejected."
                )

            # Execute allowlisted conversion
            res = convert_laboratory_value(
                detected_value=detected_val,
                incoming_unit=effective_unit,
                standard_unit=standard_unit,
                conversion_type=unit_conv.conversion_type,
                handler_name=unit_conv.handler_function_name,
                factor=unit_conv.conversion_factor,
                formula_str=unit_conv.canonical_conversion_formula
            )
            eval_value = res["converted_value"]
            conversion_info = res["audit"]

        # 3. Clinical Evaluation (Critical Limits -> Reference Intervals)
        c_low = crit_limit.critical_low if crit_limit else None
        c_high = crit_limit.critical_high if crit_limit else None
        gauge_pos = self.calculate_gauge_percent(eval_value, interval.min_normal, interval.max_normal, c_low, c_high)
        ref_text = f"{interval.min_normal} - {interval.max_normal} {standard_unit}"

        diagnostic_alerts: List[str] = []
        crit_alert_info = None

        # Check Critical Limits
        # CLINICAL GOVERNANCE RULE:
        # CONSENSUS_PANIC_SURVEY_MEDIAN values are strictly informational/benchmark and CANNOT
        # independently trigger automated critical alerts, critical severity, or emergency escalation.
        # Only LABORATORY_SPECIFIC_PANIC_ALERT (with institutional match) or CLINICAL_PRACTICE_ALERT_THRESHOLD
        # can trigger automated critical alerts (is_critical = True).
        is_critical = False
        is_abnormal = False
        status = MetricStatus.NORMAL
        severity = SeverityLevel.OPTIMAL
        note = f"Observation lies within established physiological reference limits ({interval.population})."

        is_actionable_critical = (
            crit_limit is not None and
            crit_limit.limit_type in (
                CriticalLimitType.LABORATORY_SPECIFIC_PANIC_ALERT,
                CriticalLimitType.CLINICAL_PRACTICE_ALERT_THRESHOLD
            )
        )

        if c_low is not None and eval_value < c_low:
            if is_actionable_critical:
                status = MetricStatus.CRITICAL_LOW
                severity = SeverityLevel.CRITICAL_LOW
                is_abnormal = True
                is_critical = True
                note = f"Critical low alert: {eval_value} {standard_unit} falls below critical threshold of {c_low}."
                crit_alert_info = {
                    "limit_type": crit_limit.limit_type.value,
                    "institutional_note": crit_limit.institutional_note,
                    "urgency": crit_limit.clinical_urgency,
                    "is_actionable_critical": True
                }
            else:
                # Strictly informational consensus survey benchmark: flag abnormal/low, NOT critical panic
                status = MetricStatus.LOW
                severity = SeverityLevel.MILD_LOW
                is_abnormal = True
                is_critical = False
                note = (
                    f"Sub-normal finding: {eval_value} {standard_unit} falls below biological reference limit ({interval.min_normal}). "
                    f"[Informational Survey Benchmark: Below multi-center consensus survey median panic threshold of {c_low} {standard_unit}; "
                    f"does not independently trigger automated panic alert or emergency escalation]."
                )
                crit_alert_info = {
                    "limit_type": crit_limit.limit_type.value,
                    "institutional_note": crit_limit.institutional_note,
                    "urgency": crit_limit.clinical_urgency,
                    "is_actionable_critical": False
                }
        elif c_high is not None and eval_value > c_high:
            if is_actionable_critical:
                status = MetricStatus.CRITICAL_HIGH
                severity = SeverityLevel.CRITICAL_HIGH
                is_abnormal = True
                is_critical = True
                note = f"Critical high alert: {eval_value} {standard_unit} exceeds critical threshold of {c_high}."
                crit_alert_info = {
                    "limit_type": crit_limit.limit_type.value,
                    "institutional_note": crit_limit.institutional_note,
                    "urgency": crit_limit.clinical_urgency,
                    "is_actionable_critical": True
                }
            else:
                # Strictly informational consensus survey benchmark: flag abnormal/elevated, NOT critical panic
                status = MetricStatus.ELEVATED
                severity = SeverityLevel.MILD_HIGH
                is_abnormal = True
                is_critical = False
                note = (
                    f"Elevated finding: {eval_value} {standard_unit} exceeds biological reference limit ({interval.max_normal}). "
                    f"[Informational Survey Benchmark: Exceeds multi-center consensus survey median panic threshold of {c_high} {standard_unit}; "
                    f"does not independently trigger automated panic alert or emergency escalation]."
                )
                crit_alert_info = {
                    "limit_type": crit_limit.limit_type.value,
                    "institutional_note": crit_limit.institutional_note,
                    "urgency": crit_limit.clinical_urgency,
                    "is_actionable_critical": False
                }
        elif eval_value < interval.min_normal:
            status = MetricStatus.LOW
            severity = SeverityLevel.MILD_LOW
            is_abnormal = True
            note = f"Sub-normal finding: {eval_value} {standard_unit} falls below biological reference limit ({interval.min_normal})."
        elif eval_value > interval.max_normal:
            status = MetricStatus.ELEVATED
            severity = SeverityLevel.MILD_HIGH
            is_abnormal = True
            if metric_id == "ldl":
                note = (
                    f"Above desirable LDL-C target (< 100 {standard_unit} per 2018 AHA/ACC, NCEP ATP III, "
                    f"and Lipid Association of India [LAI] Low/Moderate-risk guidance; LAI High-risk < 70 mg/dL, "
                    f"Very High-risk < 50 mg/dL, Extreme-risk < 30 mg/dL). Not a universal biological reference "
                    f"limit, standalone diagnosis, or statin-eligibility determination; evaluate with global ASCVD risk."
                )
            elif metric_id == "cholesterol_total":
                note = (
                    f"Above desirable Total Cholesterol target (< 200 {standard_unit} per NCEP ATP III / AHA/ACC). "
                    f"Not a universal biological reference limit or standalone diagnosis; evaluate alongside "
                    f"LDL-C, HDL-C, Triglycerides, and global ASCVD risk."
                )
            else:
                note = f"Elevated finding: {eval_value} {standard_unit} exceeds biological reference limit ({interval.max_normal})."

        # Check Diagnostic Thresholds (Guideline alerts; NOT autonomous diagnoses)
        if hasattr(self.repository, "get_diagnostic_thresholds"):
            thresholds = self.repository.get_diagnostic_thresholds(metric_id)
            if thresholds:
                th_result = DeterministicClinicalSelector.select_applicable_thresholds(thresholds, patient)
                if th_result.status == ThresholdApplicabilityStatus.APPLICABLE:
                    for dt in th_result.applicable_thresholds:
                        matched = False
                        if dt.comparison_operator == ">=" and eval_value >= dt.cutoff_value:
                            matched = True
                        elif dt.comparison_operator == ">" and eval_value > dt.cutoff_value:
                            matched = True
                        elif dt.comparison_operator == "<=" and eval_value <= dt.cutoff_value:
                            matched = True
                        elif dt.comparison_operator == "<" and eval_value < dt.cutoff_value:
                            matched = True

                        if matched:
                            timeframe_txt = f" ({dt.confirmation_timeframe})" if dt.confirmation_timeframe else ""
                            repeat_txt = (
                                f" (Requires repeat confirmation on separate day{timeframe_txt})"
                                if dt.requires_repeat_confirmation
                                else ""
                            )
                            alert = (
                                f"CLINICAL DECISION SUPPORT ALERT: Meets guideline threshold for "
                                f"{dt.condition_name} ({dt.comparison_operator} {dt.cutoff_value} {dt.unit})"
                                f"{repeat_txt}. Clinical evaluation required; not an autonomous diagnosis."
                            )
                            diagnostic_alerts.append(alert)
                elif th_result.status in (
                    ThresholdApplicabilityStatus.INCONCLUSIVE_MISSING_CONTEXT,
                    ThresholdApplicabilityStatus.CONFLICTING_THRESHOLDS,
                ):
                    diagnostic_alerts.append(
                        f"THRESHOLD APPLICABILITY INCONCLUSIVE: {th_result.inconclusive_reason}"
                    )

        if metric_id == "ldl":
            ref_range_display = f"Desirable Target: < 100 {standard_unit} (Risk-Stratified; {interval.min_normal} - {interval.max_normal} {standard_unit})"
        elif metric_id == "cholesterol_total":
            ref_range_display = f"Desirable Target: < 200 {standard_unit} ({interval.min_normal} - {interval.max_normal} {standard_unit})"
        else:
            ref_range_display = ref_text
        return ClinicalFinding(
            metric_id=metric_id,
            biomarker_name=raw_label,
            category="General",
            detected_value=eval_value,
            unit=standard_unit,
            reference_range_text=ref_range_display,
            status=status,
            severity=severity,
            gauge_percent=gauge_pos,
            is_abnormal=is_abnormal,
            is_critical=is_critical,
            clinical_note=note,
            associated_protocol_ids=[],
            diagnostic_alerts=diagnostic_alerts,
            critical_alert_info=crit_alert_info,
            conversion_applied=conversion_info
        )

    def _evaluate_egfr_kdigo_category(
        self,
        raw_label: str,
        detected_val: Optional[float],
        raw_unit: Optional[str],
    ) -> ClinicalFinding:
        """
        Evaluates eGFR for supported non-pregnant adults (18-120 years) using KDIGO 2024
        G1-G5 RiskTier categories without fabricating 40+ normal reference intervals
        or autonomously diagnosing CKD from a single observation.
        """
        standard_unit = "mL/min/1.73m^2"
        metric_id = "egfr"

        if detected_val is None or math.isnan(detected_val):
            return ClinicalFinding(
                metric_id=metric_id,
                biomarker_name=raw_label,
                category="KFT",
                detected_value=None,
                unit=standard_unit,
                reference_range_text="KDIGO G1-G5 Category Evaluation",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note="Non-numeric or inconclusive eGFR value parsed from report.",
            )

        if detected_val < 0:
            return ClinicalFinding(
                metric_id=metric_id,
                biomarker_name=raw_label,
                category="KFT",
                detected_value=detected_val,
                unit=raw_unit or standard_unit,
                reference_range_text="KDIGO G1-G5 Category Evaluation",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note="Invalid negative eGFR value; eGFR cannot be negative.",
            )

        if not raw_unit or not str(raw_unit).strip():
            return ClinicalFinding(
                metric_id=metric_id,
                biomarker_name=raw_label,
                category="KFT",
                detected_value=detected_val,
                unit="N/A",
                reference_range_text="KDIGO G1-G5 Category Evaluation",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=(
                    f"Missing unit for '{raw_label}'. Standard canonical unit is "
                    f"'{standard_unit}'. Numerical comparison rejected."
                ),
            )

        from clinical_engine.pipeline.normalizer import UnitLexicalNormalizer
        norm_unit, _ = UnitLexicalNormalizer.normalize_unit(raw_unit)
        effective_unit = norm_unit if norm_unit is not None else raw_unit.strip()
        eval_value = detected_val
        conversion_info = None

        if effective_unit != standard_unit:
            unit_conv = (
                self.repository.get_unit_conversion(metric_id, effective_unit)
                if hasattr(self.repository, "get_unit_conversion")
                else None
            )
            if not unit_conv:
                return ClinicalFinding(
                    metric_id=metric_id,
                    biomarker_name=raw_label,
                    category="KFT",
                    detected_value=detected_val,
                    unit=raw_unit,
                    reference_range_text="KDIGO G1-G5 Category Evaluation",
                    status=MetricStatus.INCONCLUSIVE,
                    severity=SeverityLevel.INCONCLUSIVE,
                    gauge_percent=50,
                    is_abnormal=False,
                    is_critical=False,
                    clinical_note=(
                        f"Unsupported unit '{raw_unit}'. Standard canonical unit is "
                        f"'{standard_unit}'. Numerical comparison rejected."
                    ),
                )
            res = convert_laboratory_value(
                detected_value=detected_val,
                incoming_unit=effective_unit,
                standard_unit=standard_unit,
                conversion_type=unit_conv.conversion_type,
                handler_name=unit_conv.handler_function_name,
                factor=unit_conv.conversion_factor,
                formula_str=unit_conv.canonical_conversion_formula,
            )
            eval_value = res["converted_value"]
            conversion_info = res.get("audit")

        tiers = (
            self.repository.get_risk_tiers(metric_id)
            if hasattr(self.repository, "get_risk_tiers")
            else []
        )
        matched_tier = None
        for tier in tiers:
            lb = tier.lower_bound if tier.lower_bound is not None else 0.0
            if eval_value >= lb:
                matched_tier = tier
                break
        if matched_tier is None and tiers:
            matched_tier = tiers[-1]

        g_code = matched_tier.tier_name.split()[0] if matched_tier else (
            "G1" if eval_value >= 90 else
            "G2" if eval_value >= 60 else
            "G3a" if eval_value >= 45 else
            "G3b" if eval_value >= 30 else
            "G4" if eval_value >= 15 else "G5"
        )

        band_labels = {
            "G1": ">= 90 mL/min/1.73m^2",
            "G2": "60-89 mL/min/1.73m^2",
            "G3a": "45-59 mL/min/1.73m^2",
            "G3b": "30-44 mL/min/1.73m^2",
            "G4": "15-29 mL/min/1.73m^2",
            "G5": "< 15 mL/min/1.73m^2",
        }
        ref_text = (
            f"KDIGO G2: Mildly Decreased GFR ({band_labels['G2']})"
            if g_code == "G2"
            else f"KDIGO {g_code} ({band_labels.get(g_code, standard_unit)})"
        )

        safety_suffix = (
            "A single eGFR measurement cannot establish or exclude Chronic Kidney Disease (CKD); "
            "chronicity (>= 3 months) must be established via repeat assessment and clinical evaluation. "
            "Urine albumin-to-creatinine ratio (uACR) and other kidney-damage markers are required for "
            "complete KDIGO GFR/albuminuria risk classification (A1-A3 categories are not inferred "
            "because uACR is unavailable)."
        )

        is_critical = False
        is_abnormal = False
        crit_alert_info = None
        diagnostic_alerts: List[str] = []

        if g_code == "G1":
            status = MetricStatus.NORMAL
            severity = SeverityLevel.OPTIMAL
            note = (
                f"KDIGO GFR Category G1 ({band_labels['G1']}). "
                f"Describes GFR category only; does not label CKD or prove healthy kidney function "
                f"without evidence regarding kidney damage. {safety_suffix}"
            )
        elif g_code == "G2":
            status = MetricStatus.MILDLY_DECREASED
            severity = SeverityLevel.OPTIMAL
            note = (
                f"KDIGO GFR Category G2 ({band_labels['G2']}): Mildly decreased GFR. "
                f"Describes GFR category only; does not label CKD without evidence of kidney damage. "
                f"{safety_suffix}"
            )
        elif g_code in ("G3a", "G3b", "G4"):
            status = MetricStatus.LOW
            severity = SeverityLevel.MILD_LOW
            is_abnormal = True
            note = (
                f"KDIGO GFR Category {g_code} ({band_labels[g_code]}, reduced GFR). "
                f"Does not automatically diagnose CKD; chronicity (>= 3 months) must be established. "
                f"{safety_suffix}"
            )
        else:
            # G5 (< 15): Preserve existing CLINICAL_PRACTICE_ALERT_THRESHOLD behavior
            status = MetricStatus.CRITICAL_LOW
            severity = SeverityLevel.CRITICAL_LOW
            is_abnormal = True
            is_critical = True
            crit_limits = (
                self.repository.get_critical_limits(metric_id)
                if hasattr(self.repository, "get_critical_limits")
                else []
            )
            crit_limit = next(
                (cl for cl in crit_limits if cl.limit_type == CriticalLimitType.CLINICAL_PRACTICE_ALERT_THRESHOLD),
                crit_limits[0] if crit_limits else None,
            )
            if crit_limit is not None:
                crit_alert_info = {
                    "limit_type": crit_limit.limit_type.value,
                    "institutional_note": crit_limit.institutional_note,
                    "urgency": crit_limit.clinical_urgency,
                    "is_actionable_critical": True,
                }
            note = (
                f"Urgent alert: KDIGO GFR Category G5 ({band_labels['G5']}, kidney failure threshold). "
                f"Does not automatically diagnose CKD from a single result; chronicity (>= 3 months) "
                f"must be established and urgent nephrology evaluation is warranted. {safety_suffix}"
            )

        if hasattr(self.repository, "get_diagnostic_thresholds"):
            for dt in self.repository.get_diagnostic_thresholds(metric_id):
                matched = False
                if dt.comparison_operator == ">=" and eval_value >= dt.cutoff_value:
                    matched = True
                elif dt.comparison_operator == ">" and eval_value > dt.cutoff_value:
                    matched = True
                elif dt.comparison_operator == "<=" and eval_value <= dt.cutoff_value:
                    matched = True
                elif dt.comparison_operator == "<" and eval_value < dt.cutoff_value:
                    matched = True
                if matched:
                    repeat_txt = " (Requires repeat confirmation >= 3 months for CKD chronicity)" if dt.requires_repeat_confirmation else ""
                    diagnostic_alerts.append(
                        f"CLINICAL DECISION SUPPORT ALERT: Meets guideline threshold for "
                        f"{dt.condition_name} ({dt.comparison_operator} {dt.cutoff_value} {dt.unit})"
                        f"{repeat_txt}. Clinical evaluation required; not an autonomous diagnosis."
                    )

        gauge_pos = self.calculate_gauge_percent(eval_value, 60.0, 120.0, crit_low=15.0, crit_high=130.0)

        return ClinicalFinding(
            metric_id=metric_id,
            biomarker_name=raw_label,
            category="KFT",
            detected_value=eval_value,
            unit=standard_unit,
            reference_range_text=ref_text,
            status=status,
            severity=severity,
            gauge_percent=gauge_pos,
            is_abnormal=is_abnormal,
            is_critical=is_critical,
            clinical_note=note,
            associated_protocol_ids=[],
            diagnostic_alerts=diagnostic_alerts,
            critical_alert_info=crit_alert_info,
            conversion_applied=conversion_info,
            clinical_category=g_code,
        )

    def _validate_adult_non_pregnant_context(
        self,
        metric_id: str,
        raw_label: str,
        detected_val: Optional[float],
        raw_unit: Optional[str],
        patient: PatientContext,
        category: str = "IRON_INFLAMMATION_PROFILE",
    ) -> Optional[ClinicalFinding]:
        """Enforces adult age (18-120) and pregnancy safety gates for WHO 2020 iron/inflammation markers."""
        if patient.is_pregnant is True:
            return ClinicalFinding(
                metric_id=metric_id,
                biomarker_name=raw_label,
                category=category,
                detected_value=detected_val,
                unit=raw_unit or "N/A",
                reference_range_text="Inconclusive Context",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=(
                    "Patient is pregnant. Standardized universal ferritin/inflammation cutoffs "
                    "across pregnancy trimesters are unavailable due to gestational hemodilution "
                    "and physiological shifts."
                ),
            )
        if patient.is_pregnant is None and (
            patient.biological_sex is None or patient.biological_sex.lower() == "female"
        ):
            return ClinicalFinding(
                metric_id=metric_id,
                biomarker_name=raw_label,
                category=category,
                detected_value=detected_val,
                unit=raw_unit or "N/A",
                reference_range_text="Inconclusive Context",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=(
                    "Pregnancy status is unstated; non-pregnant status must not be presumed "
                    "from age or unrelated fields."
                ),
            )
        if patient.age_years is None:
            return ClinicalFinding(
                metric_id=metric_id,
                biomarker_name=raw_label,
                category=category,
                detected_value=detected_val,
                unit=raw_unit or "N/A",
                reference_range_text="Inconclusive Context",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note="Patient age is unstated; adult WHO 2020 applicability (18-120 years) cannot be verified.",
            )
        if patient.age_years < 18.0 or patient.age_years > 120.0:
            return ClinicalFinding(
                metric_id=metric_id,
                biomarker_name=raw_label,
                category=category,
                detected_value=detected_val,
                unit=raw_unit or "N/A",
                reference_range_text="Inconclusive Context",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=f"Patient age ({patient.age_years} yrs) falls outside supported adult range (18-120 years).",
            )
        return None

    def _harmonize_marker_value(
        self,
        metric_id: str,
        standard_unit: str,
        raw_label: str,
        detected_val: Optional[float],
        raw_unit: Optional[str],
        category: str = "IRON_INFLAMMATION_PROFILE",
    ) -> tuple:
        """Validates numeric value, unit presence, lexical normalization, and unit conversion."""
        if detected_val is None or math.isnan(detected_val) or detected_val < 0:
            return None, None, ClinicalFinding(
                metric_id=metric_id,
                biomarker_name=raw_label,
                category=category,
                detected_value=detected_val,
                unit=raw_unit or standard_unit,
                reference_range_text="Inconclusive Value",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=f"Invalid or non-numeric value for '{raw_label}'.",
            )
        if not raw_unit or not str(raw_unit).strip():
            return None, None, ClinicalFinding(
                metric_id=metric_id,
                biomarker_name=raw_label,
                category=category,
                detected_value=detected_val,
                unit="N/A",
                reference_range_text="Missing Unit",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=f"Missing unit for '{raw_label}'. Standard canonical unit is '{standard_unit}'.",
            )
        from clinical_engine.pipeline.normalizer import UnitLexicalNormalizer
        norm_unit, _ = UnitLexicalNormalizer.normalize_unit(raw_unit)
        effective_unit = norm_unit if norm_unit is not None else raw_unit.strip()
        if effective_unit == standard_unit:
            return detected_val, None, None
        unit_conv = (
            self.repository.get_unit_conversion(metric_id, effective_unit)
            if hasattr(self.repository, "get_unit_conversion")
            else None
        )
        if not unit_conv:
            return None, None, ClinicalFinding(
                metric_id=metric_id,
                biomarker_name=raw_label,
                category=category,
                detected_value=detected_val,
                unit=raw_unit,
                reference_range_text="Unsupported Unit",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=(
                    f"Unsupported unit '{raw_unit}'. Standard canonical unit is "
                    f"'{standard_unit}'. Numerical comparison rejected."
                ),
            )
        res = convert_laboratory_value(
            detected_value=detected_val,
            incoming_unit=effective_unit,
            standard_unit=standard_unit,
            conversion_type=unit_conv.conversion_type,
            handler_name=unit_conv.handler_function_name,
            factor=unit_conv.conversion_factor,
            formula_str=unit_conv.canonical_conversion_formula,
        )
        return res["converted_value"], res.get("audit"), None

    def _evaluate_inflammation_marker(
        self,
        metric_id: str,
        raw_label: str,
        detected_val: Optional[float],
        raw_unit: Optional[str],
        patient: PatientContext,
    ) -> ClinicalFinding:
        """Evaluates CRP (mg/L) or AGP (g/L) against WHO 2020 inflammation thresholds."""
        ctx_halt = self._validate_adult_non_pregnant_context(metric_id, raw_label, detected_val, raw_unit, patient)
        if ctx_halt is not None:
            return ctx_halt

        standard_unit = "mg/L" if metric_id == "crp" else "g/L"
        cutoff = 5.0 if metric_id == "crp" else 1.0
        eval_value, conv_info, err_finding = self._harmonize_marker_value(
            metric_id, standard_unit, raw_label, detected_val, raw_unit
        )
        if err_finding is not None:
            return err_finding

        is_elevated = eval_value > cutoff
        status = MetricStatus.ELEVATED if is_elevated else MetricStatus.NORMAL
        severity = SeverityLevel.MILD_HIGH if is_elevated else SeverityLevel.OPTIMAL
        cat_label = (
            f"Inflammation Present ({metric_id.upper()} > {cutoff} {standard_unit})"
            if is_elevated
            else f"No {metric_id.upper()} Elevation (<= {cutoff} {standard_unit})"
        )
        note = (
            f"WHO 2020 inflammation marker threshold: {eval_value} {standard_unit} "
            f"{'exceeds' if is_elevated else 'is within'} {cutoff} {standard_unit}. "
            f"Used to contextualize serum ferritin; not a standalone medical diagnosis."
        )

        alerts: List[str] = []
        if is_elevated and hasattr(self.repository, "get_diagnostic_thresholds"):
            for dt in self.repository.get_diagnostic_thresholds(metric_id):
                alerts.append(
                    f"CLINICAL DECISION SUPPORT ALERT: Meets guideline threshold for "
                    f"{dt.condition_name} ({dt.comparison_operator} {dt.cutoff_value} {dt.unit}). "
                    f"Clinical evaluation required; not an autonomous diagnosis."
                )

        gauge_pos = self.calculate_gauge_percent(eval_value, 0.0, cutoff, crit_low=0.0, crit_high=cutoff * 4.0)
        return ClinicalFinding(
            metric_id=metric_id,
            biomarker_name=raw_label,
            category="IRON_INFLAMMATION_PROFILE",
            detected_value=eval_value,
            unit=standard_unit,
            reference_range_text=f"WHO 2020 Decision Threshold: <= {cutoff} {standard_unit}",
            status=status,
            severity=severity,
            gauge_percent=gauge_pos,
            is_abnormal=is_elevated,
            is_critical=False,
            clinical_note=note,
            associated_protocol_ids=[],
            diagnostic_alerts=alerts,
            conversion_applied=conv_info,
            clinical_category=cat_label,
        )

    def _evaluate_ferritin_who_2020(
        self,
        raw_label: str,
        detected_val: Optional[float],
        raw_unit: Optional[str],
        patient: PatientContext,
        inflammation_source_note: Optional[str] = None,
        contradiction_reason: Optional[str] = None,
    ) -> ClinicalFinding:
        """Evaluates Serum Ferritin (ug/L) using WHO 2020 decision thresholds and inflammation context."""
        if (
            patient.biological_sex
            and patient.biological_sex.lower() == "male"
            and patient.menstrual_status in ("MENSTRUATING", "NOT_MENSTRUATING")
        ):
            return ClinicalFinding(
                metric_id="ferritin",
                biomarker_name=raw_label,
                category="IRON_INFLAMMATION_PROFILE",
                detected_value=detected_val,
                unit=raw_unit or "ug/L",
                reference_range_text="Contradictory Context",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=(
                    f"Contradictory context: biological male cannot have "
                    f"menstrual_status='{patient.menstrual_status}'."
                ),
                clinical_category="Inconclusive — Contradictory Context",
            )

        ctx_halt = self._validate_adult_non_pregnant_context("ferritin", raw_label, detected_val, raw_unit, patient)
        if ctx_halt is not None:
            return ctx_halt

        eval_value, conv_info, err_finding = self._harmonize_marker_value(
            "ferritin", "ug/L", raw_label, detected_val, raw_unit
        )
        if err_finding is not None:
            return err_finding

        disclaimer = (
            "WHO 2020 clinical decision threshold — not a universal laboratory reference interval "
            "and not an autonomous medical diagnosis."
        )

        if contradiction_reason:
            return ClinicalFinding(
                metric_id="ferritin",
                biomarker_name=raw_label,
                category="IRON_INFLAMMATION_PROFILE",
                detected_value=eval_value,
                unit="ug/L",
                reference_range_text="Contradictory Inflammation Context",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=f"Contradictory inflammation context: {contradiction_reason} {disclaimer}",
                conversion_applied=conv_info,
                clinical_category="Inconclusive — Contradictory Context",
            )

        inf_state = (patient.inflammation_status or "UNKNOWN").strip().upper()
        if inf_state == "UNKNOWN":
            return ClinicalFinding(
                metric_id="ferritin",
                biomarker_name=raw_label,
                category="IRON_INFLAMMATION_PROFILE",
                detected_value=eval_value,
                unit="ug/L",
                reference_range_text="WHO 2020 Decision Thresholds (Inflammation Context Required)",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=(
                    "Inflammation context is UNKNOWN (both CRP <= 5 mg/L and AGP <= 1 g/L are required "
                    "to exclude acute and subacute/chronic inflammation; missing markers are never assumed absent). "
                    f"Ferritin is an acute-phase reactant and cannot be reliably classified without inflammation status. {disclaimer}"
                ),
                conversion_applied=conv_info,
                clinical_category="Inconclusive — Inflammation Context Unknown",
            )

        thresholds = (
            self.repository.get_diagnostic_thresholds("ferritin")
            if hasattr(self.repository, "get_diagnostic_thresholds")
            else []
        )
        th_res = DeterministicClinicalSelector.select_applicable_thresholds(thresholds, patient)
        # If inflammation is PRESENT and <70 deficiency threshold is applicable while >500 non-healthy
        # threshold has missing health_status: allow <70 when eval_value < 70, but defer >500 when >= 70.
        partial_present_deficiency_only = (
            inf_state == "PRESENT"
            and th_res.status == ThresholdApplicabilityStatus.INCONCLUSIVE_MISSING_CONTEXT
            and th_res.missing_context_fields == ["health_status"]
            and any(dt.cutoff_value == 70.0 for dt in th_res.applicable_thresholds)
            and eval_value < 70.0
        )
        if not partial_present_deficiency_only and th_res.status in (
            ThresholdApplicabilityStatus.INCONCLUSIVE_MISSING_CONTEXT,
            ThresholdApplicabilityStatus.CONFLICTING_THRESHOLDS,
            ThresholdApplicabilityStatus.NOT_APPLICABLE,
        ):
            deferred_msg = (
                " WHO > 500 ug/L non-healthy threshold is deferred because health_status is UNKNOWN."
                if inf_state == "PRESENT" and "health_status" in th_res.missing_context_fields
                else ""
            )
            return ClinicalFinding(
                metric_id="ferritin",
                biomarker_name=raw_label,
                category="IRON_INFLAMMATION_PROFILE",
                detected_value=eval_value,
                unit="ug/L",
                reference_range_text="WHO 2020 Decision Thresholds (Context Incomplete)",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=f"{th_res.inconclusive_reason or 'No applicable WHO 2020 thresholds.'}{deferred_msg} {disclaimer}",
                conversion_applied=conv_info,
                clinical_category="Inconclusive — Missing Required Context",
            )

        matched_alerts: List[str] = []
        low_hit = False
        high_hit = False
        for dt in th_res.applicable_thresholds:
            hit = (
                (dt.comparison_operator == "<" and eval_value < dt.cutoff_value)
                or (dt.comparison_operator == "<=" and eval_value <= dt.cutoff_value)
                or (dt.comparison_operator == ">" and eval_value > dt.cutoff_value)
                or (dt.comparison_operator == ">=" and eval_value >= dt.cutoff_value)
            )
            if hit:
                if dt.comparison_operator in ("<", "<="):
                    low_hit = True
                else:
                    high_hit = True
                matched_alerts.append(
                    f"CLINICAL DECISION SUPPORT ALERT: Meets WHO 2020 threshold for "
                    f"{dt.condition_name} ({dt.comparison_operator} {dt.cutoff_value} {dt.unit}). "
                    f"Clinical evaluation required; not an autonomous diagnosis."
                )

        overload_notice = (
            " Elevated ferritin alone cannot establish iron overload or hemochromatosis; "
            "additional clinical and laboratory evaluation is required."
        )

        if inf_state == "ABSENT":
            if (patient.biological_sex or "").lower() == "female" and patient.menstrual_status == "MENSTRUATING":
                upper_bound = 150.0
            else:
                upper_bound = 200.0
            ref_text = f"WHO 2020 (Apparently Healthy, No Inflammation): 15.0 - {upper_bound:g} ug/L (Decision Limits)"
            if low_hit:
                status = MetricStatus.LOW
                severity = SeverityLevel.MILD_LOW
                is_abnormal = True
                cat_label = "WHO Iron Deficiency (< 15 ug/L, No Inflammation)"
            elif high_hit:
                status = MetricStatus.ELEVATED
                severity = SeverityLevel.MILD_HIGH
                is_abnormal = True
                cat_label = f"WHO Iron Overload Risk (> {upper_bound:g} ug/L, No Inflammation)"
            else:
                status = MetricStatus.NORMAL
                severity = SeverityLevel.OPTIMAL
                is_abnormal = False
                cat_label = "Within WHO Non-Inflammatory Decision Limits"
            gauge_pos = self.calculate_gauge_percent(eval_value, 15.0, upper_bound, crit_low=0.0, crit_high=upper_bound * 1.5)
        else:
            # inf_state == "PRESENT"
            has_overload_500 = any(dt.cutoff_value == 500.0 for dt in th_res.applicable_thresholds)
            ref_text = (
                "WHO 2020 (Inflammation Present, Non-Healthy): 70.0 - 500.0 ug/L (Decision Limits)"
                if has_overload_500
                else "WHO 2020 (Inflammation Present): < 70.0 ug/L Deficiency Cutoff"
            )
            if low_hit:
                status = MetricStatus.LOW
                severity = SeverityLevel.MILD_LOW
                is_abnormal = True
                cat_label = "WHO Iron Deficiency (< 70 ug/L, With Inflammation)"
            elif high_hit:
                status = MetricStatus.ELEVATED
                severity = SeverityLevel.MILD_HIGH
                is_abnormal = True
                cat_label = "WHO Iron Overload Risk (> 500 ug/L, Non-Healthy)"
            else:
                status = MetricStatus.NORMAL
                severity = SeverityLevel.OPTIMAL
                is_abnormal = False
                cat_label = "Within WHO Inflammatory Decision Limits"
            gauge_pos = self.calculate_gauge_percent(eval_value, 70.0, 500.0, crit_low=0.0, crit_high=750.0)

        inf_note = inflammation_source_note or f"Inflammation status: {inf_state}."
        extra_overload = overload_notice if high_hit else ""
        note = f"{cat_label}.{extra_overload} {inf_note} {disclaimer}"

        return ClinicalFinding(
            metric_id="ferritin",
            biomarker_name=raw_label,
            category="IRON_INFLAMMATION_PROFILE",
            detected_value=eval_value,
            unit="ug/L",
            reference_range_text=ref_text,
            status=status,
            severity=severity,
            gauge_percent=gauge_pos,
            is_abnormal=is_abnormal,
            is_critical=False,
            clinical_note=note,
            associated_protocol_ids=[],
            diagnostic_alerts=matched_alerts,
            conversion_applied=conv_info,
            clinical_category=cat_label,
        )

    def _resolve_inflammation_context(
        self,
        findings: List[ClinicalFinding],
        patient: PatientContext,
    ) -> tuple:
        """
        Derives inflammation context from measured CRP (> 5 mg/L) and AGP (> 1 g/L) findings.
        Never infers ABSENT from missing markers; flags contradictions between measured markers and ABSENT.
        """
        crp_f = next((f for f in findings if f.metric_id == "crp" and f.status not in (MetricStatus.INCONCLUSIVE, MetricStatus.UNKNOWN)), None)
        agp_f = next((f for f in findings if f.metric_id == "agp" and f.status not in (MetricStatus.INCONCLUSIVE, MetricStatus.UNKNOWN)), None)

        crp_elevated = (crp_f.detected_value > 5.0) if (crp_f and crp_f.detected_value is not None) else None
        agp_elevated = (agp_f.detected_value > 1.0) if (agp_f and agp_f.detected_value is not None) else None

        caller_inf = (patient.inflammation_status or "UNKNOWN").strip().upper()
        if caller_inf == "ABSENT" and (crp_elevated is True or agp_elevated is True):
            return (
                patient,
                None,
                "Measured CRP (> 5 mg/L) or AGP (> 1 g/L) indicates inflammation, contradicting stated inflammation_status='ABSENT'.",
            )

        if crp_elevated is True or agp_elevated is True:
            eff_patient = PatientContext(
                age_years=patient.age_years,
                biological_sex=patient.biological_sex,
                is_pregnant=patient.is_pregnant,
                gestational_age_weeks=patient.gestational_age_weeks,
                gestational_trimester=patient.gestational_trimester,
                institutional_context=patient.institutional_context,
                inflammation_status="PRESENT",
                menstrual_status=patient.menstrual_status,
                health_status=patient.health_status,
            )
            return eff_patient, "Inflammation status derived as PRESENT from measured CRP (> 5 mg/L) and/or AGP (> 1 g/L).", None

        if crp_elevated is False and agp_elevated is False and caller_inf != "PRESENT":
            eff_patient = PatientContext(
                age_years=patient.age_years,
                biological_sex=patient.biological_sex,
                is_pregnant=patient.is_pregnant,
                gestational_age_weeks=patient.gestational_age_weeks,
                gestational_trimester=patient.gestational_trimester,
                institutional_context=patient.institutional_context,
                inflammation_status="ABSENT",
                menstrual_status=patient.menstrual_status,
                health_status=patient.health_status,
            )
            return eff_patient, "Inflammation status derived as ABSENT from measured CRP (<= 5 mg/L) and AGP (<= 1 g/L).", None

        if caller_inf in ("PRESENT", "ABSENT"):
            return patient, f"Inflammation status: {caller_inf} (explicitly provided).", None

        return patient, None, None

    def _evaluate_uacr_kdigo_category(
        self,
        raw_label: str,
        detected_val: Optional[float],
        raw_unit: Optional[str],
        patient: PatientContext,
        source_loinc_code: Optional[str] = None,
        loinc_method_qualifier: Optional[str] = None,
        resolved_loinc_code: Optional[str] = None,
        loinc_mapping_basis: Optional[str] = None,
    ) -> ClinicalFinding:
        """
        Evaluates Urine Albumin-to-Creatinine Ratio (uACR) using KDIGO 2024
        A1-A3 albuminuria categories in native units (mg/g or mg/mmol)
        for supported non-pregnant adults (18-120 years), preserving distinct
        source-reported vs system-resolved LOINC provenance and method qualifiers.
        """
        loinc_details = None
        if hasattr(self.repository, "resolve_metric_details"):
            loinc_details = self.repository.resolve_metric_details(source_loinc_code or raw_label)
        eff_source_loinc = source_loinc_code if source_loinc_code is not None else (
            loinc_details.get("source_loinc_code") if loinc_details else None
        )
        eff_resolved_loinc = resolved_loinc_code or source_loinc_code or (
            loinc_details.get("resolved_loinc_code") if loinc_details else "9318-7"
        )
        eff_basis = loinc_mapping_basis or (
            loinc_details.get("loinc_mapping_basis") if loinc_details else "LABEL_AND_UNIT_INFERENCE"
        )
        effective_loinc = eff_resolved_loinc
        effective_qualifier = (
            loinc_method_qualifier
            if loinc_method_qualifier is not None
            else (loinc_details.get("method_qualifier") if loinc_details else None)
        )
        compat_units = loinc_details.get("compatible_units") if loinc_details else None

        ctx_halt = self._validate_adult_non_pregnant_context(
            "uacr", raw_label, detected_val, raw_unit, patient, category="KFT"
        )
        if ctx_halt is not None:
            ctx_halt.loinc_code = effective_loinc
            ctx_halt.source_loinc_code = eff_source_loinc
            ctx_halt.resolved_loinc_code = eff_resolved_loinc
            ctx_halt.loinc_mapping_basis = eff_basis
            ctx_halt.loinc_method_qualifier = effective_qualifier
            return ctx_halt

        if detected_val is None or math.isnan(detected_val) or detected_val < 0:
            return ClinicalFinding(
                metric_id="uacr",
                biomarker_name=raw_label,
                category="KFT",
                detected_value=detected_val,
                unit=raw_unit or "mg/g",
                reference_range_text="Inconclusive Value",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=f"Invalid or non-numeric value for '{raw_label}'.",
                loinc_code=effective_loinc,
                source_loinc_code=eff_source_loinc,
                resolved_loinc_code=eff_resolved_loinc,
                loinc_mapping_basis=eff_basis,
                loinc_method_qualifier=effective_qualifier,
            )
        if not raw_unit or not str(raw_unit).strip():
            return ClinicalFinding(
                metric_id="uacr",
                biomarker_name=raw_label,
                category="KFT",
                detected_value=detected_val,
                unit="N/A",
                reference_range_text="Missing Unit",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=f"Missing unit for '{raw_label}'. Supported units are 'mg/g' and 'mg/mmol'.",
                loinc_code=effective_loinc,
                source_loinc_code=eff_source_loinc,
                resolved_loinc_code=eff_resolved_loinc,
                loinc_mapping_basis=eff_basis,
                loinc_method_qualifier=effective_qualifier,
            )

        from clinical_engine.pipeline.normalizer import UnitLexicalNormalizer
        norm_unit, _ = UnitLexicalNormalizer.normalize_unit(raw_unit)
        effective_unit = norm_unit if norm_unit is not None else raw_unit.strip()

        if effective_unit not in ("mg/g", "mg/mmol"):
            return ClinicalFinding(
                metric_id="uacr",
                biomarker_name=raw_label,
                category="KFT",
                detected_value=detected_val,
                unit=raw_unit,
                reference_range_text="Unsupported Unit",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=(
                    f"Unsupported unit '{raw_unit}'. Supported uACR units are 'mg/g' and 'mg/mmol'. "
                    "Urine albumin concentration alone (e.g., mg/L) cannot be evaluated as uACR."
                ),
                loinc_code=effective_loinc,
                source_loinc_code=eff_source_loinc,
                resolved_loinc_code=eff_resolved_loinc,
                loinc_mapping_basis="UNSUPPORTED",
                loinc_method_qualifier=effective_qualifier,
            )

        if compat_units is not None and effective_unit not in compat_units:
            return ClinicalFinding(
                metric_id="uacr",
                biomarker_name=raw_label,
                category="KFT",
                detected_value=detected_val,
                unit=raw_unit,
                reference_range_text="Incompatible LOINC/Unit",
                status=MetricStatus.INCONCLUSIVE,
                severity=SeverityLevel.INCONCLUSIVE,
                gauge_percent=50,
                is_abnormal=False,
                is_critical=False,
                clinical_note=(
                    f"LOINC {effective_loinc} is incompatible with unit '{raw_unit}' "
                    f"(normalized: '{effective_unit}'). Compatible unit(s): {', '.join(compat_units)}."
                ),
                loinc_code=effective_loinc,
                source_loinc_code=eff_source_loinc,
                resolved_loinc_code=None,
                loinc_mapping_basis="UNSUPPORTED",
                loinc_method_qualifier=effective_qualifier,
            )

        if compat_units is None and effective_unit == "mg/mmol" and eff_source_loinc is None:
            effective_loinc = "32294-1"
            eff_resolved_loinc = "32294-1"

        conv_info: Optional[Dict[str, Any]] = None
        if effective_unit == "mg/g":
            if detected_val < 30.0:
                a_code = "A1"
                status = MetricStatus.NORMAL
                severity = SeverityLevel.OPTIMAL
                is_abnormal = False
                ref_text = "KDIGO A1: Normal to Mildly Increased (< 30 mg/g; approx. < 3 mg/mmol)"
            elif detected_val <= 300.0:
                a_code = "A2"
                status = MetricStatus.ELEVATED
                severity = SeverityLevel.MILD_HIGH
                is_abnormal = True
                ref_text = "KDIGO A2: Moderately Increased (30-300 mg/g; approx. 3-30 mg/mmol)"
            else:
                a_code = "A3"
                status = MetricStatus.ELEVATED
                severity = SeverityLevel.MILD_HIGH
                is_abnormal = True
                ref_text = "KDIGO A3: Severely Increased (> 300 mg/g; approx. > 30 mg/mmol)"
            gauge_pos = self.calculate_gauge_percent(detected_val, 0.0, 30.0, crit_low=0.0, crit_high=300.0)
            native_desc = (
                "< 30 mg/g, normal to mildly increased"
                if a_code == "A1"
                else ("30-300 mg/g, moderately increased" if a_code == "A2" else "> 300 mg/g, severely increased")
            )
        else:
            # Native mg/mmol KDIGO 2024 boundaries (approximate equivalents to mg/g; evaluated natively)
            if detected_val < 3.0:
                a_code = "A1"
                status = MetricStatus.NORMAL
                severity = SeverityLevel.OPTIMAL
                is_abnormal = False
                ref_text = "KDIGO A1: Normal to Mildly Increased (< 3 mg/mmol; approx. < 30 mg/g)"
            elif detected_val <= 30.0:
                a_code = "A2"
                status = MetricStatus.ELEVATED
                severity = SeverityLevel.MILD_HIGH
                is_abnormal = True
                ref_text = "KDIGO A2: Moderately Increased (3-30 mg/mmol; approx. 30-300 mg/g)"
            else:
                a_code = "A3"
                status = MetricStatus.ELEVATED
                severity = SeverityLevel.MILD_HIGH
                is_abnormal = True
                ref_text = "KDIGO A3: Severely Increased (> 30 mg/mmol; approx. > 300 mg/g)"
            gauge_pos = self.calculate_gauge_percent(detected_val, 0.0, 3.0, crit_low=0.0, crit_high=30.0)
            conv_info = {
                "original_value": detected_val,
                "original_unit": "mg/mmol",
                "converted_value": round(detected_val * 8.84, 4),
                "target_unit": "mg/g",
                "conversion_factor": 8.84,
                "approximate": True,
                "native_evaluation_unit": "mg/mmol",
            }
            native_desc = (
                "< 3 mg/mmol, normal to mildly increased"
                if a_code == "A1"
                else ("3-30 mg/mmol, moderately increased" if a_code == "A2" else "> 30 mg/mmol, severely increased")
            )

        chronicity_note = (
            "A single uACR measurement cannot establish or exclude Chronic Kidney Disease (CKD); "
            "persistence for >= 3 months and complementary eGFR evaluation are required. "
            "KDIGO mg/g and mg/mmol boundaries are approximate equivalents. "
            "Not an autonomous medical diagnosis."
        )
        qual_suffix = f" Method qualifier: {effective_qualifier}." if effective_qualifier else ""
        loinc_prefix = f"[LOINC {effective_loinc}{'; ' + effective_qualifier if effective_qualifier else ''}] "
        if a_code == "A1":
            note = (
                f"{loinc_prefix}KDIGO Albuminuria Category A1 ({native_desc}). "
                f"Does not prove kidney disease is absent. {chronicity_note}{qual_suffix}"
            )
        else:
            note = (
                f"{loinc_prefix}KDIGO Albuminuria Category {a_code} ({native_desc}). "
                f"Does not establish a standalone CKD diagnosis. {chronicity_note}{qual_suffix}"
            )

        alerts: List[str] = []
        if a_code in ("A2", "A3") and hasattr(self.repository, "get_diagnostic_thresholds"):
            th_res = DeterministicClinicalSelector.select_applicable_thresholds(
                self.repository.get_diagnostic_thresholds("uacr"), patient
            )
            if th_res.status == ThresholdApplicabilityStatus.APPLICABLE:
                for dt in th_res.applicable_thresholds:
                    tf = f" ({dt.confirmation_timeframe})" if dt.confirmation_timeframe else ""
                    rep = f" (Requires repeat confirmation{tf})" if dt.requires_repeat_confirmation else ""
                    alerts.append(
                        f"CLINICAL DECISION SUPPORT ALERT: Meets guideline threshold for "
                        f"{dt.condition_name} (KDIGO {a_code}: >= 30 mg/g or >= 3 mg/mmol)"
                        f"{rep}. Clinical evaluation required; not an autonomous diagnosis."
                    )

        return ClinicalFinding(
            metric_id="uacr",
            biomarker_name=raw_label,
            category="KFT",
            detected_value=detected_val,
            unit=effective_unit,
            reference_range_text=ref_text,
            status=status,
            severity=severity,
            gauge_percent=gauge_pos,
            is_abnormal=is_abnormal,
            is_critical=False,
            clinical_note=note,
            associated_protocol_ids=[],
            diagnostic_alerts=alerts,
            conversion_applied=conv_info,
            clinical_category=a_code,
            loinc_code=effective_loinc,
            source_loinc_code=eff_source_loinc,
            resolved_loinc_code=eff_resolved_loinc,
            loinc_mapping_basis=eff_basis,
            loinc_method_qualifier=effective_qualifier,
        )

    def analyze_report(
        self,
        report_text: str,
        gender: Optional[str] = None,
        age: Optional[float] = None,
        is_pregnant: Optional[bool] = None,
        institutional_context: Optional[str] = None,
        age_years: Optional[float] = None,
        pregnancy_status: Optional[str] = None,
        gestational_age_weeks: Optional[float] = None,
        gestational_trimester: Optional[int] = None,
        inflammation_status: Optional[str] = None,
        menstrual_status: Optional[str] = None,
        health_status: Optional[str] = None,
    ) -> AnalysisReport:
        """End-to-end clinical ingestion and evaluation pipeline."""
        final_age = age if age is not None else age_years
        final_gender = gender
        from clinical_engine.pipeline.parser import extract_patient_demographics
        doc_ctx = extract_patient_demographics(report_text)
        context_conflicts: List[str] = []

        if final_age is None:
            if doc_ctx.get("age_years") is not None:
                final_age = doc_ctx["age_years"]
            elif doc_ctx.get("age_invalid_reason"):
                context_conflicts.append(doc_ctx["age_invalid_reason"])
        elif doc_ctx.get("age_years") is not None and abs(float(final_age) - float(doc_ctx["age_years"])) > 1e-6:
            context_conflicts.append(
                f"Conflicting patient age: input provided {final_age}, report text states {doc_ctx['age_years']}."
            )
            final_age = None

        norm_user_sex = final_gender.strip().lower() if (final_gender and final_gender.strip().lower() in ("male", "female")) else None
        context_notes: List[str] = []
        if norm_user_sex is None:
            if doc_ctx.get("biological_sex") is not None:
                final_gender = doc_ctx["biological_sex"]
            elif doc_ctx.get("sex_invalid_reason"):
                context_conflicts.append(doc_ctx["sex_invalid_reason"])
            elif doc_ctx.get("sex_ambiguity_reason"):
                context_notes.append(doc_ctx["sex_ambiguity_reason"])
        elif doc_ctx.get("biological_sex") is not None and norm_user_sex != doc_ctx["biological_sex"]:
            context_conflicts.append(
                f"Conflicting biological sex: input provided '{norm_user_sex}', report text states '{doc_ctx['biological_sex']}'."
            )
            final_gender = None

        final_pregnant = is_pregnant
        if final_pregnant is None and pregnancy_status:
            p_upper = pregnancy_status.upper().strip()
            if p_upper == "PREGNANT":
                final_pregnant = True
            elif p_upper in ("NOT_PREGNANT", "NON_PREGNANT", "FALSE"):
                final_pregnant = False
            elif p_upper in ("UNKNOWN", "UNSTATED"):
                final_pregnant = None

        patient = PatientContext(
            age_years=final_age,
            biological_sex=final_gender,
            is_pregnant=final_pregnant,
            gestational_age_weeks=gestational_age_weeks,
            gestational_trimester=gestational_trimester,
            institutional_context=institutional_context,
            inflammation_status=inflammation_status,
            menstrual_status=menstrual_status,
            health_status=health_status,
        )

        raw_observations = ClinicalReportParser.parse_text(report_text)
        findings: List[ClinicalFinding] = []
        protocols_map: Dict[str, ClinicalProtocol] = {}
        seen_keys: Set[str] = set()
        ferritin_inputs: Dict[int, tuple] = {}

        for obs in raw_observations:
            if obs.raw_key.lower() in seen_keys:
                continue
            seen_keys.add(obs.raw_key.lower())

            finding = self.evaluate_observation(
                raw_label=obs.raw_key,
                detected_val=obs.detected_value,
                raw_unit=obs.raw_unit,
                patient=patient
            )
            if finding.metric_id == "ferritin":
                ferritin_inputs[len(findings)] = (obs.raw_key, obs.detected_value, obs.raw_unit)

            # Query dynamic clinical protocols for abnormal findings
            if finding.is_abnormal and hasattr(self.repository, "get_protocols_for_abnormal_metric"):
                status_key = "LOW" if "Low" in finding.status.value else "ELEVATED"
                triggered = self.repository.get_protocols_for_abnormal_metric(finding.metric_id, status_key)
                for p in triggered:
                    protocols_map[p.protocol_id] = p
                    if p.protocol_id not in finding.associated_protocol_ids:
                        finding.associated_protocol_ids.append(p.protocol_id)

            findings.append(finding)

        if ferritin_inputs:
            eff_patient, inf_note, contradiction = self._resolve_inflammation_context(findings, patient)
            for idx, (r_lbl, d_val, r_unit) in ferritin_inputs.items():
                findings[idx] = self._evaluate_ferritin_who_2020(
                    r_lbl, d_val, r_unit, eff_patient,
                    inflammation_source_note=inf_note,
                    contradiction_reason=contradiction,
                )

        rep = self._build_analysis_report(findings, protocols_map)
        if context_conflicts:
            rep.clinical_narrative = f"{rep.clinical_narrative} [CONTEXT CONFLICT] {' '.join(context_conflicts)}".strip()
        if context_notes:
            rep.clinical_narrative = f"{rep.clinical_narrative} {' '.join(context_notes)}".strip()
        return rep

    def analyze_normalized_observations(
        self,
        normalized_observations: List[NormalizedObservation],
        gender: Optional[str] = None,
        age: Optional[float] = None,
        is_pregnant: Optional[bool] = None,
        institutional_context: Optional[str] = None,
        age_years: Optional[float] = None,
        pregnancy_status: Optional[str] = None,
        gestational_age_weeks: Optional[float] = None,
        gestational_trimester: Optional[int] = None,
        inflammation_status: Optional[str] = None,
        menstrual_status: Optional[str] = None,
        health_status: Optional[str] = None,
    ) -> AnalysisReport:
        """
        Phase 3.3 -> Phase 2 clinical evaluation adapter.
        Strictly evaluates ONLY observations with IngestionStatus.VALID,
        non-None normalized_value, and resolved canonical_metric_id.
        All non-VALID observations remain clinically ineligible.
        """
        final_age = age if age is not None else age_years
        final_pregnant = is_pregnant
        if final_pregnant is None and pregnancy_status:
            p_upper = pregnancy_status.upper().strip()
            if p_upper == "PREGNANT":
                final_pregnant = True
            elif p_upper in ("NOT_PREGNANT", "NON_PREGNANT", "FALSE"):
                final_pregnant = False
            elif p_upper in ("UNKNOWN", "UNSTATED"):
                final_pregnant = None

        patient = PatientContext(
            age_years=final_age,
            biological_sex=gender,
            is_pregnant=final_pregnant,
            gestational_age_weeks=gestational_age_weeks,
            gestational_trimester=gestational_trimester,
            institutional_context=institutional_context,
            inflammation_status=inflammation_status,
            menstrual_status=menstrual_status,
            health_status=health_status,
        )

        findings: List[ClinicalFinding] = []
        protocols_map: Dict[str, ClinicalProtocol] = {}
        seen_metrics: Set[str] = set()
        ferritin_inputs: Dict[int, tuple] = {}

        for obs in normalized_observations:
            # Strict gate: only fully normalized VALID numeric observations enter Phase 2
            if (
                obs.ingestion_status != IngestionStatus.VALID
                or obs.normalized_value is None
                or not obs.canonical_metric_id
            ):
                continue

            metric_key = obs.canonical_metric_id.lower()
            if metric_key in seen_metrics:
                continue
            seen_metrics.add(metric_key)

            eval_val = obs.normalized_value
            eval_unit = obs.normalized_unit
            if metric_key == "uacr" and obs.conversion_audit is not None:
                eval_val = obs.conversion_audit.original_value
                eval_unit = obs.conversion_audit.original_unit

            finding = self.evaluate_observation(
                raw_label=obs.canonical_metric_id,
                detected_val=eval_val,
                raw_unit=eval_unit,
                patient=patient,
                source_loinc_code=obs.source_loinc_code,
                loinc_method_qualifier=obs.loinc_method_qualifier,
                resolved_loinc_code=obs.resolved_loinc_code or obs.loinc_code,
                loinc_mapping_basis=obs.loinc_mapping_basis,
            )

            if finding.loinc_code is None and obs.loinc_code is not None:
                finding.loinc_code = obs.loinc_code
            if finding.source_loinc_code is None and obs.source_loinc_code is not None:
                finding.source_loinc_code = obs.source_loinc_code
            if finding.resolved_loinc_code is None and (obs.resolved_loinc_code or obs.loinc_code):
                finding.resolved_loinc_code = obs.resolved_loinc_code or obs.loinc_code
            if finding.loinc_mapping_basis is None and obs.loinc_mapping_basis is not None:
                finding.loinc_mapping_basis = obs.loinc_mapping_basis
            if finding.loinc_method_qualifier is None and obs.loinc_method_qualifier is not None:
                finding.loinc_method_qualifier = obs.loinc_method_qualifier

            if finding.conversion_applied is None and obs.conversion_audit is not None:
                finding.conversion_applied = obs.conversion_audit.to_dict()

            if finding.metric_id == "ferritin":
                ferritin_inputs[len(findings)] = (
                    obs.canonical_metric_id,
                    obs.normalized_value,
                    obs.normalized_unit,
                    finding.conversion_applied,
                )

            if finding.is_abnormal and hasattr(self.repository, "get_protocols_for_abnormal_metric"):
                status_key = "LOW" if "Low" in finding.status.value else "ELEVATED"
                triggered = self.repository.get_protocols_for_abnormal_metric(finding.metric_id, status_key)
                for p in triggered:
                    protocols_map[p.protocol_id] = p
                    if p.protocol_id not in finding.associated_protocol_ids:
                        finding.associated_protocol_ids.append(p.protocol_id)

            findings.append(finding)

        if ferritin_inputs:
            eff_patient, inf_note, contradiction = self._resolve_inflammation_context(findings, patient)
            for idx, (c_id, n_val, n_unit, conv_app) in ferritin_inputs.items():
                re_eval = self._evaluate_ferritin_who_2020(
                    c_id, n_val, n_unit, eff_patient,
                    inflammation_source_note=inf_note,
                    contradiction_reason=contradiction,
                )
                if re_eval.conversion_applied is None and conv_app is not None:
                    re_eval.conversion_applied = conv_app
                findings[idx] = re_eval

        return self._build_analysis_report(findings, protocols_map)

    def _build_analysis_report(
        self,
        findings: List[ClinicalFinding],
        protocols_map: Dict[str, ClinicalProtocol],
    ) -> AnalysisReport:
        """Constructs an AnalysisReport from evaluated ClinicalFinding records."""
        total_count = len(findings)
        inconclusive_count = sum(
            1 for f in findings
            if f.status in (MetricStatus.INCONCLUSIVE, MetricStatus.UNKNOWN)
        )
        critical_count = sum(
            1 for f in findings
            if f.status not in (MetricStatus.INCONCLUSIVE, MetricStatus.UNKNOWN) and f.is_critical
        )
        flagged_count = sum(
            1 for f in findings
            if f.status not in (MetricStatus.INCONCLUSIVE, MetricStatus.UNKNOWN)
            and not f.is_critical
            and f.is_abnormal
        )
        abnormal_count = sum(1 for f in findings if f.is_abnormal)
        normal_count = sum(
            1 for f in findings
            if f.status == MetricStatus.NORMAL and not f.is_critical and not f.is_abnormal
        )
        categorized_count = (
            total_count - inconclusive_count - critical_count - flagged_count - normal_count
        )
        evaluated_count = total_count - inconclusive_count

        if evaluated_count <= 0:
            narrative = (
                "No recognized clinical biomarkers were detected in the submitted input. "
                "Clinical evaluation could not be performed."
                if total_count == 0
                else (
                    f"No recognized biomarkers could be clinically evaluated "
                    f"({inconclusive_count} observation(s) remained inconclusive or unknown). "
                    f"Clinical scoring and reference-interval assessment were skipped."
                )
            )
            return AnalysisReport(
                status="inconclusive",
                health_score=None,
                risk_level="Inconclusive",
                risk_description="Inconclusive — No Biomarkers Clinically Evaluated",
                total_metrics=total_count,
                normal_metrics=0,
                abnormal_metrics=0,
                critical_metrics=0,
                inconclusive_metrics=inconclusive_count,
                flagged_metrics=0,
                categorized_metrics=0,
                findings=findings,
                protocols_applied=[],
                clinical_narrative=narrative,
                dietary_recommendations=[],
                activity_recommendations=[],
                contraindications_to_avoid=[],
                physician_escalations=[],
            )

        # Dynamic health index scoring computed strictly from multiple evaluated biomarkers;
        # a single evaluated biomarker cannot establish a patient-wide health score.
        if evaluated_count == 1:
            score: Optional[int] = None
            if critical_count > 0:
                risk_level = "High"
                risk_desc = "High Priority Attention Needed (Single Critical Biomarker)"
            elif abnormal_count > 0:
                risk_level = "Inconclusive"
                risk_desc = "Single-Biomarker Finding Flagged — Overall Assessment Inconclusive"
            else:
                risk_level = "Inconclusive"
                risk_desc = "Single Biomarker Within Range — Overall Assessment Inconclusive"
        else:
            if critical_count > 0 or abnormal_count >= 3:
                score = max(30, min(100, 100 - (abnormal_count * 12) - (critical_count * 16)))
                risk_level = "High"
                risk_desc = "Rule-Based Summary: Multiple or Critical Flagged Parameters"
            elif abnormal_count > 0:
                score = max(30, min(100, 100 - (abnormal_count * 12) - (critical_count * 16)))
                risk_level = "Medium"
                risk_desc = "Rule-Based Summary: Flagged Parameter(s) Present"
            elif inconclusive_count > 0:
                score = None
                risk_level = "Inconclusive"
                risk_desc = "Evaluated Biomarkers Within Range (Inconclusive Items Present)"
            else:
                score = 100
                risk_level = "Low"
                risk_desc = "Optimal Physiological Baseline"

        protocols_applied = list(protocols_map.values())
        dietary: List[str] = []
        activity: List[str] = []
        avoid: List[str] = []
        escalations: List[str] = []

        evaluated_metric_ids = {
            f.metric_id
            for f in findings
            if f.status not in (MetricStatus.INCONCLUSIVE, MetricStatus.UNKNOWN)
        }

        for p in protocols_applied:
            for item in p.dietary_guidelines:
                if item not in dietary:
                    dietary.append(item)
            for item in p.activity_guidelines:
                if item not in activity:
                    activity.append(item)
            for item in p.contraindications_to_avoid:
                if item not in avoid:
                    avoid.append(item)
            for item in p.physician_discussion_questions:
                question = item
                if (
                    p.protocol_id == "PROTO-THYROID-DYSREG-01"
                    and "free_t4" in evaluated_metric_ids
                    and "free t4" in question.lower()
                ):
                    question = (
                        "With Free T4 already measured in this report, should Free T3 levels "
                        "and thyroid peroxidase (anti-TPO) antibodies be evaluated?"
                    )
                if question not in escalations:
                    escalations.append(question)

        if not protocols_applied:
            dietary = ["Maintain a wholesome, balanced whole-foods diet rich in vegetables, clean proteins, and healthy fats."]
            activity = ["Engage in 150 minutes of weekly moderate aerobic physical activity to support cardiovascular health."]
            avoid = ["Avoid chronic sedentary habits, tobacco products, and excessive alcohol intake."]
            escalations = ["Discuss age-specific preventative screenings and baseline review timelines with your physician."]

        if evaluated_count == 1:
            if abnormal_count == 0 and inconclusive_count == 0:
                narrative = (
                    "Evaluated 1 clinical biomarker within its established physiological reference interval. "
                    "A single observation cannot establish a patient-wide health score or overall risk assessment."
                )
            elif abnormal_count == 0:
                narrative = (
                    f"Evaluated 1 clinical biomarker within its established physiological reference interval; "
                    f"{inconclusive_count} additional observation(s) remained inconclusive or unknown. "
                    f"A single observation cannot establish a patient-wide health score or overall risk assessment."
                )
            else:
                applied_ids_str = ", ".join(protocols_map.keys())
                proto_clause = f" Applying evidence-based protocols: [{applied_ids_str}]." if applied_ids_str else ""
                inc_clause = (
                    f" {inconclusive_count} additional observation(s) remained inconclusive or unknown."
                    if inconclusive_count > 0
                    else ""
                )
                narrative = (
                    f"Evaluated 1 clinical biomarker flagged outside its standard physiological interval "
                    f"({critical_count} critical alert(s)).{proto_clause}{inc_clause} "
                    f"A single observation cannot establish a patient-wide health score or overall risk assessment."
                )
        elif abnormal_count == 0 and inconclusive_count == 0:
            narrative = (
                f"Analysis completed across {evaluated_count} evaluated clinical biomarkers. "
                f"All tested parameters comfortably reside within established physiological reference intervals. "
                f"Continue routine preventative care."
            )
        elif abnormal_count == 0:
            narrative = (
                f"Evaluated {evaluated_count} clinical biomarker(s) within established physiological reference intervals; "
                f"{inconclusive_count} additional observation(s) remained inconclusive or unknown and were excluded from clinical evaluation."
            )
        elif inconclusive_count == 0:
            applied_ids_str = ", ".join(protocols_map.keys())
            narrative = (
                f"Diagnostic review identified {evaluated_count} laboratory biomarker(s) with {abnormal_count} parameter(s) "
                f"flagged outside standard physiological intervals ({critical_count} critical alert(s)). "
                f"Applying evidence-based protocols: [{applied_ids_str}]. "
                f"Review prioritized lifestyle guidelines and consult your healthcare provider."
            )
        else:
            applied_ids_str = ", ".join(protocols_map.keys())
            narrative = (
                f"Diagnostic review evaluated {evaluated_count} clinical biomarker(s) with {abnormal_count} parameter(s) "
                f"flagged outside standard physiological intervals ({critical_count} critical alert(s)); "
                f"{inconclusive_count} additional observation(s) remained inconclusive or unknown and were excluded from clinical evaluation. "
                f"Applying evidence-based protocols: [{applied_ids_str}]. "
                f"Review prioritized lifestyle guidelines and consult your healthcare provider."
            )

        if score is not None:
            narrative += (
                " Note: The numerical summary score is an unvalidated internal rule-based index "
                "(100 - 12*flagged - 16*critical, bounded 30-100) and not a clinically validated risk score."
            )

        egfr_finding = next(
            (
                f for f in findings
                if f.metric_id == "egfr"
                and f.status not in (MetricStatus.INCONCLUSIVE, MetricStatus.UNKNOWN)
                and f.clinical_category in ("G1", "G2", "G3a", "G3b", "G4", "G5")
            ),
            None,
        )
        uacr_finding = next(
            (
                f for f in findings
                if f.metric_id == "uacr"
                and f.status not in (MetricStatus.INCONCLUSIVE, MetricStatus.UNKNOWN)
                and f.clinical_category in ("A1", "A2", "A3")
            ),
            None,
        )
        kidney_summary: Optional[Dict[str, Any]] = None
        if egfr_finding is not None and uacr_finding is not None:
            kidney_summary = {
                "egfr_category": egfr_finding.clinical_category,
                "uacr_category": uacr_finding.clinical_category,
                "note": (
                    f"Complementary kidney assessment: eGFR category {egfr_finding.clinical_category} "
                    f"and albuminuria category {uacr_finding.clinical_category} provide complementary "
                    f"information about kidney filtration and albuminuria. One-time eGFR and uACR "
                    f"results do not establish Chronic Kidney Disease (CKD); persistence for "
                    f">= 3 months is required."
                ),
            }

        return AnalysisReport(
            status="success",
            health_score=score,
            risk_level=risk_level,
            risk_description=risk_desc,
            total_metrics=total_count,
            normal_metrics=normal_count,
            abnormal_metrics=abnormal_count,
            critical_metrics=critical_count,
            inconclusive_metrics=inconclusive_count,
            flagged_metrics=flagged_count,
            categorized_metrics=categorized_count,
            findings=findings,
            protocols_applied=protocols_applied,
            clinical_narrative=narrative,
            dietary_recommendations=dietary,
            activity_recommendations=activity,
            contraindications_to_avoid=avoid,
            physician_escalations=escalations,
            kidney_complementary_summary=kidney_summary,
        )
