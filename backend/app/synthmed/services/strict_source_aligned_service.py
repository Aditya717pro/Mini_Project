from __future__ import annotations

import json
import logging
import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException, status

STRATEGY_ID = "StrictSourceAligned"
STRATEGY_LABEL = "Source-Aligned Generation (Medical Numerical Perturbation)"
ENGINE_ID = "MedicalNumericalPerturbation"
LEGACY_ENGINE_ID = "RowAlignedPerturbation"
ENGINE_LABEL = "Medical Numerical Perturbation"
DISTRIBUTION_STRATEGY_ID = "DistributionBased"
DISTRIBUTION_STRATEGY_LABEL = "Distribution-Based Synthetic Generation"
STRATEGY_ALIASES = {
    "strictsourcealigned": STRATEGY_ID,
    "strictsourcealignedgeneration": STRATEGY_ID,
    "sourcealigned": STRATEGY_ID,
    "sourcealignedgeneration": STRATEGY_ID,
    "medicalnumericalperturbation": STRATEGY_ID,
    "rowalignedperturbation": STRATEGY_ID,
    "strict": STRATEGY_ID,
    "distributionbased": DISTRIBUTION_STRATEGY_ID,
    "distributionbasedgeneration": DISTRIBUTION_STRATEGY_ID,
}
MAX_ABSOLUTE_TOLERANCE = 5.0
BMI_TOLERANCE = 0.1
FIELD_TOLERANCE_CAPS: dict[str, float] = {
    "Body_Temperature": 0.5,
    "Heart_Rate": 3.0,
    "Respiratory_Rate": 2.0,
    "SpO2": 1.0,
}
DISCRETE_SCORE_MAX_VALUES = 5
DISCRETE_SCORE_MAX_VALUE = 10

logger = logging.getLogger(__name__)

MEASUREMENT_ENVELOPES: dict[str, tuple[float, float]] = {
    "Systolic_BP": (40, 300),
    "Diastolic_BP": (20, 200),
    "Heart_Rate": (20, 300),
    "Respiratory_Rate": (4, 80),
    "SpO2": (50, 100),
    "BMI": (8, 90),
    "Body_Temperature": (30, 45),
    "Glucose": (20, 800),
    "Cholesterol": (50, 600),
    "Creatinine": (0.1, 20),
    "Haemoglobin": (2, 25),
}
MEASUREMENT_NAME_ALIASES: dict[str, str] = {
    "systolicbp": "Systolic_BP",
    "systolicbpmmhg": "Systolic_BP",
    "sbp": "Systolic_BP",
    "diastolicbp": "Diastolic_BP",
    "diastolicbpmmhg": "Diastolic_BP",
    "dbp": "Diastolic_BP",
    "heartrate": "Heart_Rate",
    "heartratebpm": "Heart_Rate",
    "respiratoryrate": "Respiratory_Rate",
    "resprate": "Respiratory_Rate",
    "spo2": "SpO2",
    "oxygen saturation": "SpO2",
    "oxygensaturation": "SpO2",
    "bmi": "BMI",
    "bodymassindex": "BMI",
    "bodytemperature": "Body_Temperature",
    "temperature": "Body_Temperature",
    "temperaturec": "Body_Temperature",
    "glucose": "Glucose",
    "glucosemgdl": "Glucose",
    "bloodglucose": "Glucose",
    "cholesterol": "Cholesterol",
    "totalcholesterol": "Cholesterol",
    "creatinine": "Creatinine",
    "haemoglobin": "Haemoglobin",
    "hemoglobin": "Haemoglobin",
}


def _json_safe(value: Any) -> Any:
    if isinstance(value, np.generic):
        return _json_safe(value.item())
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    return value


@dataclass
class StrictGenerationResult:
    frame: pd.DataFrame
    validation: dict[str, Any]
    rejection: dict[str, Any]
    warnings: list[str]
    positions: list[int]


class StrictGenerationRejection(RuntimeError):
    def __init__(
        self,
        detail: str,
        public_message: str,
        diagnostics: list[dict[str, Any]],
    ) -> None:
        super().__init__(detail)
        self.public_message = public_message
        self.diagnostics = diagnostics


def _interval_bounds(
    config: dict[str, Any], column: str, position: int
) -> tuple[float, float, int] | None:
    conversions = config.get("numericRangeConversions") or {}
    details = (conversions.get("columns") or {}).get(column) or {}
    rows = details.get("rowIntervals") or []
    if not isinstance(rows, (list, tuple)) or position < 0 or position >= len(rows):
        return None
    item = rows[position]
    if not isinstance(item, dict):
        return None
    try:
        lower = float(item["lower"])
        upper = float(item["upper"])
    except (KeyError, TypeError, ValueError):
        return None
    if not math.isfinite(lower) or not math.isfinite(upper) or lower > upper:
        return None
    decimals = int(item.get("decimals", 0) or 0)
    return lower, upper, max(0, min(decimals, 6))


def _discrete_values(series: pd.Series) -> list[int] | None:
    if pd.api.types.is_bool_dtype(series) or not pd.api.types.is_integer_dtype(series):
        return None
    values: list[int] = []
    for value in series.dropna().tolist():
        number, valid = _numbers(value)
        if not valid or number is None or number != int(number):
            return None
        if number < 0 or number > DISCRETE_SCORE_MAX_VALUE:
            return None
        values.append(int(number))
    unique = sorted(set(values))
    if 1 < len(unique) <= DISCRETE_SCORE_MAX_VALUES:
        return unique
    return None


def _domain_bounds(original: float, measurement: str | None) -> tuple[float | None, float | None]:
    """Domain limits implied by source value and measurement.

    Non-negative source measurements must never become negative. This is a
    domain constraint (counts/procedures/lab values/etc.), not a silent
    replacement of invalid values with zero.
    """
    lower: float | None = 0.0 if original >= 0 else None
    upper: float | None = None
    envelope = MEASUREMENT_ENVELOPES.get(measurement or "")
    if envelope and envelope[0] <= original <= envelope[1]:
        env_lower, env_upper = envelope
        lower = env_lower if lower is None else max(lower, env_lower)
        upper = env_upper if upper is None else min(upper, env_upper)
    return lower, upper


def _feasible_numeric_bounds(
    original: float,
    tolerance: float,
    decimals: int,
    bounds: tuple[float, float, int] | None,
    measurement: str | None,
) -> tuple[float, float, int]:
    scale = 10 ** max(0, decimals)
    lower = original - tolerance
    upper = original + tolerance
    domain_lower, domain_upper = _domain_bounds(original, measurement)
    if domain_lower is not None:
        lower = max(lower, domain_lower)
    if domain_upper is not None:
        upper = min(upper, domain_upper)
    use_decimals = decimals
    if bounds is not None:
        interval_lower, interval_upper, interval_decimals = bounds
        # Only apply the source interval when the source itself is inside it;
        # out-of-interval source values are preserved/frozen elsewhere.
        if _within_interval(original, bounds):
            lower = max(lower, interval_lower)
            upper = min(upper, interval_upper)
            use_decimals = max(use_decimals, interval_decimals)
    # Snap to the representable grid used by variation/validation.
    lower = math.ceil(lower * scale - 1e-9) / scale
    upper = math.floor(upper * scale + 1e-9) / scale
    if lower > upper:
        # No representable perturbation satisfies all constraints; keep original.
        lower = upper = round(float(original), use_decimals)
    return round(lower, use_decimals), round(upper, use_decimals), use_decimals


def _apply_value_constraints(
    value: float,
    bounds: tuple[float, float, int] | None,
    allowed: list[int] | None,
    *,
    original: float | None = None,
    measurement: str | None = None,
    tolerance: float | None = None,
) -> float:
    constrained = float(value)
    if bounds is not None:
        lower, upper, decimals = bounds
        constrained = round(constrained, decimals)
        constrained = min(max(constrained, lower), upper)
    if tolerance is not None and original is not None:
        constrained = min(max(constrained, original - tolerance), original + tolerance)
    if original is not None and original >= 0:
        constrained = max(constrained, 0.0)
    if measurement:
        envelope = MEASUREMENT_ENVELOPES.get(measurement)
        if envelope and original is not None and envelope[0] <= original <= envelope[1]:
            constrained = min(max(constrained, envelope[0]), envelope[1])
    if allowed:
        constrained = float(min(allowed, key=lambda item: (abs(item - constrained), item)))
        # Allowed-value snapping can cross a hard domain/tolerance bound; keep the
        # nearest allowed value that also satisfies those rules.
        candidates = list(allowed)
        if original is not None and original >= 0:
            candidates = [item for item in candidates if item >= 0]
        if tolerance is not None and original is not None:
            in_tol = [item for item in candidates if abs(float(item) - original) <= tolerance + 1e-9]
            if in_tol:
                candidates = in_tol
        if measurement and original is not None:
            envelope = MEASUREMENT_ENVELOPES.get(measurement)
            if envelope and envelope[0] <= original <= envelope[1]:
                in_env = [item for item in candidates if envelope[0] <= float(item) <= envelope[1]]
                if in_env:
                    candidates = in_env
        if candidates:
            constrained = float(min(candidates, key=lambda item: (abs(float(item) - float(value)), float(item))))
    if original is not None and original >= 0:
        constrained = max(constrained, 0.0)
    return constrained


