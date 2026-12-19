"""
Phase 4.2.4.5 — Longitudinal Kidney Evidence & Chronicity Tracking.

Deterministic evaluator for repeated eGFR (G1-G5) and uACR (A1-A3) laboratory
observations over time within an explicitly isolated pseudonymous case workspace.

Non-diagnostic clinical decision-support only (KDIGO 2024 Practice Points 1.1.3.1 & 1.1.3.2).
Never diagnoses CKD, never infers missing dates, and never auto-merges cases.
"""

import calendar
import datetime
import re
from typing import Any, Dict, List, Optional, Tuple

from clinical_engine.domain.schemas import LongitudinalChronicityStatus

ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

EGFR_ABNORMAL_CATEGORIES = frozenset({"G3a", "G3b", "G4", "G5"})
UACR_ABNORMAL_CATEGORIES = frozenset({"A2", "A3"})

PERSISTENCE_STATEMENT = (
    "Longitudinal abnormal kidney-marker evidence spanning at least three months is present "
    "in the available records. This finding does not independently establish a CKD diagnosis."
)

CHRONICITY_LIMITATIONS = (
    "MediPulse evaluates only historical laboratory results (eGFR and uACR). "
    "Per KDIGO 2024 Practice Point 1.1.3.1 & 1.1.3.2, establishing CKD requires clinical "
    "correlation (ruling out Acute Kidney Injury [AKI] or Acute Kidney Disease [AKD], plus "
    "imaging, pathology, or medical history where applicable). "
    "KDIGO >20% eGFR change and ACR doubling thresholds apply only in established CKD monitoring "
    "and are outside this phase."
)


