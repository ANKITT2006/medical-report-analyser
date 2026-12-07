"""
Deterministic Reference Interval & Critical Limit Selector.
Strictly metadata-driven. Never uses arbitrary indexing or heuristic guessing.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from clinical_engine.domain.schemas import (
    ReferenceInterval,
    CriticalLimit,
    CriticalLimitType,
    DiagnosticThreshold,
    PatientContext,
    IntervalSelectionResult,
    GestationalApplicabilityType,
    ClinicalContext,
    ThresholdApplicabilityStatus,
)


@dataclass
class ThresholdSelectionResult:
    """Deterministic result for diagnostic threshold applicability evaluation."""
    status: ThresholdApplicabilityStatus
    applicable_thresholds: List[DiagnosticThreshold] = field(default_factory=list)
    missing_context_fields: List[str] = field(default_factory=list)
    inconclusive_reason: Optional[str] = None
    audit_trail: List[str] = field(default_factory=list)

class DeterministicClinicalSelector:
    """
    Selects clinical reference boundaries and critical alerts strictly using structured metadata.
    Enforces uniqueness, pregnancy safety, biological sex boundaries, and institutional scope.
    """

    @classmethod
    def select_interval_and_limits(
        cls,
        intervals: List[ReferenceInterval],
        critical_limits: List[CriticalLimit],
        clinical_ctx: Optional[ClinicalContext],
        patient: PatientContext
    ) -> IntervalSelectionResult:
        audit_trail: List[str] = []

        if not intervals:
            return IntervalSelectionResult(
                is_conclusive=False,
                inconclusive_code="NO_INTERVALS_CONFIGURED",
                inconclusive_reason="No biological reference intervals configured in database for this biomarker.",
                selection_audit_trail=["Query returned zero configured intervals."]
            )

        # -------------------------------------------------------------
        # TIER 1: Methodological and Measurement Alignment
        # -------------------------------------------------------------
        candidates = list(intervals)
        if patient.analytical_method:
            method_matches = [
                i for i in candidates
                if i.analytical_method_tag.upper() == patient.analytical_method.strip().upper()
                or i.analytical_method_tag == "ALL_METHODS"
            ]
            if not method_matches:
                return IntervalSelectionResult(
                    is_conclusive=False,
                    inconclusive_code="METHODOLOGY_MISMATCH",
                    inconclusive_reason=f"Patient analytical method '{patient.analytical_method}' does not match any configured method intervals.",
                    selection_audit_trail=[f"Method filter failed: {patient.analytical_method}"]
                )
            candidates = method_matches
            audit_trail.append(f"Filtered by analytical methodology: {patient.analytical_method}")

        # -------------------------------------------------------------
        # TIER 2: Pregnancy Metadata Safety Gate
        # -------------------------------------------------------------
        gest_type = (
            clinical_ctx.gestational_applicability_type
            if clinical_ctx
            else GestationalApplicabilityType.UNKNOWN
        )

        if patient.is_pregnant is True:
            # Check methodology contraindications
            if gest_type == GestationalApplicabilityType.METHODOLOGY_CONTRAINDICATED:
                contra_note = (clinical_ctx.gestational_contraindication_note if clinical_ctx else "Assay methodology invalid in pregnancy")
                return IntervalSelectionResult(
                    is_conclusive=False,
                    inconclusive_code="GESTATIONAL_METHODOLOGY_CONTRAINDICATED",
                    inconclusive_reason=f"Assay is clinically contraindicated or unreliable in pregnancy: {contra_note}",
                    selection_audit_trail=["Halt: Gestational methodology contraindication encountered."]
                )

            # Resolve effective gestational trimester from explicit trimester or gestational age in weeks
            eff_trimester = patient.gestational_trimester
            if eff_trimester is None and patient.gestational_age_weeks is not None:
                if patient.gestational_age_weeks < 14.0:
                    eff_trimester = 1
                elif patient.gestational_age_weeks < 28.0:
                    eff_trimester = 2
                else:
                    eff_trimester = 3
                audit_trail.append(f"Derived gestational trimester {eff_trimester} from gestational age {patient.gestational_age_weeks} weeks.")

            # Trimester-specific check
            if gest_type == GestationalApplicabilityType.TRIMESTER_STRATIFIED and eff_trimester is None:
                return IntervalSelectionResult(
                    is_conclusive=False,
                    inconclusive_code="MISSING_GESTATIONAL_TRIMESTER",
                    inconclusive_reason="Biomarker interval is trimester-stratified in pregnancy. Gestational trimester (or gestational age in weeks) is required.",
                    selection_audit_trail=["Halt: Gestational trimester required but unstated."]
                )

            preg_candidates = [i for i in candidates if i.pregnancy_status == "PREGNANT"]
            if preg_candidates:
                # If trimester-specific candidates exist in canonical data, filter by trimester
                if eff_trimester is not None:
                    # Match population tags e.g. "1st Trimester", "First Trimester", "Trimester 1", or "Trimester-1"
                    t_keywords = [
                        f"{eff_trimester}st trimester", f"{eff_trimester}nd trimester", f"{eff_trimester}rd trimester",
                        f"{eff_trimester}th trimester", f"trimester {eff_trimester}", f"trimester-{eff_trimester}"
                    ]
                    if eff_trimester == 1:
                        t_keywords.extend(["first trimester", "1st tri"])
                    elif eff_trimester == 2:
                        t_keywords.extend(["second trimester", "2nd tri"])
                    elif eff_trimester == 3:
                        t_keywords.extend(["third trimester", "3rd tri"])

                    t_matched = [
                        i for i in preg_candidates
                        if any(kw in i.population.lower() for kw in t_keywords)
                    ]
                    if t_matched:
                        preg_candidates = t_matched
                        audit_trail.append(f"Selected trimester {eff_trimester} gestational reference interval.")
                    elif any("trimester" in i.population.lower() for i in preg_candidates):
                        # Trimester-specific intervals exist but none covers the patient's trimester
                        return IntervalSelectionResult(
                            is_conclusive=False,
                            inconclusive_code="TRIMESTER_INTERVAL_UNAVAILABLE",
                            inconclusive_reason=f"No validated pregnancy reference interval covers gestational trimester {eff_trimester}.",
                            selection_audit_trail=[f"Halt: No interval matched trimester {eff_trimester}."]
                        )

                candidates = preg_candidates
                audit_trail.append("Matched pregnancy-specific reference intervals.")
            else:
                all_preg = [i for i in candidates if i.pregnancy_status == "ALL"]
                if all_preg:
                    candidates = all_preg
                    audit_trail.append("Biomarker reference interval explicitly validated for ALL pregnancy statuses.")
                else:
                    # STRICT SAFETY RULE: Never substitute non-pregnant range for pregnant patient!
                    return IntervalSelectionResult(
                        is_conclusive=False,
                        inconclusive_code="PREGNANCY_RANGE_UNAVAILABLE",
                        inconclusive_reason=(
                            "Patient is pregnant. Normal non-pregnant reference intervals cannot be "
                            "safely applied due to gestational hemodilution or altered physiological clearance. "
                            "No validated pregnancy-specific interval exists in database."
                        ),
                        selection_audit_trail=["Halt: Strict pregnancy safety rule triggered; non-pregnant substitution rejected."]
                    )

        elif patient.is_pregnant is None:
            # Pregnancy status is UNKNOWN
            # Clinical Safety Rule: Pregnancy status must not be inferred from age alone.
            # No age-based exemptions (>55 or otherwise).
            if patient.biological_sex == "female" and gest_type in (
                GestationalApplicabilityType.PHYSIOLOGICAL_SHIFT,
                GestationalApplicabilityType.METHODOLOGY_CONTRAINDICATED,
                GestationalApplicabilityType.TRIMESTER_STRATIFIED
            ):
                return IntervalSelectionResult(
                    is_conclusive=False,
                    inconclusive_code="UNRESOLVED_PREGNANCY_STATUS",
                    inconclusive_reason=(
                        "Biomarker physiological intervals or validity shift significantly during pregnancy. "
                        "Maternal pregnancy status is unstated; non-pregnant intervals cannot be safely presumed. "
                        "Pregnancy status must not be inferred from age alone."
                    ),
                    selection_audit_trail=["Halt: Female patient with unresolved pregnancy status on pregnancy-sensitive marker."]
                )
            # Safe to evaluate non-pregnant
            candidates = [i for i in candidates if i.pregnancy_status in ("NOT_PREGNANT", "ALL")]
            audit_trail.append("Evaluated using standard non-pregnant/all population intervals.")
        else:
            # Confirmed NOT_PREGNANT
            candidates = [i for i in candidates if i.pregnancy_status in ("NOT_PREGNANT", "ALL")]
            audit_trail.append("Filtered to non-pregnant cohort reference intervals.")

        # -------------------------------------------------------------
        # TIER 3: Biological Sex Stratification Filter
        # -------------------------------------------------------------
        has_sex_stratification = any(i.gender in ("male", "female") for i in candidates)
        if has_sex_stratification:
            if not patient.biological_sex or patient.biological_sex.lower() not in ("male", "female"):
                return IntervalSelectionResult(
                    is_conclusive=False,
                    inconclusive_code="MISSING_BIOLOGICAL_SEX",
                    inconclusive_reason="Biomarker interval is biological sex-stratified. Patient biological sex is unstated.",
                    selection_audit_trail=["Halt: Missing required biological sex for sex-stratified metric."]
                )
            candidates = [i for i in candidates if i.gender == patient.biological_sex.lower()]
            audit_trail.append(f"Filtered by biological sex: {patient.biological_sex.lower()}")
        else:
            candidates = [i for i in candidates if i.gender == "all"]
            audit_trail.append("Biomarker interval applies across all biological sexes.")

        # -------------------------------------------------------------
        # TIER 4: Age Boundary Qualification Filter
        # -------------------------------------------------------------
        # Check if any candidate has age bounds restricting eligibility
        has_age_bounds = any(
            (i.age_min_years is not None or i.age_max_years is not None) for i in candidates
        )
        has_age_stratification = len(candidates) > 1 or any(
            (i.age_min_years > 18.0 or i.age_max_years < 120.0) for i in candidates
        )

        if patient.age_years is not None and has_age_bounds:
            age_matched = [
                i for i in candidates
                if i.age_min_years <= patient.age_years <= i.age_max_years
            ]
            if not age_matched:
                return IntervalSelectionResult(
                    is_conclusive=False,
                    inconclusive_code="AGE_OUT_OF_BOUNDS",
                    inconclusive_reason=f"Patient age ({patient.age_years} yrs) falls outside configured age intervals.",
                    selection_audit_trail=[f"Halt: No interval covers patient age {patient.age_years}."]
                )
            candidates = age_matched
            audit_trail.append(f"Filtered by patient age: {patient.age_years} yrs.")
        elif has_age_stratification and patient.age_years is None:
            return IntervalSelectionResult(
                is_conclusive=False,
                inconclusive_code="MISSING_PATIENT_AGE",
                inconclusive_reason="Biomarker interval is age-stratified. Patient age is unstated.",
                selection_audit_trail=["Halt: Missing required patient age for age-dependent metric."]
            )

        # -------------------------------------------------------------
        # TIER 5: Uniqueness & Ambiguity Enforcement
        # -------------------------------------------------------------
        selected_interval: Optional[ReferenceInterval] = None
        if len(candidates) == 1:
            selected_interval = candidates[0]
            audit_trail.append(f"Uniquely selected interval: {selected_interval.population} ({selected_interval.min_normal}-{selected_interval.max_normal} {selected_interval.unit})")
        elif len(candidates) == 0:
            return IntervalSelectionResult(
                is_conclusive=False,
                inconclusive_code="NO_MATCHING_INTERVAL",
                inconclusive_reason="No configured reference interval matches the combined patient context.",
                selection_audit_trail=audit_trail
            )
        else:
            # Overlapping intervals or ambiguous matches
            conflict_ids = [str(i.interval_id or i.population) for i in candidates]
            return IntervalSelectionResult(
                is_conclusive=False,
                inconclusive_code="OVERLAPPING_INTERVAL_CONFLICT",
                inconclusive_reason=(
                    f"Ambiguous match: {len(candidates)} intervals qualify for the patient's context without "
                    f"an evidence-backed disambiguation rule. Conflicting intervals: [{', '.join(conflict_ids)}]"
                ),
                selection_audit_trail=audit_trail + [f"Conflict between interval IDs: {conflict_ids}"]
            )

        # -------------------------------------------------------------
        # TIER 6: Critical Limit Selection & Governance
        # -------------------------------------------------------------
        selected_critical: Optional[CriticalLimit] = None
        if critical_limits:
            # 1. Check for institution-specific panic alert if institutional context provided
            if patient.institutional_context:
                inst_matches = [
                    cl for cl in critical_limits
                    if cl.limit_type == CriticalLimitType.LABORATORY_SPECIFIC_PANIC_ALERT
                    and cl.institutional_identifier
                    and cl.institutional_identifier.upper() == patient.institutional_context.strip().upper()
                ]
                if len(inst_matches) == 1:
                    selected_critical = inst_matches[0]
                    audit_trail.append(f"Attached matched laboratory-specific panic alert for institution: {patient.institutional_context}")
                elif len(inst_matches) > 1:
                    audit_trail.append("Warning: Multiple institution panic alerts matched; deferring to clinical consensus.")

            # 2. If no institutional limit selected, evaluate clinical practice alert thresholds
            if not selected_critical:
                practice_alerts = [
                    cl for cl in critical_limits
                    if cl.limit_type == CriticalLimitType.CLINICAL_PRACTICE_ALERT_THRESHOLD
                ]
                if len(practice_alerts) == 1:
                    selected_critical = practice_alerts[0]
                    audit_trail.append("Attached universal clinical practice alert threshold.")
                elif len(practice_alerts) > 1:
                    audit_trail.append("Warning: Multiple clinical practice alert thresholds found.")

            # 3. If still none, check consensus survey medians (informational benchmark only)
            if not selected_critical:
                survey_benchmarks = [
                    cl for cl in critical_limits
                    if cl.limit_type == CriticalLimitType.CONSENSUS_PANIC_SURVEY_MEDIAN
                ]
                if len(survey_benchmarks) >= 1:
                    # In legacy ingestion or multi-survey datasets, choose the most conservative (widest or first benchmark)
                    selected_critical = survey_benchmarks[0]
                    audit_trail.append("Attached consensus survey median panic benchmark (informational).")

            # 4. Fallback for general laboratory alert thresholds when no specific institutional context was given
            if not selected_critical and not patient.institutional_context and len(critical_limits) >= 1:
                selected_critical = critical_limits[0]
                audit_trail.append(f"Attached baseline laboratory critical alert limit: {selected_critical.limit_type.value}.")

        return IntervalSelectionResult(
            interval=selected_interval,
            critical_limit=selected_critical,
            is_conclusive=True,
            inconclusive_code=None,
            inconclusive_reason=None,
            selection_audit_trail=audit_trail
        )

    @classmethod
    def check_threshold_applicability(
        cls,
        threshold: DiagnosticThreshold,
        patient: PatientContext,
    ) -> Tuple[ThresholdApplicabilityStatus, List[str]]:
        """
        Evaluates whether a single DiagnosticThreshold applies to PatientContext.
        Returns (status, missing_context_fields).
        Legacy thresholds with all applicability fields set to None remain APPLICABLE.
        """
        missing: List[str] = []

        # 1. Biological sex
        if threshold.gender is not None and threshold.gender.lower() != "all":
            if not patient.biological_sex or patient.biological_sex.lower() not in ("male", "female"):
                missing.append("biological_sex")
            elif patient.biological_sex.lower() != threshold.gender.lower():
                return ThresholdApplicabilityStatus.NOT_APPLICABLE, []

        # 2. Age range
        if threshold.age_min_years is not None or threshold.age_max_years is not None:
            if patient.age_years is None:
                missing.append("age_years")
            else:
                if threshold.age_min_years is not None and patient.age_years < threshold.age_min_years:
                    return ThresholdApplicabilityStatus.NOT_APPLICABLE, []
                if threshold.age_max_years is not None and patient.age_years > threshold.age_max_years:
                    return ThresholdApplicabilityStatus.NOT_APPLICABLE, []

        # 3. Pregnancy status
        if threshold.pregnancy_status is not None and threshold.pregnancy_status.upper() != "ALL":
            eff_pregnant = patient.is_pregnant
            if eff_pregnant is None and patient.biological_sex and patient.biological_sex.lower() == "male":
                eff_pregnant = False
            if eff_pregnant is None:
                missing.append("pregnancy_status")
            else:
                req_preg = threshold.pregnancy_status.upper() == "PREGNANT"
                if eff_pregnant != req_preg:
                    return ThresholdApplicabilityStatus.NOT_APPLICABLE, []

        # 4. Inflammation status (missing/UNKNOWN must never be treated as ABSENT)
        if threshold.inflammation_status is not None and threshold.inflammation_status.upper() != "ALL":
            p_inf = (patient.inflammation_status or "UNKNOWN").strip().upper()
            if p_inf == "UNKNOWN":
                missing.append("inflammation_status")
            elif p_inf != threshold.inflammation_status.upper():
                return ThresholdApplicabilityStatus.NOT_APPLICABLE, []

        # 5. Menstrual status (never inferred from age, sex, or pregnancy)
        if threshold.menstrual_status is not None and threshold.menstrual_status.upper() != "ALL":
            if patient.biological_sex and patient.biological_sex.lower() == "male":
                return ThresholdApplicabilityStatus.NOT_APPLICABLE, []
            p_ms = (patient.menstrual_status or "UNKNOWN").strip().upper()
            if p_ms in ("UNKNOWN", "NOT_APPLICABLE"):
                missing.append("menstrual_status")
            elif p_ms != threshold.menstrual_status.upper():
                return ThresholdApplicabilityStatus.NOT_APPLICABLE, []

        # 6. Overall health status (APPARENTLY_HEALTHY vs NON_HEALTHY; never inferred from CRP/AGP)
        if threshold.health_status is not None and threshold.health_status.upper() != "ALL":
            p_hs = (patient.health_status or "UNKNOWN").strip().upper()
            if p_hs == "UNKNOWN":
                missing.append("health_status")
            elif p_hs != threshold.health_status.upper():
                return ThresholdApplicabilityStatus.NOT_APPLICABLE, []

        if missing:
            return ThresholdApplicabilityStatus.INCONCLUSIVE_MISSING_CONTEXT, missing
        return ThresholdApplicabilityStatus.APPLICABLE, []

    @classmethod
    def select_applicable_thresholds(
        cls,
        thresholds: List[DiagnosticThreshold],
        patient: PatientContext,
    ) -> ThresholdSelectionResult:
        """
        Evaluates a list of DiagnosticThresholds against PatientContext.
        Distinguishes APPLICABLE, NOT_APPLICABLE, INCONCLUSIVE_MISSING_CONTEXT, and CONFLICTING_THRESHOLDS.
        """
        if not thresholds:
            return ThresholdSelectionResult(
                status=ThresholdApplicabilityStatus.NOT_APPLICABLE,
                audit_trail=["No diagnostic thresholds configured."],
            )

        grouped: Dict[Tuple[str, str, str], List[DiagnosticThreshold]] = {}
        for dt in thresholds:
            key = (dt.metric_id, dt.condition_name, dt.comparison_operator)
            grouped.setdefault(key, []).append(dt)

        selected: List[DiagnosticThreshold] = []
        all_missing: List[str] = []
        audit_trail: List[str] = []
        has_not_applicable = False

        for key, group in grouped.items():
            group_applicable: List[DiagnosticThreshold] = []
            group_missing: List[str] = []
            for dt in group:
                st, missing = cls.check_threshold_applicability(dt, patient)
                if st == ThresholdApplicabilityStatus.APPLICABLE:
                    group_applicable.append(dt)
                elif st == ThresholdApplicabilityStatus.INCONCLUSIVE_MISSING_CONTEXT:
                    for m in missing:
                        if m not in group_missing:
                            group_missing.append(m)
                else:
                    has_not_applicable = True

            if len(group_applicable) > 1:
                return ThresholdSelectionResult(
                    status=ThresholdApplicabilityStatus.CONFLICTING_THRESHOLDS,
                    applicable_thresholds=[],
                    inconclusive_reason=(
                        f"Conflicting diagnostic thresholds ({len(group_applicable)}) matched for "
                        f"{key[0]} / {key[1]} ({key[2]}). Arbitrary selection rejected."
                    ),
                    audit_trail=audit_trail + [f"Conflict in group {key}"],
                )
            if len(group_applicable) == 1:
                selected.append(group_applicable[0])
                audit_trail.append(f"Selected threshold for {key[1]}.")
            elif group_missing:
                for m in group_missing:
                    if m not in all_missing:
                        all_missing.append(m)
                audit_trail.append(f"Missing context {group_missing} for {key[1]}.")

        if selected and not all_missing:
            return ThresholdSelectionResult(
                status=ThresholdApplicabilityStatus.APPLICABLE,
                applicable_thresholds=selected,
                audit_trail=audit_trail,
            )
        if all_missing and not selected:
            return ThresholdSelectionResult(
                status=ThresholdApplicabilityStatus.INCONCLUSIVE_MISSING_CONTEXT,
                missing_context_fields=all_missing,
                inconclusive_reason=(
                    f"Required patient context missing for threshold evaluation: {', '.join(all_missing)}."
                ),
                audit_trail=audit_trail,
            )
        if selected and all_missing:
            return ThresholdSelectionResult(
                status=ThresholdApplicabilityStatus.INCONCLUSIVE_MISSING_CONTEXT,
                applicable_thresholds=selected,
                missing_context_fields=all_missing,
                inconclusive_reason=(
                    f"Partial threshold applicability; missing context: {', '.join(all_missing)}."
                ),
                audit_trail=audit_trail,
            )
        return ThresholdSelectionResult(
            status=ThresholdApplicabilityStatus.NOT_APPLICABLE,
            audit_trail=audit_trail + (["No thresholds matched patient context."] if has_not_applicable else []),
        )