def _within_interval(
    value: float | None, bounds: tuple[float, float, int] | None
) -> bool:
    if bounds is None:
        return True
    return value is not None and bounds[0] - 1e-9 <= value <= bounds[1] + 1e-9


def _add_issue(
    issues: dict[tuple[str, str, str], dict[str, Any]],
    *,
    attempt: int,
    rule: str,
    column: str,
    expected: str,
    actual: str,
    category: str,
    row_index: int,
    source_value: Any,
    generated_value: Any,
    relevant: bool = True,
) -> None:
    key = (rule, column, expected)
    issue = issues.setdefault(
        key,
        {
            "attempt": int(attempt),
            "failedValidationRule": rule,
            "column": column,
            "expectedCondition": expected,
            "actual": actual,
            "affectedRecords": 0,
            "issueCategory": category,
            "rejectionRelevant": bool(relevant),
            "sampleValues": [],
        },
    )
    issue["affectedRecords"] += 1
    if len(issue["sampleValues"]) < 3:
        issue["sampleValues"].append(
            {
                "row": int(row_index),
                "source": _json_safe(source_value),
                "generated": _json_safe(generated_value),
            }
        )


def _collect_source_diagnostics(
    source_rows: list[pd.Series],
    positions: list[int],
    numeric_columns: list[str],
    interval_by_column: dict[str, list[tuple[float, float, int] | None]],
    allowed_values: dict[str, list[int] | None],
    frozen_columns: list[set[str]],
    frozen_reasons: list[dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    issues: dict[tuple[str, str, str], dict[str, Any]] = {}
    frozen_reasons = frozen_reasons or []
    for row_index, source_row in enumerate(source_rows):
        reasons = frozen_reasons[row_index] if row_index < len(frozen_reasons) else {}
        for column in numeric_columns:
            source_value = source_row.get(column)
            bounds = interval_by_column.get(column, [None] * len(source_rows))[row_index]
            allowed = allowed_values.get(column)
            if _is_missing_value(source_value):
                _add_issue(
                    issues,
                    attempt=0,
                    rule="missing_value_preserved",
                    column=column,
                    expected="explicitly missing source value preserved unchanged",
                    actual="missing",
                    category="source",
                    row_index=positions[row_index],
                    source_value=source_value,
                    generated_value=None,
                    relevant=False,
                )
                continue
            original, valid = _numbers(source_value)
            if not valid or original is None:
                _add_issue(
                    issues,
                    attempt=0,
                    rule="source_value_not_numeric",
                    column=column,
                    expected="source value is a finite number or an explicitly missing value",
                    actual=str(source_value),
                    category="source",
                    row_index=positions[row_index],
                    source_value=source_value,
                    generated_value=None,
                    relevant=False,
                )
                continue
            if original < 0:
                _add_issue(
                    issues,
                    attempt=0,
                    rule="source_value_negative",
                    column=column,
                    expected="negative source value preserved unchanged",
                    actual=str(original),
                    category="source",
                    row_index=positions[row_index],
                    source_value=source_value,
                    generated_value=None,
                    relevant=False,
                )
            if bounds is not None and not _within_interval(original, bounds):
                _add_issue(
                    issues,
                    attempt=0,
                    rule="source_value_outside_interval",
                    column=column,
                    expected=f"source value within [{bounds[0]:g}, {bounds[1]:g}]",
                    actual=str(original),
                    category="source",
                    row_index=positions[row_index],
                    source_value=source_value,
                    generated_value=None,
                    relevant=False,
                )
            if allowed and int(original) not in allowed:
                _add_issue(
                    issues,
                    attempt=0,
                    rule="source_value_outside_allowed_set",
                    column=column,
                    expected=f"source value in {allowed}",
                    actual=str(original),
                    category="source",
                    row_index=positions[row_index],
                    source_value=source_value,
                    generated_value=None,
                    relevant=False,
                )
        reported = {str(issue["column"]) for issue in issues.values()}
        for column, reason in reasons.items():
            if column in reported:
                continue
            _add_issue(
                issues,
                attempt=0,
                rule="source_value_preserved",
                column=column,
                expected=reason,
                actual=str(source_row.get(column)),
                category="source",
                row_index=positions[row_index],
                source_value=source_row.get(column),
                generated_value=None,
                relevant=False,
            )
    if not issues:
        return [
            {
                "attempt": 0,
                "failedValidationRule": "source_precheck",
                "column": ", ".join(numeric_columns) or "none",
                "expectedCondition": "source values usable before perturbation",
                "actual": "clean",
                "affectedRecords": 0,
                "issueCategory": "source",
                "rejectionRelevant": False,
                "sampleValues": [],
            }
        ]
    return [_json_safe(issue) for issue in issues.values()]


def _collect_attempt_diagnostics(
    *,
    attempt: int,
    source_rows: list[pd.Series],
    candidates: list[dict[str, Any]],
    positions: list[int],
    numeric_columns: list[str],
    protected: set[str],
    measurements: dict[str, str],
    tolerances: dict[str, float],
    interval_by_column: dict[str, list[tuple[float, float, int] | None]],
    allowed_values: dict[str, list[int] | None],
    frozen_columns: list[set[str]],
) -> list[dict[str, Any]]:
    issues: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row_index, (source_row, candidate) in enumerate(zip(source_rows, candidates, strict=True)):
        frozen = frozen_columns[row_index] if row_index < len(frozen_columns) else set()
        for column in numeric_columns:
            if column in frozen:
                continue
            original_value = source_row.get(column)
            generated_value = candidate.get(column)
            original, original_valid = _numbers(original_value)
            generated, generated_valid = _numbers(generated_value)
            if not original_valid or original is None:
                if not _same_value(original_value, generated_value):
                    _add_issue(
                        issues,
                        attempt=attempt,
                        rule="missing_value_changed",
                        column=column,
                        expected="missing source value preserved",
                        actual=str(generated_value),
                        category="generation",
                        row_index=positions[row_index],
                        source_value=original_value,
                        generated_value=generated_value,
                    )
                continue
            if not generated_valid or generated is None:
                _add_issue(
                    issues,
                    attempt=attempt,
                    rule="invalid_generated_value",
                    column=column,
                    expected="finite numeric generated value",
                    actual=str(generated_value),
                    category="generation",
                    row_index=positions[row_index],
                    source_value=original_value,
                    generated_value=generated_value,
                )
                continue
            if abs(generated - original) > tolerances[column] + 1e-9:
                _add_issue(
                    issues,
                    attempt=attempt,
                    rule="numeric_tolerance_exceeded",
                    column=column,
                    expected=f"absolute change <= {tolerances[column]:g}",
                    actual=f"change={abs(generated - original):g}",
                    category="generation",
                    row_index=positions[row_index],
                    source_value=original_value,
                    generated_value=generated_value,
                )
            if generated < 0 and original >= 0:
                _add_issue(
                    issues,
                    attempt=attempt,
                    rule="non_negative_constraint",
                    column=column,
                    expected="generated value >= 0 when the source value is >= 0",
                    actual=str(generated),
                    category="generation",
                    row_index=positions[row_index],
                    source_value=original_value,
                    generated_value=generated_value,
                )
            envelope = MEASUREMENT_ENVELOPES.get(measurements.get(column, ""))
            if envelope and envelope[0] <= original <= envelope[1] and not (
                envelope[0] <= generated <= envelope[1]
            ):
                _add_issue(
                    issues,
                    attempt=attempt,
                    rule="measurement_envelope_violation",
                    column=column,
                    expected=f"generated value within [{envelope[0]:g}, {envelope[1]:g}]",
                    actual=str(generated),
                    category="generation",
                    row_index=positions[row_index],
                    source_value=original_value,
                    generated_value=generated_value,
                )
            bounds = interval_by_column.get(column, [None] * len(source_rows))[row_index]
            if bounds is not None and _within_interval(original, bounds) and not _within_interval(
                generated, bounds
            ):
                _add_issue(
                    issues,
                    attempt=attempt,
                    rule="numeric_interval_violation",
                    column=column,
                    expected=f"generated value within source interval [{bounds[0]:g}, {bounds[1]:g}]",
                    actual=str(generated),
                    category="generation",
                    row_index=positions[row_index],
                    source_value=original_value,
                    generated_value=generated_value,
                )
            allowed = allowed_values.get(column)
            if allowed and not any(
                math.isclose(generated, value, rel_tol=0.0, abs_tol=1e-9) for value in allowed
            ):
                _add_issue(
                    issues,
                    attempt=attempt,
                    rule="discrete_value_violation",
                    column=column,
                    expected=f"generated value in {allowed}",
                    actual=str(generated),
                    category="generation",
                    row_index=positions[row_index],
                    source_value=original_value,
                    generated_value=generated_value,
                )
        for column in protected:
            if column in candidate and not _same_value(
                source_row.get(column), candidate.get(column)
            ):
                _add_issue(
                    issues,
                    attempt=attempt,
                    rule="protected_value_changed",
                    column=column,
                    expected="protected value matches its source row",
                    actual=str(candidate.get(column)),
                    category="generation",
                    row_index=positions[row_index],
                    source_value=source_row.get(column),
                    generated_value=candidate.get(column),
                )
    if not issues:
        return [
            {
                "attempt": int(attempt),
                "failedValidationRule": "none",
                "column": ", ".join(numeric_columns) or "none",
                "expectedCondition": "all strict validation rules pass",
                "actual": "no row-level violation detected",
                "affectedRecords": 0,
                "issueCategory": "validation",
                "rejectionRelevant": False,
                "sampleValues": [],
            }
        ]
    return [_json_safe(issue) for issue in issues.values()]


def _public_rejection_message(diagnostics: list[dict[str, Any]]) -> str:
    failed = [
        item
        for item in diagnostics
        if item.get("affectedRecords", 0) > 0 and item.get("rejectionRelevant", True)
    ]
    if not failed:
        return "Source-aligned generation could not satisfy strict validation; no synthetic artifact was saved."
    primary = sorted(
        failed,
        key=lambda item: (-int(item.get("affectedRecords", 0)), int(item.get("attempt", 0))),
    )[0]
    rule = str(primary.get("failedValidationRule", "strict validation")).replace("_", " ")
    column = str(primary.get("column", "a source column"))
    return (
        f"Source-aligned generation could not satisfy {rule} for {column}; "
        "no synthetic artifact was saved."
    )


def _log_diagnostics(attempt: int, diagnostics: list[dict[str, Any]]) -> None:
    logger.warning(
        "Strict source-aligned attempt %s diagnostics: %s",
        attempt,
        json.dumps(_json_safe(diagnostics), ensure_ascii=False, default=str),
    )


def _strategy_key(value: Any) -> str:
    return str(value or "").strip().lower().replace("_", "").replace("-", "").replace(" ", "")


def normalize_strategy(config: dict[str, Any]) -> str:
    raw = config.get("generationStrategy") or config.get("generationMethod")
    if raw is None:
        return STRATEGY_ID
    return STRATEGY_ALIASES.get(_strategy_key(raw), STRATEGY_ID)


def validate_requested_strategy(config: dict[str, Any]) -> str:
    raw = config.get("generationStrategy")
    if raw is None or not str(raw).strip():
        strategy = STRATEGY_ID
    else:
        strategy = STRATEGY_ALIASES.get(_strategy_key(raw))
        if strategy is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    f"Invalid generationStrategy {raw!r}; expected StrictSourceAligned "
                    "(Medical Numerical Perturbation) or DistributionBased. "
                    "Generation will not silently fall back to a model-based strategy."
                ),
            )
    source_preserving = bool(config.get("sourcePreservingMode"))
    if source_preserving and strategy != STRATEGY_ID:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "sourcePreservingMode=true requires generationStrategy StrictSourceAligned "
                "(Medical Numerical Perturbation)."
            ),
        )
    config["generationStrategy"] = strategy
    config["sourcePreservingMode"] = strategy == STRATEGY_ID
    return strategy