def validate_iso_date(
    date_str: Optional[str],
    field_name: str = "specimen_date",
    reference_today: Optional[datetime.date] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Strictly validates a calendar date in YYYY-MM-DD format.
    Rejects timestamps with ambiguous timezones, impossible calendar dates,
    dates before 1900, and future dates.
    """
    if date_str is None or not str(date_str).strip():
        return None, None

    raw = str(date_str).strip()
    if not ISO_DATE_RE.match(raw):
        return None, f"Invalid {field_name} '{raw}': must be an unambiguous YYYY-MM-DD calendar date."

    try:
        parsed = datetime.date.fromisoformat(raw)
    except ValueError:
        return None, f"Impossible calendar date for {field_name}: '{raw}'."

    today = reference_today or datetime.date.today()
    if parsed.year < 1900:
        return None, f"Invalid {field_name} '{raw}': year must be >= 1900."
    if parsed > today:
        return None, f"Future {field_name} '{raw}' is not allowed (today is {today.isoformat()})."

    return parsed.isoformat(), None


def add_calendar_months(start_date: datetime.date, months: int) -> datetime.date:
    """Adds exact calendar months, clamping to month-end for short months / leap years."""
    zero_month = start_date.month - 1 + months
    target_year = start_date.year + (zero_month // 12)
    target_month = (zero_month % 12) + 1
    max_day = calendar.monthrange(target_year, target_month)[1]
    return datetime.date(target_year, target_month, min(start_date.day, max_day))


def has_at_least_three_calendar_months(start_iso: str, end_iso: str) -> bool:
    """
    Returns True iff end_iso is on or after start_iso + 3 exact calendar months.
    Never equates 3 calendar months to a fixed 90-day count.
    """
    start_d = datetime.date.fromisoformat(start_iso)
    end_d = datetime.date.fromisoformat(end_iso)
    return end_d >= add_calendar_months(start_d, 3)


def _compute_descriptive_trend(
    dated_obs: List[Dict[str, Any]],
    metric_id: str,
) -> Dict[str, Any]:
    """
    Computes descriptive historical change only when >= 2 valid dated observations
    exist in the same comparable unit. Never mixes mg/g and mg/mmol numerically.
    """
    if len(dated_obs) < 2:
        return {
            "comparable": False,
            "reason": "Fewer than 2 dated comparable observations available.",
            "observation_count": len(dated_obs),
            "absolute_change": None,
            "percent_change": None,
            "unit": dated_obs[0]["original_unit"] if dated_obs else None,
        }

    units = {o["original_unit"] for o in dated_obs}
    if len(units) > 1:
        return {
            "comparable": False,
            "reason": (
                f"Observations span multiple units ({', '.join(sorted(units))}); "
                "cross-unit numerical trend calculation is withheld to preserve native-unit integrity."
            ),
            "observation_count": len(dated_obs),
            "absolute_change": None,
            "percent_change": None,
            "unit": None,
        }

    unit = dated_obs[0]["original_unit"]
    earliest_val = float(dated_obs[0]["original_value"])
    latest_val = float(dated_obs[-1]["original_value"])
    abs_change = round(latest_val - earliest_val, 4)

    pct_change: Optional[float] = None
    if earliest_val > 0.0:
        pct_change = round(((latest_val - earliest_val) / earliest_val) * 100.0, 2)

    return {
        "comparable": True,
        "reason": None,
        "observation_count": len(dated_obs),
        "earliest_date": dated_obs[0]["specimen_date"],
        "latest_date": dated_obs[-1]["specimen_date"],
        "earliest_value": earliest_val,
        "latest_value": latest_val,
        "absolute_change": abs_change,
        "percent_change": pct_change,
        "unit": unit,
        "note": (
            f"Descriptive {metric_id.upper()} change from {earliest_val} to {latest_val} {unit} "
            f"(not a clinical progression or deterioration diagnosis)."
        ),
    }


def _evaluate_single_marker_persistence(
    observations: List[Dict[str, Any]],
    metric_id: str,
    abnormal_categories: frozenset,
) -> Dict[str, Any]:
    """Evaluates longitudinal persistence for one kidney marker (egfr or uacr) independently."""
    valid_dated = [
        o for o in observations
        if o.get("specimen_date") and o.get("clinical_category")
    ]
    valid_dated.sort(key=lambda o: (o["specimen_date"], o.get("created_at") or "", o.get("observation_id") or ""))

    undated = [o for o in observations if not o.get("specimen_date")]
    trend = _compute_descriptive_trend(valid_dated, metric_id)

    if not observations:
        return {
            "metric_id": metric_id,
            "status": LongitudinalChronicityStatus.INSUFFICIENT_COMPARABLE_MEASUREMENTS.value,
            "total_observations": 0,
            "dated_observations": 0,
            "undated_observations": 0,
            "abnormal_dated_count": 0,
            "earliest_date": None,
            "latest_date": None,
            "span_days": None,
            "spans_three_calendar_months": False,
            "trend": trend,
            "explanation": f"No {metric_id.upper()} observations recorded for this case.",
        }

    if not valid_dated and undated:
        return {
            "metric_id": metric_id,
            "status": LongitudinalChronicityStatus.INSUFFICIENT_DATE_INFORMATION.value,
            "total_observations": len(observations),
            "dated_observations": 0,
            "undated_observations": len(undated),
            "abnormal_dated_count": 0,
            "earliest_date": None,
            "latest_date": None,
            "span_days": None,
            "spans_three_calendar_months": False,
            "trend": trend,
            "explanation": (
                f"{len(undated)} {metric_id.upper()} observation(s) lack an explicit specimen collection date "
                "(report dates or upload timestamps are never substituted for specimen dates)."
            ),
        }

    # Check same-day conflicting normal vs abnormal categories
    by_date: Dict[str, set] = {}
    for o in valid_dated:
        by_date.setdefault(o["specimen_date"], set()).add(o["clinical_category"] in abnormal_categories)
    if any(len(flags) > 1 for flags in by_date.values()):
        return {
            "metric_id": metric_id,
            "status": LongitudinalChronicityStatus.CONFLICTING_OR_AMBIGUOUS_HISTORY.value,
            "total_observations": len(observations),
            "dated_observations": len(valid_dated),
            "undated_observations": len(undated),
            "abnormal_dated_count": sum(1 for o in valid_dated if o["clinical_category"] in abnormal_categories),
            "earliest_date": valid_dated[0]["specimen_date"],
            "latest_date": valid_dated[-1]["specimen_date"],
            "span_days": (datetime.date.fromisoformat(valid_dated[-1]["specimen_date"]) - datetime.date.fromisoformat(valid_dated[0]["specimen_date"])).days,
            "spans_three_calendar_months": False,
            "trend": trend,
            "explanation": (
                f"Same-day conflicting normal and abnormal {metric_id.upper()} categories prevent "
                "deterministic chronicity assessment."
            ),
        }

    abnormal_dated = [o for o in valid_dated if o["clinical_category"] in abnormal_categories]
    earliest_all = valid_dated[0]["specimen_date"]
    latest_all = valid_dated[-1]["specimen_date"]
    span_all = (datetime.date.fromisoformat(latest_all) - datetime.date.fromisoformat(earliest_all)).days

    if not abnormal_dated:
        if undated:
            return {
                "metric_id": metric_id,
                "status": LongitudinalChronicityStatus.INSUFFICIENT_DATE_INFORMATION.value,
                "total_observations": len(observations),
                "dated_observations": len(valid_dated),
                "undated_observations": len(undated),
                "abnormal_dated_count": 0,
                "earliest_date": earliest_all,
                "latest_date": latest_all,
                "span_days": span_all,
                "spans_three_calendar_months": False,
                "trend": trend,
                "explanation": (
                    f"Dated {metric_id.upper()} observations show no qualifying abnormality, but "
                    f"{len(undated)} undated observation(s) lack specimen dates."
                ),
            }
        return {
            "metric_id": metric_id,
            "status": LongitudinalChronicityStatus.NO_QUALIFYING_ABNORMAL_LAB_EVIDENCE_IN_AVAILABLE_HISTORY.value,
            "total_observations": len(observations),
            "dated_observations": len(valid_dated),
            "undated_observations": 0,
            "abnormal_dated_count": 0,
            "earliest_date": earliest_all,
            "latest_date": latest_all,
            "span_days": span_all,
            "spans_three_calendar_months": False,
            "trend": trend,
            "explanation": f"No qualifying abnormal {metric_id.upper()} findings in available dated history.",
        }

    if len(abnormal_dated) == 1:
        later_normal = any(
            (o["clinical_category"] not in abnormal_categories)
            and (o["specimen_date"] > abnormal_dated[0]["specimen_date"])
            for o in valid_dated
        )
        if later_normal:
            return {
                "metric_id": metric_id,
                "status": LongitudinalChronicityStatus.CONFLICTING_OR_AMBIGUOUS_HISTORY.value,
                "total_observations": len(observations),
                "dated_observations": len(valid_dated),
                "undated_observations": len(undated),
                "abnormal_dated_count": 1,
                "earliest_date": earliest_all,
                "latest_date": latest_all,
                "span_days": span_all,
                "spans_three_calendar_months": False,
                "trend": trend,
                "explanation": (
                    f"{metric_id.upper()} history shows an abnormal result followed by a normal/recovered "
                    "measurement; persistent abnormality is ambiguous and requires clinical review."
                ),
            }
        if undated:
            return {
                "metric_id": metric_id,
                "status": LongitudinalChronicityStatus.INSUFFICIENT_DATE_INFORMATION.value,
                "total_observations": len(observations),
                "dated_observations": len(valid_dated),
                "undated_observations": len(undated),
                "abnormal_dated_count": 1,
                "earliest_date": earliest_all,
                "latest_date": latest_all,
                "span_days": span_all,
                "spans_three_calendar_months": False,
                "trend": trend,
                "explanation": (
                    f"Only 1 dated abnormal {metric_id.upper()} result ({abnormal_dated[0]['specimen_date']}) "
                    f"and {len(undated)} undated observation(s); chronicity cannot be established."
                ),
            }
        return {
            "metric_id": metric_id,
            "status": LongitudinalChronicityStatus.SINGLE_ABNORMAL_MEASUREMENT.value,
            "total_observations": len(observations),
            "dated_observations": len(valid_dated),
            "undated_observations": 0,
            "abnormal_dated_count": 1,
            "earliest_date": earliest_all,
            "latest_date": latest_all,
            "span_days": span_all,
            "spans_three_calendar_months": False,
            "trend": trend,
            "explanation": (
                f"Single abnormal {metric_id.upper()} measurement ({abnormal_dated[0]['specimen_date']}); "
                "cannot establish chronicity (could reflect AKI/AKD or transient variation)."
            ),
        }

    # >= 2 dated abnormal measurements: check for intervening normal recovery
    first_abn_date = abnormal_dated[0]["specimen_date"]
    last_abn_date = abnormal_dated[-1]["specimen_date"]
    intervening_normal = any(
        (o["clinical_category"] not in abnormal_categories)
        and (first_abn_date <= o["specimen_date"] <= last_abn_date)
        for o in valid_dated
    )
    later_normal = any(
        (o["clinical_category"] not in abnormal_categories)
        and (o["specimen_date"] > last_abn_date)
        for o in valid_dated
    )
    if intervening_normal or later_normal:
        return {
            "metric_id": metric_id,
            "status": LongitudinalChronicityStatus.CONFLICTING_OR_AMBIGUOUS_HISTORY.value,
            "total_observations": len(observations),
            "dated_observations": len(valid_dated),
            "undated_observations": len(undated),
            "abnormal_dated_count": len(abnormal_dated),
            "earliest_date": earliest_all,
            "latest_date": latest_all,
            "span_days": span_all,
            "spans_three_calendar_months": False,
            "trend": trend,
            "explanation": (
                f"{metric_id.upper()} history contains normal/recovered measurements alongside abnormal "
                "measurements; persistent abnormality is ambiguous and requires clinical review."
            ),
        }

    abn_span_days = (
        datetime.date.fromisoformat(last_abn_date) - datetime.date.fromisoformat(first_abn_date)
    ).days
    spans_3m = has_at_least_three_calendar_months(first_abn_date, last_abn_date)

    if spans_3m:
        return {
            "metric_id": metric_id,
            "status": LongitudinalChronicityStatus.LONGITUDINAL_ABNORMAL_LAB_EVIDENCE_SPANNING_AT_LEAST_THREE_MONTHS.value,
            "total_observations": len(observations),
            "dated_observations": len(valid_dated),
            "undated_observations": len(undated),
            "abnormal_dated_count": len(abnormal_dated),
            "earliest_date": first_abn_date,
            "latest_date": last_abn_date,
            "span_days": abn_span_days,
            "spans_three_calendar_months": True,
            "trend": trend,
            "explanation": (
                f"{len(abnormal_dated)} qualifying abnormal {metric_id.upper()} measurements from "
                f"{first_abn_date} to {last_abn_date} ({abn_span_days} days, >= 3 calendar months)."
            ),
        }

    return {
        "metric_id": metric_id,
        "status": LongitudinalChronicityStatus.REPEATED_ABNORMAL_MEASUREMENTS_BEFORE_THREE_MONTHS.value,
        "total_observations": len(observations),
        "dated_observations": len(valid_dated),
        "undated_observations": len(undated),
        "abnormal_dated_count": len(abnormal_dated),
        "earliest_date": first_abn_date,
        "latest_date": last_abn_date,
        "span_days": abn_span_days,
        "spans_three_calendar_months": False,
        "trend": trend,
        "explanation": (
            f"{len(abnormal_dated)} qualifying abnormal {metric_id.upper()} measurements from "
            f"{first_abn_date} to {last_abn_date} ({abn_span_days} days) span less than 3 calendar months."
        ),
    }


class LongitudinalKidneyEvaluator:
    """Evaluates longitudinal eGFR and uACR evidence for an isolated case workspace."""

    @staticmethod
    def evaluate_case_history(
        case_id: str,
        observations: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        egfr_obs = [o for o in observations if o.get("metric_id") == "egfr"]
        uacr_obs = [o for o in observations if o.get("metric_id") == "uacr"]

        egfr_ev = _evaluate_single_marker_persistence(egfr_obs, "egfr", EGFR_ABNORMAL_CATEGORIES)
        uacr_ev = _evaluate_single_marker_persistence(uacr_obs, "uacr", UACR_ABNORMAL_CATEGORIES)

        statuses = [egfr_ev["status"], uacr_ev["status"]]
        persistent = LongitudinalChronicityStatus.LONGITUDINAL_ABNORMAL_LAB_EVIDENCE_SPANNING_AT_LEAST_THREE_MONTHS.value
        before_3m = LongitudinalChronicityStatus.REPEATED_ABNORMAL_MEASUREMENTS_BEFORE_THREE_MONTHS.value
        single = LongitudinalChronicityStatus.SINGLE_ABNORMAL_MEASUREMENT.value
        conflict = LongitudinalChronicityStatus.CONFLICTING_OR_AMBIGUOUS_HISTORY.value
        insuff_date = LongitudinalChronicityStatus.INSUFFICIENT_DATE_INFORMATION.value
        no_abn = LongitudinalChronicityStatus.NO_QUALIFYING_ABNORMAL_LAB_EVIDENCE_IN_AVAILABLE_HISTORY.value
        insuff_comp = LongitudinalChronicityStatus.INSUFFICIENT_COMPARABLE_MEASUREMENTS.value

        if persistent in statuses:
            overall_status = persistent
            summary_statement = PERSISTENCE_STATEMENT
        elif conflict in statuses:
            overall_status = conflict
            summary_statement = (
                "Available longitudinal kidney history contains conflicting or ambiguous findings "
                "and does not establish persistent abnormality."
            )
        elif before_3m in statuses:
            overall_status = before_3m
            summary_statement = (
                "Repeated abnormal kidney-marker measurements exist, but the observed interval "
                "spans less than three calendar months and does not establish chronicity."
            )
        elif insuff_date in statuses:
            overall_status = insuff_date
            summary_statement = (
                "Available records lack sufficient specimen collection dates to evaluate "
                "three-month chronicity."
            )
        elif single in statuses:
            overall_status = single
            summary_statement = (
                "Only a single abnormal kidney-marker measurement is available; chronicity must "
                "not be assumed from one result (AKI/AKD must be considered)."
            )
        elif no_abn in statuses:
            overall_status = no_abn
            summary_statement = (
                "No qualifying abnormal eGFR (<60 mL/min/1.73m²) or uACR (>=30 mg/g or >=3 mg/mmol) "
                "evidence is present in the available dated history."
            )
        else:
            overall_status = insuff_comp
            summary_statement = "Insufficient comparable kidney observations to evaluate longitudinal chronicity."

        missing_limitations: List[str] = []
        if egfr_ev["total_observations"] == 0:
            missing_limitations.append("No eGFR observations are recorded in this case workspace.")
        if uacr_ev["total_observations"] == 0:
            missing_limitations.append("No uACR observations are recorded in this case workspace.")
        if egfr_ev["undated_observations"] > 0 or uacr_ev["undated_observations"] > 0:
            missing_limitations.append(
                "One or more observations lack an explicit specimen collection date and were excluded from duration calculations."
            )
        missing_limitations.append(CHRONICITY_LIMITATIONS)

        all_dates = sorted(
            o["specimen_date"] for o in observations if o.get("specimen_date")
        )
        earliest_valid = all_dates[0] if all_dates else None
        latest_valid = all_dates[-1] if all_dates else None
        total_span_days = (
            (datetime.date.fromisoformat(latest_valid) - datetime.date.fromisoformat(earliest_valid)).days
            if earliest_valid and latest_valid
            else None
        )

        return {
            "case_id": case_id,
            "total_observations": len(observations),
            "earliest_valid_observation": earliest_valid,
            "latest_valid_observation": latest_valid,
            "time_span_days": total_span_days,
            "overall_status": overall_status,
            "summary_statement": summary_statement,
            "egfr_evidence": egfr_ev,
            "uacr_evidence": uacr_ev,
            "missing_information_and_limitations": missing_limitations,
            "non_diagnostic_disclaimer": (
                "Clinical decision-support summary only. Longitudinal laboratory persistence "
                "does not independently establish a Chronic Kidney Disease (CKD) diagnosis."
            ),
        }