def is_strict(config: dict[str, Any]) -> bool:
    return normalize_strategy(config) == STRATEGY_ID


def _normalise_name(value: Any) -> str:
    return "".join(ch for ch in str(value).lower() if ch.isalnum())


def _resolve_column(columns: list[str], *candidates: str) -> str | None:
    lookup = {_normalise_name(column): column for column in columns}
    for candidate in candidates:
        resolved = lookup.get(_normalise_name(candidate))
        if resolved:
            return resolved
    return None


def _column_mapping(columns: list[str]) -> dict[str, str | None]:
    return {
        "age": _resolve_column(columns, "Age", "Age_Years", "Patient_Age"),
        "gender": _resolve_column(columns, "Gender", "Sex", "Sex_at_birth"),
        "disease": _resolve_column(columns, "Disease", "Diagnosis"),
        "disease_level": _resolve_column(columns, "Disease_Level", "Severity", "Severity_Level"),
        "height_cm": _resolve_column(columns, "Height_cm", "Height", "height_cm"),
        "height_m": _resolve_column(columns, "Height_m", "height_m"),
        "weight_kg": _resolve_column(columns, "Weight_kg", "Weight", "weight_kg"),
        "weight_lb": _resolve_column(columns, "Weight_lb", "weight_lb"),
        "bmi": _resolve_column(columns, "BMI", "Body_Mass_Index", "bmi"),
        "systolic_bp": _resolve_column(columns, "Systolic_BP_mmHg", "Systolic_BP", "SBP", "systolic_bp"),
        "diastolic_bp": _resolve_column(columns, "Diastolic_BP_mmHg", "Diastolic_BP", "DBP", "diastolic_bp"),
    }


def _height_metres(row: pd.Series | dict[str, Any], mapping: dict[str, str | None]) -> float | None:
    height_cm = mapping.get("height_cm")
    if height_cm:
        value, valid = _numbers(row.get(height_cm))
        if valid and value is not None:
            return value / 100.0
    height_m = mapping.get("height_m")
    if height_m:
        value, valid = _numbers(row.get(height_m))
        if valid and value is not None:
            return value
    return None


def _weight_kilograms(row: pd.Series | dict[str, Any], mapping: dict[str, str | None]) -> float | None:
    weight_kg = mapping.get("weight_kg")
    if weight_kg:
        value, valid = _numbers(row.get(weight_kg))
        if valid and value is not None:
            return value
    weight_lb = mapping.get("weight_lb")
    if weight_lb:
        value, valid = _numbers(row.get(weight_lb))
        if valid and value is not None:
            return value * 0.45359237
    return None


def _numbers(value: Any) -> tuple[float | None, bool]:
    if value is None or isinstance(value, bool):
        return None, False
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None, False
    if not math.isfinite(number):
        return None, False
    return number, True


def _is_missing_value(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    try:
        missing = pd.isna(value)
    except (TypeError, ValueError):
        return False
    return bool(missing) if isinstance(missing, (bool, np.bool_)) else False


def _matches(value: Any, condition: dict[str, Any]) -> bool:
    expected = condition.get("value")
    actual_number, actual_is_number = _numbers(value)
    expected_number, expected_is_number = _numbers(expected)
    if actual_is_number and expected_is_number:
        return math.isclose(actual_number or 0.0, expected_number or 0.0, rel_tol=0.0, abs_tol=1e-9)
    if pd.isna(value) or expected is None:
        return False
    return str(value).strip() == str(expected).strip()


def select_source_rows(
    frame: pd.DataFrame, conditions: list[dict[str, Any]] | None = None
) -> list[int]:
    items = [dict(item) for item in (conditions or []) if isinstance(item, dict)]
    positions: list[int] = []
    for position in range(len(frame)):
        row = frame.iloc[position]
        if all(_matches(row.get(str(item.get("column") or "")), item) for item in items):
            positions.append(position)
    if not positions:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Strict source-aligned generation found no source rows matching the requested conditions.",
        )
    return positions


def _decimal_places(series: pd.Series) -> int:
    if pd.api.types.is_integer_dtype(series):
        return 0
    values = series.dropna().astype(str).head(100)
    places = 0
    for value in values:
        text = value.strip()
        if "." not in text or "e" in text.lower():
            continue
        digits = text.split(".", 1)[1].rstrip("0")
        places = max(places, len(digits))
    return min(places, 6)


def _measurement_for_column(column: str) -> str | None:
    key = _normalise_name(column)
    return MEASUREMENT_NAME_ALIASES.get(key)


def _within_envelope(value: float | None, measurement: str | None) -> bool:
    envelope = MEASUREMENT_ENVELOPES.get(measurement or "")
    return envelope is None or (value is not None and envelope[0] <= value <= envelope[1])


def _tolerance(config: dict[str, Any], column: str, age_column: str | None) -> float:
    if age_column is not None and column == age_column:
        return 0.0
    explicit = config.get("numericTolerances") or {}
    configured: Any = None
    if isinstance(explicit, dict) and column in explicit:
        configured = explicit.get(column)
    else:
        configured = config.get("numericTolerance")
    number, valid = _numbers(configured)
    if not valid or number is None:
        number = 5.0
    measurement = _measurement_for_column(column)
    cap = FIELD_TOLERANCE_CAPS.get(measurement or "", MAX_ABSOLUTE_TOLERANCE)
    return float(min(max(number, 0.0), cap, MAX_ABSOLUTE_TOLERANCE))


def _protected_columns(
    source: pd.DataFrame, approved: list[str], config: dict[str, Any], age_column: str | None
) -> set[str]:
    profile = (config.get("clinicalSetup") or {}).get("medicalProfile") or config.get("medicalProfile") or {}
    protected = set(config.get("protectedAttributes") or config.get("protectedColumns") or [])
    protected.update(str(column) for column in (config.get("categoricalColumns") or []))
    if age_column:
        protected.add(age_column)
    for item in profile.get("columns", []) if isinstance(profile.get("columns"), list) else []:
        if not isinstance(item, dict):
            continue
        column = str(item.get("originalName") or "")
        role = str(item.get("role") or "")
        if column in approved and role in {"Disease", "Disease_Level", "Demographic"} and column != age_column:
            protected.add(column)
    for column in approved:
        if column == age_column:
            continue
        if pd.api.types.is_bool_dtype(source[column]) or not pd.api.types.is_numeric_dtype(source[column]):
            protected.add(column)
    protected_candidates = (
        ("Gender", "Sex", "Sex_at_birth"),
        ("Disease", "Diagnosis"),
        ("Disease_Level", "Severity", "Severity_Level"),
        ("Symptoms", "Symptom", "Signs"),
        ("Comorbidities", "Comorbidity"),
    )
    for candidates in protected_candidates:
        column = _resolve_column(approved, *candidates)
        if column:
            protected.add(column)
    return protected & set(approved)


def _measurement_columns(config: dict[str, Any], approved: list[str]) -> dict[str, str]:
    profile = (config.get("clinicalSetup") or {}).get("medicalProfile") or config.get("medicalProfile") or {}
    result: dict[str, str] = {}
    for item in profile.get("columns", []) if isinstance(profile.get("columns"), list) else []:
        if not isinstance(item, dict):
            continue
        column = str(item.get("originalName") or "")
        measurement = str(item.get("measurement") or item.get("standardisedName") or "")
        if column in approved and measurement in MEASUREMENT_ENVELOPES:
            result[column] = measurement
    for column in approved:
        if column in result:
            continue
        measurement = _measurement_for_column(column)
        if measurement and measurement in MEASUREMENT_ENVELOPES:
            result[column] = measurement
    return result


def _variation(
    rng: np.random.Generator,
    original: float,
    tolerance: float,
    decimals: int,
    *,
    lower: float | None = None,
    upper: float | None = None,
) -> float:
    scale = 10**max(0, decimals)
    low = original - tolerance if lower is None else lower
    high = original + tolerance if upper is None else upper
    min_step = int(math.ceil(low * scale - original * scale - 1e-9))
    max_step = int(math.floor(high * scale - original * scale + 1e-9))
    if min_step > max_step:
        return round(float(original), decimals)
    step = int(rng.integers(min_step, max_step + 1))
    return round(float(original) + step / scale, decimals)


def _enforce_perturbation_diversity(
    candidates: list[dict[str, Any]],
    source_rows: list[pd.Series],
    numeric_columns: list[str],
    tolerances: dict[str, float],
    precisions: dict[str, int],
    measurement_by_column: dict[str, str | None] | None = None,
    interval_by_column: dict[str, list[tuple[float, float, int] | None]] | None = None,
    allowed_values: dict[str, list[int] | None] | None = None,
) -> None:
    if len(candidates) < 2:
        return
    measurement_by_column = measurement_by_column or {}
    interval_by_column = interval_by_column or {}
    allowed_values = allowed_values or {}
    for column in numeric_columns:
        scale = 10 ** precisions.get(column, 0)
        steps = int(math.floor(tolerances[column] * scale + 1e-9))
        if steps < 1:
            continue
        deltas: list[tuple[int, int, float]] = []
        for index, candidate in enumerate(candidates):
            original, valid = _numbers(source_rows[index].get(column))
            generated, generated_valid = _numbers(candidate.get(column))
            if valid and generated_valid and original is not None and generated is not None:
                deltas.append(
                    (index, int(round((generated - original) * scale)), original)
                )
        if len(deltas) < 2 or len({delta for _, delta, _ in deltas}) > 1:
            continue
        current = deltas[0][1]
        measurement = measurement_by_column.get(column)
        bounds_list = interval_by_column.get(column) or []
        allowed = allowed_values.get(column)
        for replacement in (0, 1, -1, 2, -2, current - 1, current + 1, -steps, steps):
            if replacement == current or abs(replacement) > steps:
                continue
            index, _, original = deltas[-1]
            bounds = bounds_list[index] if index < len(bounds_list) else None
            feasible_lower, feasible_upper, use_decimals = _feasible_numeric_bounds(
                original,
                tolerances[column],
                precisions.get(column, 0),
                bounds,
                measurement,
            )
            new_value = _apply_value_constraints(
                round(original + replacement / scale, use_decimals),
                (feasible_lower, feasible_upper, use_decimals),
                allowed,
                original=original,
                measurement=measurement,
                tolerance=tolerances[column],
            )
            if abs(new_value - original) > tolerances[column] + 1e-9:
                continue
            if original >= 0 and new_value < 0:
                continue
            if not _within_envelope(new_value, measurement):
                continue
            candidates[index][column] = new_value
            break


def _same_value(original: Any, generated: Any) -> bool:
    original_missing = _is_missing_value(original)
    generated_missing = _is_missing_value(generated)
    if original_missing or generated_missing:
        return original_missing and generated_missing
    if isinstance(original, (bool, np.bool_)) or isinstance(generated, (bool, np.bool_)):
        boolean = original if isinstance(original, (bool, np.bool_)) else generated
        other = generated if isinstance(original, (bool, np.bool_)) else original
        other_number, other_valid = _numbers(other)
        if other_valid and other_number in (0.0, 1.0):
            return bool(boolean) == bool(other_number)
    original_number, original_is_number = _numbers(original)
    generated_number, generated_is_number = _numbers(generated)
    if original_is_number and generated_is_number:
        return math.isclose(original_number or 0.0, generated_number or 0.0, rel_tol=0.0, abs_tol=1e-9)
    return str(original).strip() == str(generated).strip()


def _row_is_consistent(
    source_row: pd.Series,
    candidate: dict[str, Any],
    numeric_columns: list[str],
    column_mapping: dict[str, str | None],
    measurements: dict[str, str],
    tolerances: dict[str, float],
    protected: set[str] | None = None,
    frozen: set[str] | None = None,
    interval_by_column: dict[str, tuple[float, float, int] | None] | None = None,
    allowed_by_column: dict[str, list[int] | None] | None = None,
) -> bool:
    protected = protected or set()
    frozen = frozen or set()
    interval_by_column = interval_by_column or {}
    allowed_by_column = allowed_by_column or {}
    for column in numeric_columns:
        if column in frozen:
            if not _same_value(source_row.get(column), candidate.get(column)):
                return False
            continue
        original, valid = _numbers(source_row.get(column))
        generated, generated_valid = _numbers(candidate.get(column))
        if not valid or _is_missing_value(source_row.get(column)):
            if not _same_value(source_row.get(column), candidate.get(column)):
                return False
            continue
        if not generated_valid or generated is None or original is None:
            return False
        if generated < 0 and original >= 0:
            return False
        if abs(generated - original) > tolerances[column] + 1e-9:
            return False
        envelope = MEASUREMENT_ENVELOPES.get(measurements.get(column, ""))
        if envelope and envelope[0] <= original <= envelope[1]:
            if not envelope[0] <= generated <= envelope[1]:
                return False
        elif envelope and not (envelope[0] <= original <= envelope[1]):
            if not _same_value(source_row.get(column), candidate.get(column)):
                return False
        bounds = interval_by_column.get(column)
        if bounds is not None and _within_interval(original, bounds) and not _within_interval(
            generated, bounds
        ):
            return False
        allowed = allowed_by_column.get(column)
        if allowed and not any(
            math.isclose(generated, value, rel_tol=0.0, abs_tol=1e-9) for value in allowed
        ):
            return False
    height = column_mapping.get("height_cm") or column_mapping.get("height_m")
    weight = column_mapping.get("weight_kg") or column_mapping.get("weight_lb")
    bmi = column_mapping.get("bmi")
    if height and weight and bmi and all(column in candidate for column in (height, weight, bmi)):
        source_b, b_valid = _numbers(source_row.get(bmi))
        source_h_metres = _height_metres(source_row, column_mapping)
        source_w_kg = _weight_kilograms(source_row, column_mapping)
        generated_h_metres = _height_metres(candidate, column_mapping)
        generated_w_kg = _weight_kilograms(candidate, column_mapping)
        generated_b, gen_b_valid = _numbers(candidate.get(bmi))
        if bmi in protected:
            if not _same_value(source_row.get(bmi), candidate.get(bmi)):
                return False
        elif all(
            value is not None
            for value in (
                source_b,
                source_h_metres,
                source_w_kg,
                generated_b,
                generated_h_metres,
                generated_w_kg,
            )
        ) and b_valid and gen_b_valid and source_h_metres > 0 and generated_h_metres > 0:
            source_consistent = (
                abs(source_b - source_w_kg / (source_h_metres**2)) <= BMI_TOLERANCE
            )
            if source_consistent:
                generated_expected = generated_w_kg / (generated_h_metres**2)
                if abs(generated_b - generated_expected) > BMI_TOLERANCE:
                    return False
            elif not all(
                _same_value(source_row.get(column), candidate.get(column)) for column in (height, weight, bmi)
            ):
                return False
    systolic = column_mapping.get("systolic_bp")
    diastolic = column_mapping.get("diastolic_bp")
    if systolic and diastolic and systolic in candidate and diastolic in candidate:
        source_s, source_s_valid = _numbers(source_row.get(systolic))
        source_d, source_d_valid = _numbers(source_row.get(diastolic))
        gen_s, gen_s_valid = _numbers(candidate.get(systolic))
        gen_d, gen_d_valid = _numbers(candidate.get(diastolic))
        if all([source_s_valid, source_d_valid, gen_s_valid, gen_d_valid]):
            if source_s is not None and source_d is not None and source_s > source_d:
                if gen_s is None or gen_d is None or gen_s <= gen_d:
                    return False
            elif not all(
                _same_value(source_row.get(column), candidate.get(column)) for column in (systolic, diastolic)
            ):
                return False
    return True


def _output_series(source: pd.Series, values: list[Any]) -> pd.Series:
    if pd.api.types.is_integer_dtype(source) and all(not pd.isna(value) for value in values):
        return pd.Series([int(float(value)) for value in values], dtype="int64")
    converted = pd.to_numeric(pd.Series(values, dtype="object"), errors="coerce")
    return converted.astype("float64")


def _validate_alignment(
    *,
    subset: pd.DataFrame,
    output: pd.DataFrame,
    columns: list[str],
    positions: list[int],
    config: dict[str, Any],
    mapping: dict[str, str | None],
    protected: set[str],
    numeric_columns: list[str],
    tolerances: dict[str, float],
    bmi_source_inconsistent: int,
    warnings: list[str],
    total_attempts: int,
) -> dict[str, Any]:
    missing_output_columns = [column for column in columns if column not in output.columns]
    extra_output_columns = [column for column in output.columns if column not in columns]
    comparison_columns = [column for column in columns if column in output.columns]
    aligned_output = output.loc[:, comparison_columns]
    expected_count = len(positions)
    generated_count = len(output)
    missing_records = max(0, expected_count - generated_count)
    extra_records = max(0, generated_count - expected_count)
    comparison_count = min(expected_count, generated_count)

    category_keys = {
        "gender": mapping.get("gender"),
        "disease": mapping.get("disease"),
        "disease_level": mapping.get("disease_level"),
    }
    category_mismatches: dict[str, int] = defaultdict(int)
    for kind, column in category_keys.items():
        if not column or column not in comparison_columns:
            continue
        for index in range(comparison_count):
            position = positions[index]
            if not _same_value(subset[column].iloc[position], aligned_output[column].iloc[index]):
                category_mismatches[kind] += 1
    protected_mismatches = sum(
        1
        for column in protected
        if column in comparison_columns
        for index in range(comparison_count)
        if not _same_value(subset[column].iloc[positions[index]], aligned_output[column].iloc[index])
    )

    age_deviations: list[int] = []
    age_violations = 0
    age_column = mapping.get("age")
    if age_column and age_column in comparison_columns:
        source_ages = pd.to_numeric(subset[age_column].iloc[positions[:comparison_count]], errors="coerce")
        generated_ages = pd.to_numeric(aligned_output[age_column].iloc[:comparison_count], errors="coerce")
        for original, generated in zip(source_ages.tolist(), generated_ages.tolist(), strict=True):
            original_number, original_valid = _numbers(original)
            generated_number, generated_valid = _numbers(generated)
            if original_valid and generated_valid and original_number is not None and generated_number is not None:
                deviation = abs(int(round(generated_number)) - int(round(original_number)))
                age_deviations.append(deviation)
                if deviation > tolerances.get(age_column, 0.0):
                    age_violations += 1
            elif pd.isna(original) and pd.isna(generated):
                continue
            else:
                age_violations += 1

    numeric_violations: dict[str, int] = {}
    interval_violations: dict[str, int] = {}
    discrete_violations: dict[str, int] = {}
    uniform_perturbation_columns: list[str] = []
    for column in numeric_columns:
        if column not in comparison_columns:
            numeric_violations[column] = comparison_count
            continue
        violations = 0
        source_values = pd.to_numeric(subset[column].iloc[positions[:comparison_count]], errors="coerce")
        generated_values = pd.to_numeric(aligned_output[column].iloc[:comparison_count], errors="coerce")
        allowed = _discrete_values(subset[column])
        deltas: list[int] = []
        scale = 10 ** _decimal_places(subset[column])
        steps = int(math.floor(tolerances[column] * scale + 1e-9))
        for index, (original, generated) in enumerate(
            zip(source_values.tolist(), generated_values.tolist(), strict=True)
        ):
            original_number, original_valid = _numbers(original)
            generated_number, generated_valid = _numbers(generated)
            if original_valid and generated_valid and original_number is not None and generated_number is not None:
                if abs(generated_number - original_number) > tolerances[column] + 1e-9:
                    violations += 1
                bounds = _interval_bounds(config, column, positions[index])
                if bounds is not None and _within_interval(original_number, bounds) and not _within_interval(
                    generated_number, bounds
                ):
                    interval_violations[column] = interval_violations.get(column, 0) + 1
                if allowed and not any(
                    math.isclose(generated_number, value, rel_tol=0.0, abs_tol=1e-9)
                    for value in allowed
                ):
                    discrete_violations[column] = discrete_violations.get(column, 0) + 1
                deltas.append(int(round((generated_number - original_number) * scale)))
            elif not (pd.isna(original) and pd.isna(generated)):
                violations += 1
        numeric_violations[column] = violations
        if steps > 0 and len(deltas) > 1 and len(set(deltas)) == 1 and deltas[0] != 0:
            uniform_perturbation_columns.append(column)

    bmi_consistency_violations = 0
    height_column = mapping.get("height_cm") or mapping.get("height_m")
    weight_column = mapping.get("weight_kg") or mapping.get("weight_lb")
    bmi_column = mapping.get("bmi")
    if (
        height_column
        and weight_column
        and bmi_column
        and all(column in comparison_columns for column in (height_column, weight_column, bmi_column))
    ):
        for index in range(comparison_count):
            source_row = subset.iloc[positions[index]]
            generated_row = aligned_output.iloc[index]
            source_bmi, source_bmi_valid = _numbers(source_row.get(bmi_column))
            generated_bmi, generated_bmi_valid = _numbers(generated_row.get(bmi_column))
            source_height = _height_metres(source_row, mapping)
            source_weight = _weight_kilograms(source_row, mapping)
            generated_height = _height_metres(generated_row, mapping)
            generated_weight = _weight_kilograms(generated_row, mapping)
            if bmi_column in protected:
                if not _same_value(source_row.get(bmi_column), generated_row.get(bmi_column)):
                    bmi_consistency_violations += 1
                continue
            values = (
                source_bmi,
                source_height,
                source_weight,
                generated_bmi,
                generated_height,
                generated_weight,
            )
            if not all(value is not None for value in values) or not source_bmi_valid or not generated_bmi_valid:
                if not all(
                    _same_value(source_row.get(column), generated_row.get(column))
                    for column in (height_column, weight_column, bmi_column)
                ):
                    bmi_consistency_violations += 1
                continue
            if source_height <= 0 or generated_height <= 0:
                bmi_consistency_violations += 1
                continue
            source_consistent = (
                abs(source_bmi - source_weight / (source_height**2)) <= BMI_TOLERANCE
            )
            if source_consistent:
                generated_expected = generated_weight / (generated_height**2)
                if abs(generated_bmi - generated_expected) > BMI_TOLERANCE:
                    bmi_consistency_violations += 1
            elif not all(
                _same_value(source_row.get(column), generated_row.get(column))
                for column in (height_column, weight_column, bmi_column)
            ):
                bmi_consistency_violations += 1

    first_row_validation: dict[str, Any] = {
        "checked": False,
        "passed": False,
        "sourceGender": None,
        "generatedGender": None,
        "sourceAge": None,
        "generatedAge": None,
        "expectedAgeRange": None,
    }
    gender_column = mapping.get("gender")
    if (
        positions
        and age_column
        and gender_column
        and age_column in comparison_columns
        and gender_column in comparison_columns
    ):
        source_gender = subset[gender_column].iloc[positions[0]]
        generated_gender = aligned_output[gender_column].iloc[0]
        source_age, source_age_valid = _numbers(subset[age_column].iloc[positions[0]])
        generated_age, generated_age_valid = _numbers(aligned_output[age_column].iloc[0])
        tolerance = tolerances.get(age_column, 0.0)
        age_ok = bool(
            (pd.isna(source_age) and pd.isna(generated_age))
            or (
                source_age_valid
                and generated_age_valid
                and source_age is not None
                and generated_age is not None
                and abs(generated_age - source_age) <= tolerance + 1e-9
            )
        )
        gender_ok = _same_value(source_gender, generated_gender)
        first_row_validation = {
            "checked": True,
            "passed": bool(gender_ok and age_ok),
            "sourceGender": _json_safe(source_gender),
            "generatedGender": _json_safe(generated_gender),
            "sourceAge": _json_safe(source_age) if source_age_valid else None,
            "generatedAge": _json_safe(generated_age) if generated_age_valid else None,
        "expectedAgeRange": (
            [round(source_age, 2), round(source_age, 2)]
            if source_age_valid and source_age is not None
            else None
        ),
        }

    row_order_mismatches = (
        sum(category_mismatches.values())
        + protected_mismatches
        + age_violations
        + sum(numeric_violations.values())
        + len(uniform_perturbation_columns)
        + bmi_consistency_violations
        + (0 if first_row_validation["passed"] else 1 if first_row_validation["checked"] else 0)
        + missing_records
        + extra_records
    )
    within = sum(1 for value in age_deviations if value <= _tolerance(config, age_column or "", age_column))
    if bmi_source_inconsistent:
        warnings.append(
            f"{bmi_source_inconsistent} source record(s) had inconsistent BMI; height, weight and BMI were preserved."
        )
    failures: list[str] = []
    if missing_output_columns:
        failures.append("Persisted artifact is missing columns: " + ", ".join(missing_output_columns))
    if extra_output_columns:
        failures.append("Persisted artifact has unexpected columns: " + ", ".join(extra_output_columns))
    if missing_records:
        failures.append(f"{missing_records} source record(s) are missing from the generated artifact.")
    if extra_records:
        failures.append(f"{extra_records} generated record(s) have no corresponding source record.")
    if category_mismatches.get("gender"):
        failures.append(f"{category_mismatches['gender']} gender value(s) do not match their source row.")
    if category_mismatches.get("disease"):
        failures.append(f"{category_mismatches['disease']} disease value(s) do not match their source row.")
    if category_mismatches.get("disease_level"):
        failures.append(f"{category_mismatches['disease_level']} disease level value(s) do not match their source row.")
    if protected_mismatches:
        failures.append(f"{protected_mismatches} protected categorical value(s) do not match their source row.")
    if age_violations:
        failures.append(f"{age_violations} generated age(s) differ from the source age.")
    if any(numeric_violations.values()):
        failures.append(
            "Numeric tolerance violations: "
            + ", ".join(
                f"{column}={count}" for column, count in sorted(numeric_violations.items()) if count > 0
            )
        )
    if any(interval_violations.values()):
        failures.append(
            "Numeric interval violations: "
            + ", ".join(
                f"{column}={count}" for column, count in sorted(interval_violations.items()) if count > 0
            )
        )
    if any(discrete_violations.values()):
        failures.append(
            "Discrete value violations: "
            + ", ".join(
                f"{column}={count}" for column, count in sorted(discrete_violations.items()) if count > 0
            )
        )
    if uniform_perturbation_columns:
        failures.append(
            "Numeric column(s) had the same perturbation for every source row: "
            + ", ".join(sorted(uniform_perturbation_columns))
        )
    if bmi_consistency_violations:
        failures.append(
            f"{bmi_consistency_violations} generated BMI value(s) are inconsistent with generated height and weight."
        )
    if first_row_validation["checked"] and not first_row_validation["passed"]:
        failures.append(
            "First source row alignment failed: source "
            f"gender={first_row_validation['sourceGender']!r}, age={first_row_validation['sourceAge']!r}; "
            f"generated gender={first_row_validation['generatedGender']!r}, "
            f"age={first_row_validation['generatedAge']!r}."
        )
    passed = row_order_mismatches == 0 and not failures
    return {
        "enabled": True,
        "strict": True,
        "method": STRATEGY_LABEL,
        "engine": ENGINE_ID,
        "engineLabel": ENGINE_LABEL,
        "strategy": STRATEGY_ID,
        "ageColumn": age_column,
        "status": "Passed" if passed else "Failed",
        "finalValidationStatus": "Passed" if passed else "Failed",
        "passed": passed,
        "sourceRecordCount": expected_count,
        "generatedRecordCount": generated_count,
        "genderMismatchCount": int(category_mismatches.get("gender", 0)),
        "ageViolationCount": int(age_violations),
        "ageToleranceViolations": int(age_violations),
        "diseaseMismatchCount": int(category_mismatches.get("disease", 0)),
        "diseaseLevelMismatchCount": int(category_mismatches.get("disease_level", 0)),
        "protectedCategoricalMismatchCount": int(protected_mismatches),
        "protectedCategoricalMismatches": int(protected_mismatches),
        "numericViolations": dict(numeric_violations),
        "numericToleranceViolations": dict(numeric_violations),
        "numericViolationCount": int(sum(numeric_violations.values())),
        "numericIntervalViolations": dict(interval_violations),
        "discreteValueViolations": dict(discrete_violations),
        "numericTolerances": dict(tolerances),
        "uniformPerturbationColumns": sorted(uniform_perturbation_columns),
        "bmiConsistencyViolations": int(bmi_consistency_violations),
        "missingRecordCount": int(missing_records),
        "extraRecordCount": int(extra_records),
        "duplicateSourceCorrespondenceCount": 0,
        "rowOrderMismatchCount": int(row_order_mismatches),
        "rejectedRecordCount": 0,
        "regenerationAttemptCount": int(total_attempts),
        "regenerationAttempts": int(total_attempts),
        "restoredValueCount": 0,
        "sourceValueRestorations": {},
        "firstRowVerification": first_row_validation,
        "ageDeviations": age_deviations,
        "ageWithinTolerance": {
            "count": within,
            "total": len(age_deviations),
            "percentage": round(within / len(age_deviations) * 100, 2) if age_deviations else 100.0,
            "toleranceYears": tolerances.get(age_column or "", 0),
        },
        "categoryMismatches": dict(category_mismatches),
        "protectedColumns": sorted(protected),
        "numericColumns": sorted(numeric_columns),
        "bmiConsistency": {
            "checked": bool(
                (height_column and weight_column and bmi_column)
                or all(mapping.get(key) for key in ("height_cm", "weight_kg", "bmi"))
            ),
            "generatedChecked": bool(height_column and weight_column and bmi_column),
            "generatedViolations": int(bmi_consistency_violations),
            "sourceInconsistentRecordsPreserved": int(bmi_source_inconsistent),
            "correctedRecords": 0,
            "correction": "recalculated_from_height_weight_when_source_was_consistent",
        },
        "failures": failures,
        "warnings": warnings,
        "limitations": [
            "Strict source-aligned generation retains substantial source information and is not anonymous.",
            "No differential privacy mechanism is applied.",
        ],
    }


def generate(
    source: pd.DataFrame,
    *,
    config: dict[str, Any],
    approved_columns: list[str],
    conditions: list[dict[str, Any]] | None = None,
    chunk_size: int | None = None,
    progress_callback: Any = None,
) -> StrictGenerationResult:
    positions = select_source_rows(source, conditions)
    raw_chunk = chunk_size or config.get("generationChunkSize") or 5000
    requested_chunk = max(500, int(raw_chunk))
    columns = [str(column) for column in approved_columns]
    if not columns:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Strict source-aligned generation requires at least one approved output column.",
        )
    missing = [column for column in columns if column not in source.columns]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Approved output columns missing from source: " + ", ".join(missing),
        )
    subset = source.loc[:, columns]
    mapping = _column_mapping(columns)
    age_column = mapping["age"]
    protected = _protected_columns(subset, columns, config, age_column)
    numeric_columns = [
        column for column in columns if column not in protected and pd.api.types.is_numeric_dtype(subset[column])
    ]
    tolerances = {column: _tolerance(config, column, age_column) for column in numeric_columns}
    precisions = {column: _decimal_places(subset[column]) for column in numeric_columns}
    measurements = _measurement_columns(config, columns)
    max_attempts = max(1, min(20, int(config.get("maxSamplingAttempts") or 4)))
    seed = config.get("seed")
    rng = np.random.default_rng(int(seed) if seed is not None else None)
    warnings: list[str] = []
    if config.get("numericTolerancePercent") is not None:
        warnings.append("Percentage-based numeric tolerance was ignored; strict mode uses an absolute limit of 5.")

    height_col = mapping.get("height_cm") or mapping.get("height_m")
    weight_col = mapping.get("weight_kg") or mapping.get("weight_lb")
    bmi_col = mapping.get("bmi")
    systolic_col = mapping.get("systolic_bp")
    diastolic_col = mapping.get("diastolic_bp")
    measurement_by_column = {
        column: measurements.get(column) or _measurement_for_column(column)
        for column in numeric_columns
    }
    interval_by_column = {
        column: [_interval_bounds(config, column, position) for position in positions]
        for column in numeric_columns
    }
    allowed_values = {
        column: _discrete_values(subset[column]) for column in numeric_columns
    }
    constant_columns: set[str] = set()
    for column in numeric_columns:
        observed: list[float] = []
        for value in subset[column].tolist():
            if _is_missing_value(value):
                continue
            number, valid = _numbers(value)
            if valid and number is not None:
                observed.append(number)
        if len(set(observed)) <= 1 and not any(
            bounds is not None for bounds in interval_by_column[column]
        ):
            constant_columns.add(column)
    generated_rows: list[dict[str, Any]] = []
    attempt_diagnostics: list[dict[str, Any]] = []
    total_attempts = 0
    bmi_source_inconsistent = 0
    total_rows = len(positions)
    for start_idx in range(0, total_rows, requested_chunk):
        end_idx = min(start_idx + requested_chunk, total_rows)
        chunk_positions = positions[start_idx:end_idx]
        source_rows = [subset.iloc[position] for position in chunk_positions]
        chunk_intervals = {column: interval_by_column[column][start_idx:end_idx] for column in numeric_columns}
        frozen_columns: list[set[str]] = []
        frozen_reasons: list[dict[str, str]] = []
        for row_index, source_row in enumerate(source_rows):
            frozen: set[str] = set(constant_columns)
            reasons: dict[str, str] = {column: "constant source column has no safe perturbation range" for column in constant_columns}
            for column in numeric_columns:
                source_value = source_row.get(column)
                number, valid = _numbers(source_value)
                if valid and number is not None and not _is_missing_value(source_value):
                    bounds = chunk_intervals[column][row_index]
                    allowed = allowed_values.get(column)
                    if not math.isfinite(number):
                        frozen.add(column); reasons[column] = "source value is not finite"
                    elif number < 0:
                        frozen.add(column); reasons[column] = "source value is negative"
                    elif not _within_envelope(number, measurement_by_column.get(column)):
                        frozen.add(column); reasons[column] = "source value outside its clinical envelope"
                    elif bounds is not None and not _within_interval(number, bounds):
                        frozen.add(column); reasons[column] = "source value outside its interval"
                    elif allowed and int(number) not in allowed:
                        frozen.add(column); reasons[column] = "source value outside observed discrete values"
            if height_col and weight_col and bmi_col:
                source_b, b_valid = _numbers(source_row.get(bmi_col))
                source_h_metres = _height_metres(source_row, mapping)
                source_w_kg = _weight_kilograms(source_row, mapping)
                if b_valid and source_b is not None and source_h_metres and source_h_metres > 0 and source_w_kg is not None and abs(source_b - source_w_kg / (source_h_metres**2)) > BMI_TOLERANCE:
                    frozen.update({height_col, weight_col, bmi_col})
                    for column in (height_col, weight_col, bmi_col):
                        reasons[column] = "inconsistent source BMI tuple preserved"
            frozen_columns.append(frozen)
            frozen_reasons.append(reasons)
        chunk_diag = _collect_source_diagnostics(source_rows, chunk_positions, numeric_columns, chunk_intervals, allowed_values, frozen_columns, frozen_reasons)
        _log_diagnostics(0, chunk_diag)
        if start_idx == 0:
            attempt_diagnostics.extend(chunk_diag)

        def candidate_is_consistent(row_index: int, candidate: dict[str, Any]) -> bool:
            return _row_is_consistent(source_rows[row_index], candidate, numeric_columns, mapping, measurements, tolerances, protected, frozen_columns[row_index], {column: chunk_intervals[column][row_index] for column in numeric_columns}, allowed_values)

        accepted_chunk: list[dict[str, Any]] | None = None
        for _ in range(max_attempts):
            total_attempts += 1
            candidates: list[dict[str, Any]] = []
            for row_index, source_row in enumerate(source_rows):
                candidate: dict[str, Any] = {}
                for column in columns:
                    original = source_row.get(column)
                    if column in protected or column in frozen_columns[row_index] or _is_missing_value(original):
                        candidate[column] = None if pd.isna(original) else original
                        continue
                    number, valid = _numbers(original)
                    if not valid or number is None:
                        candidate[column] = original
                        continue
                    bounds = chunk_intervals[column][row_index]
                    measurement = measurement_by_column.get(column)
                    tolerance = tolerances[column]
                    feasible_lower, feasible_upper, use_decimals = _feasible_numeric_bounds(number, tolerance, precisions[column], bounds, measurement)
                    varied = _variation(rng, number, tolerance, use_decimals, lower=feasible_lower, upper=feasible_upper)
                    varied = _apply_value_constraints(varied, (feasible_lower, feasible_upper, use_decimals), allowed_values.get(column), original=number, measurement=measurement, tolerance=tolerance)
                    candidate[column] = original if not _within_envelope(varied, measurement) else varied
                candidates.append(candidate)
            _enforce_perturbation_diversity(candidates, source_rows, numeric_columns, tolerances, precisions, measurement_by_column, chunk_intervals, allowed_values)
            for row_index, (source_row, candidate, frozen) in enumerate(zip(source_rows, candidates, frozen_columns, strict=True)):
                for column in frozen:
                    candidate[column] = source_row.get(column)
                for column in numeric_columns:
                    if column in frozen:
                        continue
                    original_value = source_row.get(column)
                    original, original_valid = _numbers(original_value)
                    generated, generated_valid = _numbers(candidate.get(column))
                    if not original_valid or original is None or not generated_valid or generated is None:
                        candidate[column] = original_value
                        continue
                    bounds = chunk_intervals[column][row_index]
                    measurement = measurement_by_column.get(column)
                    tolerance = tolerances[column]
                    feasible_lower, feasible_upper, use_decimals = _feasible_numeric_bounds(original, tolerance, precisions[column], bounds, measurement)
                    generated = _apply_value_constraints(generated, (feasible_lower, feasible_upper, use_decimals), allowed_values.get(column), original=original, measurement=measurement, tolerance=tolerance)
                    if original >= 0 and generated < 0:
                        generated = original
                    if abs(generated - original) > tolerance + 1e-9:
                        generated = original
                    candidate[column] = original_value if not _within_envelope(generated, measurement) else generated
                if systolic_col and diastolic_col and systolic_col in candidate and diastolic_col in candidate:
                    source_s, source_s_valid = _numbers(source_row.get(systolic_col))
                    source_d, source_d_valid = _numbers(source_row.get(diastolic_col))
                    generated_s, generated_s_valid = _numbers(candidate.get(systolic_col))
                    generated_d, generated_d_valid = _numbers(candidate.get(diastolic_col))
                    if all([source_s_valid, source_d_valid, generated_s_valid, generated_d_valid]) and source_s is not None and source_d is not None and source_s > source_d and (generated_s is None or generated_d is None or generated_s <= generated_d):
                        candidate[systolic_col] = source_row.get(systolic_col)
                        candidate[diastolic_col] = source_row.get(diastolic_col)
            if height_col and weight_col and bmi_col and bmi_col not in protected:
                for row_index, (source_row, candidate) in enumerate(zip(source_rows, candidates, strict=True)):
                    source_b, b_valid = _numbers(source_row.get(bmi_col))
                    source_h_metres = _height_metres(source_row, mapping)
                    source_w_kg = _weight_kilograms(source_row, mapping)
                    generated_h_metres = _height_metres(candidate, mapping)
                    generated_w_kg = _weight_kilograms(candidate, mapping)
                    if b_valid and source_b is not None and source_h_metres and source_h_metres > 0 and source_w_kg is not None and generated_h_metres and generated_h_metres > 0 and generated_w_kg is not None:
                        source_consistent = abs(source_b - source_w_kg / (source_h_metres**2)) <= BMI_TOLERANCE
                        recalculated_bmi = generated_w_kg / (generated_h_metres**2)
                        bmi_tol = tolerances.get(bmi_col, MAX_ABSOLUTE_TOLERANCE)
                        bmi_precision = precisions.get(bmi_col, 1)
                        recalculated_bmi = round(recalculated_bmi, bmi_precision)
                        expected_bmi = generated_w_kg / (generated_h_metres**2)
                        if abs(float(recalculated_bmi) - expected_bmi) > BMI_TOLERANCE:
                            recalculated_bmi = round(expected_bmi, max(bmi_precision, 2))
                        if source_consistent and bmi_col not in frozen_columns[row_index] and _within_envelope(recalculated_bmi, measurement_by_column.get(bmi_col) or "BMI") and abs(float(recalculated_bmi) - float(source_b)) <= bmi_tol + 1e-9 and abs(float(recalculated_bmi) - expected_bmi) <= BMI_TOLERANCE + 1e-9:
                            candidate[bmi_col] = recalculated_bmi
                        else:
                            candidate[height_col] = source_row.get(height_col)
                            candidate[weight_col] = source_row.get(weight_col)
                            candidate[bmi_col] = source_b
            diagnostics = _collect_attempt_diagnostics(attempt=total_attempts, source_rows=source_rows, candidates=candidates, positions=chunk_positions, numeric_columns=numeric_columns, protected=protected, measurements=measurements, tolerances=tolerances, interval_by_column=chunk_intervals, allowed_values=allowed_values, frozen_columns=frozen_columns)
            if start_idx == 0:
                attempt_diagnostics.extend(diagnostics)
            _log_diagnostics(total_attempts, diagnostics)
            if all(candidate_is_consistent(index, candidate) for index, candidate in enumerate(candidates)):
                accepted_chunk = candidates
                break
        if accepted_chunk is None:
            failed = [item for item in attempt_diagnostics if int(item.get("affectedRecords", 0)) > 0 and item.get("rejectionRelevant", True)]
            summary = [f"{item.get('column')}:{item.get('failedValidationRule')}={item.get('affectedRecords')}" for item in failed[:8]]
            detail = f"Strict source-aligned generation rejected the source cohort after {max_attempts} attempts"
            if summary:
                detail += " (" + "; ".join(summary) + ")"
            detail += "."
            raise StrictGenerationRejection(detail, _public_rejection_message(failed or attempt_diagnostics), _json_safe(attempt_diagnostics))
        generated_rows.extend(accepted_chunk)
        if progress_callback is not None:
            progress_callback(min(len(generated_rows), total_rows), total_rows)

    for source_row in (subset.iloc[position] for position in positions):
        if height_col and weight_col and bmi_col:
            source_h_metres = _height_metres(source_row, mapping)
            source_w_kg = _weight_kilograms(source_row, mapping)
            source_b, b_valid = _numbers(source_row.get(bmi_col))
            if source_h_metres and source_h_metres > 0 and source_w_kg is not None and b_valid and source_b is not None:
                expected = source_w_kg / (source_h_metres**2)
                if abs(source_b - expected) > BMI_TOLERANCE:
                    bmi_source_inconsistent += 1

    output = pd.DataFrame(index=range(len(positions)))
    for column in columns:
        if column in protected:
            output[column] = subset[column].iloc[positions].reset_index(drop=True).copy()
        else:
            output[column] = _output_series(subset[column], [row[column] for row in generated_rows])

    validation = _validate_alignment(
        subset=subset,
        output=output,
        columns=columns,
        positions=positions,
        config=config,
        mapping=mapping,
        protected=protected,
        numeric_columns=numeric_columns,
        tolerances=tolerances,
        bmi_source_inconsistent=bmi_source_inconsistent,
        warnings=warnings,
        total_attempts=total_attempts,
    )
    rejection = {
        "method": ENGINE_LABEL,
        "generationEngine": ENGINE_ID,
        "generationStrategy": STRATEGY_ID,
        "attempts": int(total_attempts),
        "maxAttempts": max_attempts,
        "sampledRecords": int(len(output)),
        "acceptedRecords": int(len(output)),
        "rejectedRecords": 0,
        "rejectionCounts": {},
        "sourcePreservingMode": True,
        "ageToleranceYears": tolerances.get(age_column or "", 0),
        "bmiConsistency": validation["bmiConsistency"],
        "attemptDiagnostics": _json_safe(attempt_diagnostics),
    }
    return StrictGenerationResult(
        frame=output,
        validation=validation,
        rejection=rejection,
        warnings=warnings,
        positions=list(positions),
    )


def verify_persisted(
    *,
    source: pd.DataFrame,
    output: pd.DataFrame,
    config: dict[str, Any],
    approved_columns: list[str],
    positions: list[int],
    bmi_source_inconsistent: int = 0,
) -> dict[str, Any]:
    columns = [str(column) for column in approved_columns]
    missing = [column for column in columns if column not in source.columns]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Persisted-artifact verification source is missing columns: " + ", ".join(missing),
        )
    subset = source.loc[:, columns]
    mapping = _column_mapping(columns)
    age_column = mapping["age"]
    protected = _protected_columns(subset, columns, config, age_column)
    numeric_columns = [
        column for column in columns if column not in protected and pd.api.types.is_numeric_dtype(subset[column])
    ]
    tolerances = {column: _tolerance(config, column, age_column) for column in numeric_columns}
    validation = _validate_alignment(
        subset=subset,
        output=output,
        columns=columns,
        positions=list(positions),
        config=config,
        mapping=mapping,
        protected=protected,
        numeric_columns=numeric_columns,
        tolerances=tolerances,
        bmi_source_inconsistent=bmi_source_inconsistent,
        warnings=[],
        total_attempts=int(config.get("regenerationAttempts") or 0),
    )
    validation["artifactVerification"] = {
        "checked": True,
        "sourceOfTruth": "Persisted generated CSV read back from storage",
        "status": validation["status"],
        "firstRowVerified": validation["firstRowVerification"],
        "previewUsesSameRecordCount": validation["generatedRecordCount"] == validation["sourceRecordCount"],
    }
    return validation
