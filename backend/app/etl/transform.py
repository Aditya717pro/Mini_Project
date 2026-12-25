from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

if TYPE_CHECKING:
    from app.etl.progress import EtlProgressReporter

from app.etl.duplicate_service import detect_exact_duplicates
from app.etl.extract import AMBIGUOUS_DATE_PATTERN, is_missing

COMMON_SCHEMA: dict[str, dict[str, Any]] = {
    "participant_id": {
        "aliases": ["participant_id", "patient_id", "subject_id", "participant", "patient", "subject"],
        "dtype": "string",
    },
    "age_years": {"aliases": ["age_years", "age", "ageyrs", "age_year"], "dtype": "numeric"},
    "weight_kg": {"aliases": ["weight_kg", "weight", "wt_kg", "wt"], "dtype": "numeric"},
    "height_cm": {"aliases": ["height_cm", "height", "ht_cm", "ht"], "dtype": "numeric"},
    "bmi": {"aliases": ["bmi", "body_mass_index"], "dtype": "numeric"},
    "sex_at_birth": {
        "aliases": ["sex_at_birth", "sex", "gender", "sex_at_delivery"],
        "dtype": "category",
    },
    "gestational_age_weeks": {
        "aliases": ["gestational_age_weeks", "gestational_age", "ga_weeks", "gestation_weeks"],
        "dtype": "numeric",
    },
    "pregnancy_stage": {
        "aliases": ["pregnancy_stage", "trimester", "pregnancy_trimester"],
        "dtype": "category",
    },
    "pediatric_age_group": {
        "aliases": ["pediatric_age_group", "age_group", "ageband", "age_band"],
        "dtype": "category",
    },
    "region": {"aliases": ["region", "geography", "location", "country", "site"], "dtype": "string"},
    "visit_date": {
        "aliases": ["visit_date", "date", "assessment_date", "collection_date"],
        "dtype": "date",
    },
    "label": {"aliases": ["label", "outcome", "target", "diagnosis", "condition"], "dtype": "string"},
}

CATEGORY_RULES: dict[str, dict[str, str]] = {
    "sex_at_birth": {"f": "Female", "female": "Female", "m": "Male", "male": "Male"},
    "pregnancy_stage": {
        "t1": "First trimester",
        "trimester_1": "First trimester",
        "first": "First trimester",
        "t2": "Second trimester",
        "trimester_2": "Second trimester",
        "second": "Second trimester",
        "t3": "Third trimester",
        "trimester_3": "Third trimester",
        "third": "Third trimester",
    },
}

REVIEW_RANGES: dict[str, tuple[float, float]] = {
    "age_years": (0, 120),
    "weight_kg": (1, 300),
    "height_cm": (30, 250),
    "gestational_age_weeks": (0, 45),
    "bmi": (10, 60),
}

INVALID_RANGES: dict[str, tuple[float, float]] = {
    "age_years": (0, 130),
    "weight_kg": (0, 500),
    "height_cm": (0, 300),
    "gestational_age_weeks": (0, 50),
    "bmi": (5, 100),
}

DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d")


@dataclass
class TransformResult:
    dataframe: pd.DataFrame
    logs: list[dict[str, Any]] = field(default_factory=list)
    missing_counts: dict[str, int] = field(default_factory=dict)
    column_missing_counts: dict[str, int] = field(default_factory=dict)
    duplicate_count: int = 0
    duplicates_removed: int = 0
    invalid_counts: dict[str, int] = field(default_factory=dict)
    error_counts: dict[str, int] = field(default_factory=dict)
    warning_counts: dict[str, int] = field(default_factory=dict)
    review_count: int = 0
    mapped_columns: list[str] = field(default_factory=list)
    row_issues: list[dict[str, Any]] = field(default_factory=list)
    deduplication_report: dict[str, Any] = field(default_factory=dict)
    normalization_summary: list[dict[str, Any]] = field(default_factory=list)
    derived_checks: list[dict[str, Any]] = field(default_factory=list)
    validation_summary: dict[str, Any] = field(default_factory=dict)
    transformation_history: list[dict[str, Any]] = field(default_factory=list)


def normalize_column_name(name: str) -> str:
    normalized = str(name).strip().lower()
    normalized = "".join(character if character.isalnum() else "_" for character in normalized)
    while "__" in normalized:
        normalized = normalized.replace("__", "_")
    return normalized.strip("_")


def _tokens(name: str) -> set[str]:
    return {token for token in normalize_column_name(name).split("_") if len(token) > 2}


def _all_tokens(name: str) -> set[str]:
    return {token for token in normalize_column_name(name).split("_") if token}


def suggest_mappings(columns: list[str]) -> list[dict[str, Any]]:
    suggestions: list[dict[str, Any]] = []
    for column in columns:
        normalized = normalize_column_name(column)
        best_target: str | None = None
        best_confidence = 0.0
        best_reason = "No reliable name-based match"
        for target, rule in COMMON_SCHEMA.items():
            aliases = {normalize_column_name(alias) for alias in rule["aliases"]}
            if normalized in aliases or normalized == target:
                confidence = 0.92
                candidate_reason = "Exact match to a published common-schema alias"
            else:
                overlap = _tokens(normalized) & _tokens(target)
                confidence = 0.55 if overlap else 0.0
                candidate_reason = "Token overlap only; verify against the data dictionary"
            if confidence > best_confidence:
                best_target = target
                best_confidence = confidence
                best_reason = candidate_reason
        if best_target is None:
            suggestions.append(
                {
                    "source": column,
                    "target": "",
                    "confidence": 0.0,
                    "status": "Unmapped",
                    "note": "No reliable match. A reviewer must supply an explicit mapping.",
                }
            )
        else:
            suggestions.append(
                {
                    "source": column,
                    "target": best_target,
                    "confidence": best_confidence,
                    "status": "Suggested",
                    "note": f"{best_reason}. This is a suggestion, not an approval.",
                }
            )
    return suggestions


def parse_unambiguous_date(value: Any) -> str | None:
    text = str(value).strip()
    if AMBIGUOUS_DATE_PATTERN.fullmatch(text):
        return None
    for date_format in DATE_FORMATS:
        try:
            return datetime.strptime(text, date_format).date().isoformat()
        except ValueError:
            continue
    return None


def _safe_number(value: Any, missing_fn=is_missing) -> float | None:
    if missing_fn(value):
        return None
    text = str(value).strip().replace(",", "")
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _strip_scalar(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


def _unit_factor(source: str, target: str) -> tuple[float, str | None, str | None]:
    tokens = _all_tokens(source)
    if target == "age_years" and tokens & {"month", "months", "mo"}:
        return 1 / 12, "Converted age from months to years (unit stated in the source column name)", None
    if target == "weight_kg" and tokens & {"lb", "lbs", "pound", "pounds"}:
        return 0.45359237, "Converted weight from pounds to kilograms (unit stated in the source name)", None
    if target in {"height_cm"} and tokens & {"meter", "meters", "metre", "metres", "m"}:
        return 100, "Converted height from metres to centimetres (unit stated in the source name)", None
    if target == "height_cm" and tokens & {"in", "inch", "inches"}:
        return 2.54, "Converted height from inches to centimetres (unit stated in the source name)", None
    if target == "gestational_age_weeks" and tokens & {"day", "days"}:
        return 1 / 7, "Converted gestational age from days to weeks (unit stated in the source name)", None
    if COMMON_SCHEMA.get(target, {}).get("dtype") == "numeric":
        return 1, None, "No unit was stated in the source column name; no unit conversion was applied"
    return 1, None, None


def _normalize_series(
    series: pd.Series, source: str, target: str, missing_fn=is_missing
) -> tuple[pd.Series, list[dict[str, Any]]]:
    dtype = COMMON_SCHEMA.get(target, {}).get("dtype", "string")
    notes: list[dict[str, Any]] = []
    factor = 1

    unit_changes = 0
    if dtype == "numeric":
        factor, conversion_note, unit_warning = _unit_factor(source, target)
        if conversion_note:
            notes.append(
                {
                    "action": "unit_conversion",
                    "level": "INFO",
                    "detail": conversion_note,
                    "affectedRecords": 0,
                }
            )
        if unit_warning:
            notes.append(
                {
                    "action": "unit_not_stated",
                    "level": "WARN",
                    "detail": unit_warning,
                    "affectedRecords": 0,
                }
            )

    values: list[Any] = []
    date_changes = 0
    trimmed = 0
    for value in series:
        if missing_fn(value):
            values.append(None)
            continue
        if dtype == "numeric":
            number = _safe_number(value, missing_fn)
            if number is None:
                cleaned = _strip_scalar(value)
                if cleaned != value:
                    trimmed += 1
                values.append(cleaned)
                continue
            converted = number * factor
            if factor != 1:
                unit_changes += 1
            rounded = round(converted, 10)
            values.append(int(rounded) if float(rounded).is_integer() else rounded)
        elif dtype == "date":
            parsed = parse_unambiguous_date(value)
            if parsed is not None and str(parsed) != str(value).strip():
                date_changes += 1
            values.append(parsed if parsed is not None else _strip_scalar(value))
        else:
            cleaned = _strip_scalar(value)
            if cleaned != value:
                trimmed += 1
            values.append(cleaned)

    for note in notes:
        if note["action"] == "unit_conversion":
            note["affectedRecords"] = unit_changes
    if dtype == "date":
        notes.append(
            {
                "action": "date_standardisation",
                "level": "INFO",
                "detail": (
                    "Only ISO and year-first dates were standardised; "
                    "ambiguous values were preserved and flagged."
                ),
                "affectedRecords": date_changes,
            }
        )
    rules = CATEGORY_RULES.get(target)
    category_changes = 0
    if rules:
        canonical: list[Any] = []
        for value in values:
            if value is None:
                canonical.append(None)
                continue
            mapped = rules.get(str(value).strip().lower(), value)
            if mapped != value:
                category_changes += 1
            canonical.append(mapped)
        values = canonical
        notes.append(
            {
                "action": "category_normalisation",
                "level": "INFO",
                "detail": f"Known {target} category representations were canonicalised; unknown values were preserved.",
                "affectedRecords": category_changes,
            }
        )
    if trimmed:
        notes.append(
            {
                "action": "whitespace_trim",
                "level": "INFO",
                "detail": "Surrounding whitespace was removed; all other characters were preserved.",
                "affectedRecords": trimmed,
            }
        )
    if dtype not in COMMON_SCHEMA:
        notes.append(
            {
                "action": "unpublished_target",
                "level": "WARN",
                "detail": f"No published validation rule exists for target '{target}'; values were only trimmed.",
                "affectedRecords": 0,
            }
        )
    return pd.Series(values, index=series.index, dtype=object), notes


def _representation_warnings(series: pd.Series, missing_fn=is_missing) -> pd.Series:
    if series.empty:
        return pd.Series(False, index=series.index, dtype=bool)
    codes, uniques = pd.factorize(series, use_na_sentinel=False, sort=False)
    missing_unique = [bool(missing_fn(value)) for value in uniques]
    groups: dict[str, set[str]] = {}
    for value, missing in zip(uniques, missing_unique, strict=True):
        if missing:
            continue
        text = str(value)
        key = " ".join(text.split()).casefold()
        groups.setdefault(key, set()).add(text.strip())
    flags = np.array(
        [
            (not missing) and len(groups[" ".join(str(value).split()).casefold()]) > 1
            for value, missing in zip(uniques, missing_unique, strict=True)
        ],
        dtype=bool,
    )
    return pd.Series(flags[codes], index=series.index, dtype=bool)


def _vector_missing_mask(series: pd.Series, *, strict: bool = True) -> pd.Series:
    from app.etl.extract import MISSING_TOKENS, missing_labels

    if not strict:
        return series.isna().astype(bool)
    return missing_labels(series, MISSING_TOKENS)[0]


def _normalize_missing_markers(series: pd.Series) -> tuple[pd.Series, int]:
    """Convert recognized missing markers to proper missing values (None) without imputing."""
    mask = _vector_missing_mask(series, strict=True)
    converted = int((mask & series.notna()).sum())
    result = series.astype(object).where(~mask, None)
    return result, converted


# A range label is data, not a value to convert. The first alternative covers bare
# numeric ranges such as "40-49", "15-19" and "0-2" (including spaced, dashed and
# "to" forms) with optional brackets/comparators. The remaining alternatives keep
# support for labelled brackets and open-ended comparison labels.
_NUMERIC_RANGE_BODY = r"[-+]?\d+(?:\.\d+)?\s*(?:-|–|—|to)\s*[-+]?\d+(?:\.\d+)?"
_RANGE_CATEGORY_PATTERN = re.compile(
    rf"^\s*[\[(]?\s*(?:[<>=]=?\s*)?{_NUMERIC_RANGE_BODY}\s*[)\]]?\s*$"
    r"|^\s*[\[(]\s*.+?\s*.+?\s*[\])]\s*$"
    r"|^\s*[<>]=?\s*\d",
    re.IGNORECASE,
)


def _looks_like_range_category(value: Any, missing_fn=is_missing) -> bool:
    if missing_fn(value):
        return False
    return bool(_RANGE_CATEGORY_PATTERN.match(str(value).strip()))


def _validate_values(series: pd.Series, target: str, missing_fn=is_missing) -> tuple[pd.Series, pd.Series]:
    dtype = COMMON_SCHEMA.get(target, {}).get("dtype", "string")
    errors = pd.Series(False, index=series.index)
    warnings = pd.Series(False, index=series.index)

    if dtype == "numeric":
        missing = _vector_missing_mask(series, strict=getattr(missing_fn, "__name__", "") == "is_missing")
        text = series.where(~missing, "").astype(str).str.strip().str.replace(",", "", regex=False)
        numbers = pd.to_numeric(text.where(~missing, ""), errors="coerce")
        finite = numbers.notna() & np.isfinite(numbers.to_numpy(dtype=float, na_value=np.nan))
        non_numeric = (~missing) & (~finite)
        range_preserved = non_numeric & text.str.match(_RANGE_CATEGORY_PATTERN).fillna(False)
        warnings = warnings | range_preserved
        errors = errors | (non_numeric & ~range_preserved)
        if target in REVIEW_RANGES:
            lower, upper = REVIEW_RANGES[target]
            hard_lower, hard_upper = INVALID_RANGES.get(target, (lower, upper))
            valid_numbers = numbers.where(finite)
            errors = errors | (valid_numbers <= hard_lower) | (valid_numbers >= hard_upper)
            warnings = warnings | (valid_numbers < lower) | (valid_numbers > upper)
    elif dtype == "date":
        for index, value in series.items():
            if missing_fn(value):
                continue
            if AMBIGUOUS_DATE_PATTERN.fullmatch(str(value).strip()):
                warnings.at[index] = True
            elif parse_unambiguous_date(value) is None:
                errors.at[index] = True
    elif dtype == "category" and target in CATEGORY_RULES:
        allowed = set(CATEGORY_RULES[target].values())
        for index, value in series.items():
            if not missing_fn(value) and str(value) not in allowed:
                warnings.at[index] = True
    elif dtype in {"string", "category"}:
        warnings = _representation_warnings(series, missing_fn)

    return errors.fillna(False).astype(bool), warnings.fillna(False).astype(bool)


def _log(result: TransformResult, action: str, field: str, detail: str, level: str = "INFO") -> None:
    result.logs.append(
        {"stage": "transform", "action": action, "field": field, "detail": detail, "level": level}
    )


def _normalized_dedup_value(value: Any) -> Any:
    return normalize_duplicate_value(value)


def normalize_duplicate_value(value: Any) -> Any:
    from app.etl.duplicate_service import normalize_duplicate_value as normalize

    return normalize(value)


def detect_and_remove_exact_duplicates(
    dataframe: pd.DataFrame, retained_columns: list[str]
) -> dict[str, Any]:
    from app.etl.duplicate_service import remove_exact_duplicates as remove

    return remove(dataframe, retained_columns)


def _derived_measurement_checks(
    frame: pd.DataFrame,
    approved_mapping: dict[str, str | None],
    missing_fn=is_missing,
) -> tuple[list[dict[str, Any]], set[Any]]:
    sources: dict[str, str] = {}
    for source, target in approved_mapping.items():
        if target and str(target) in {"weight_kg", "height_cm", "bmi"} and str(source) in frame.columns:
            sources[str(target)] = str(source)
    bmi_column = sources.get("bmi") or next(
        (str(column) for column in frame.columns if "bmi" in normalize_column_name(column)), None
    )
    if "weight_kg" not in sources or "height_cm" not in sources or bmi_column is None:
        return (
            [
                {
                    "check": "bmi_consistency",
                    "status": "not_assessable",
                    "reason": "A recorded BMI column and mapped weight/height columns are required.",
                    "mismatches": 0,
                }
            ],
            set(),
        )

    weight_factor, _, _ = _unit_factor(sources["weight_kg"], "weight_kg")
    height_factor, _, _ = _unit_factor(sources["height_cm"], "height_cm")
    mismatches: set[Any] = set()
    for index, row in frame.iterrows():
        weight = _safe_number(row[sources["weight_kg"]], missing_fn)
        height = _safe_number(row[sources["height_cm"]], missing_fn)
        recorded = _safe_number(row[bmi_column], missing_fn)
        if weight is None or height is None or recorded is None:
            continue
        height_metres = height * height_factor / 100
        if height_metres <= 0:
            continue
        expected = weight * weight_factor / (height_metres**2)
        if abs(expected - recorded) > 0.5:
            mismatches.add(index)
    units = f"weight factor {weight_factor:g}, height factor {height_factor:g}; height converted to metres"
    return (
        [
            {
                "check": "bmi_consistency",
                "status": "assessed",
                "reason": f"Derived from mapped weight and height using {units}.",
                "mismatches": len(mismatches),
                "columns": [sources["weight_kg"], sources["height_cm"], bmi_column],
            }
        ],
        mismatches,
    )


def transform_dataset(
    dataframe: pd.DataFrame,
    approved_mapping: dict[str, str | None],
    *,
    mapping_notes: dict[str, str] | None = None,
    medical_filter: dict[str, Any] | None = None,
    remove_duplicates: bool = False,
    deduplicate_columns: list[str] | None = None,
    missing_fn=is_missing,
    reporter: EtlProgressReporter | None = None,
) -> TransformResult:
    result = TransformResult(dataframe=dataframe.copy().reset_index(drop=True))
    notes = mapping_notes or {}
    frame = result.dataframe.copy()
    original_rows = pd.Series(range(1, len(frame) + 1), index=frame.index)
    original_columns = [str(column) for column in frame.columns]
    validation_flags: list[list[str]] = [[] for _ in range(len(frame))]
    row_issues: list[dict[str, Any]] = []
    used_targets: set[str] = set()
    mapped_sources: set[str] = set()
    transformation_history: list[dict[str, Any]] = []
    timestamp = datetime.now(UTC).isoformat()
    mapped_total = len(approved_mapping)
    mapped_done = 0

    def record_history(
        *,
        column: str,
        transformation: str,
        original_value: Any = "",
        processed_value: Any = "",
        reason: str,
        affected_records: int,
    ) -> None:
        transformation_history.append(
            {
                "column": column,
                "transformation": transformation,
                "originalValue": "" if original_value is None else str(original_value),
                "processedValue": "" if processed_value is None else str(processed_value),
                "reason": reason,
                "affectedRecords": int(affected_records),
                "timestamp": timestamp,
            }
        )

    _log(
        result,
        "preserve_originals",
        "",
        f"Preserved {len(original_columns)} source column(s) and their original order.",
    )
    record_history(
        column="(all)",
        transformation="preserve_original_columns_and_rows",
        reason="Original columns and rows are preserved by default; no automatic deletion.",
        affected_records=len(frame),
    )
    # A preservation summary is also a truthy dict, so the opt-in flag must be checked
    # explicitly. Otherwise a normal preserve-all run records a fake medical-only step.
    if medical_filter and medical_filter.get("medicalOnly") is True:
        _log(
            result,
            "medical_filter",
            "",
            f"Retained {medical_filter.get('columnsRetained', len(original_columns))} medical column(s); "
            f"excluded {medical_filter.get('columnsExcluded', 0)} non-medical or identifying column(s).",
        )
        record_history(
            column="(selected)",
            transformation="medical_only_column_selection",
            reason="Opt-in medical-only column selection was explicitly requested.",
            affected_records=len(frame),
        )

    # Normalize recognized missing markers to proper missing values (None) in the processed copy.
    # This does not impute values and does not drop rows/columns.
    missing_marker_total = 0
    for column in frame.columns:
        normalized, converted = _normalize_missing_markers(frame[column])
        if converted:
            frame[column] = normalized
            missing_marker_total += converted
            _log(
                result,
                "missing_marker_normalization",
                str(column),
                f"Converted {converted} recognized missing marker value(s) to proper missing values (no imputation).",
            )
            record_history(
                column=str(column),
                transformation="missing_marker_normalization",
                original_value="e.g. ?, NA, N/A, null, nan, empty cell",
                processed_value="missing (null)",
                reason="Recognized missing markers normalized in processed copy; originals preserved in source file.",
                affected_records=converted,
            )
    if missing_marker_total == 0:
        _log(
            result,
            "missing_marker_normalization",
            "",
            "No missing marker conversion needed; missing values preserved as detected.",
        )

    for source, target in approved_mapping.items():
        source_name = str(source)
        if not target or source_name not in frame.columns:
            _log(
                result,
                "mapping_skipped",
                source_name,
                notes.get(source_name, "No approved mapping; the source value was preserved only."),
                level="WARN",
            )
            continue
        schema_target = str(target)
        if schema_target in used_targets:
            _log(
                result,
                "duplicate_target",
                source_name,
                f"Target '{schema_target}' is already mapped from another source; this mapping was skipped.",
                level="WARN",
            )
            continue
        used_targets.add(schema_target)
        mapped_sources.add(source_name)

        series = frame[source_name].copy()
        result.missing_counts[schema_target] = int(
            _vector_missing_mask(series, strict=missing_fn is is_missing).sum()
        )
        converted, normalization_notes = _normalize_series(
            series, source_name, schema_target, missing_fn
        )
        frame[source_name] = converted
        for note in normalization_notes:
            _log(result, note["action"], source_name, note["detail"], note["level"])
            affected = int(note.get("affectedRecords", 0) or 0)
            if affected:
                record_history(
                    column=source_name,
                    transformation=str(note["action"]),
                    original_value="(per-row; see processed dataset)",
                    processed_value="(safe normalisation)",
                    reason=(
                        f"{note['detail']} Applied while validating as '{schema_target}'; "
                        "missing clinical values were never imputed."
                    ),
                    affected_records=affected,
                )
        values_changed = int((converted.astype(str) != series.astype(str)).sum())
        result.normalization_summary.append(
            {
                "sourceColumn": source_name,
                "targetColumn": schema_target,
                "notes": normalization_notes,
                "valuesChanged": values_changed,
            }
        )

        errors, warnings = _validate_values(converted, schema_target, missing_fn)
        # Reports must be keyed by the real output column. The schema target is a
        # validation role, not a column that exists in the processed dataset.
        result.error_counts[source_name] = int(errors.sum())
        result.invalid_counts[source_name] = int(errors.sum())
        result.warning_counts[source_name] = int(warnings.sum())
        range_categories = int(
            (
                (~_vector_missing_mask(converted, strict=missing_fn is is_missing))
                & converted.astype(str).str.strip().str.match(_RANGE_CATEGORY_PATTERN).fillna(False)
            ).sum()
        )
        if range_categories:
            record_history(
                column=source_name,
                transformation="range_category_preservation",
                original_value="categorical range label",
                processed_value="unchanged",
                reason=(
                    f"Range labels in a column validated as '{schema_target}' were preserved unchanged; "
                    "numeric plausibility was not applied to them."
                ),
                affected_records=range_categories,
            )

        if errors.any() or warnings.any():
            error_flags = errors.tolist()
            warning_flags = warnings.tolist()
            original_row_values = original_rows.tolist()
            for position, (is_error, is_warning) in enumerate(zip(error_flags, warning_flags, strict=True)):
                original_row = int(original_row_values[position])
                if is_error:
                    validation_flags[position].append(f"{schema_target}:error")
                    row_issues.append(
                        {
                            "originalRow": original_row,
                            "row": original_row,
                            "source": source_name,
                            "target": schema_target,
                            "severity": "error",
                            "code": "invalid_value",
                            "message": (
                                f"Invalid value for {schema_target}; "
                                "the approved medical value was preserved and flagged."
                            ),
                        }
                    )
                if is_warning:
                    validation_flags[position].append(f"{schema_target}:review")
                    row_issues.append(
                        {
                            "originalRow": original_row,
                            "row": original_row,
                            "source": source_name,
                            "target": schema_target,
                            "severity": "warning",
                            "code": "review_value",
                            "message": f"Value for {schema_target} requires review; no automatic correction was made.",
                        }
                    )
        result.mapped_columns.append(source_name)
        mapped_done += 1
        if reporter is not None:
            reporter.update_work(
                "validating_processed",
                mapped_done * max(len(frame), 1),
                total=max(mapped_total * max(len(frame), 1), 1),
                message=f"Validated {mapped_done} of {mapped_total} mapped column(s) as common schema targets.",
            )
        _log(
            result,
            "common_schema_mapping",
            source_name,
            f"Validated as '{schema_target}' with {result.missing_counts[schema_target]} missing value(s); "
            f"{result.error_counts[source_name]} error(s) and {result.warning_counts[source_name]} warning(s). "
            "The original column name and approved values were preserved.",
        )

    for column in frame.columns:
        if str(column) in mapped_sources:
            continue
        warnings = _representation_warnings(frame[column], missing_fn)
        for index in frame.index[warnings]:
            position = int(index)
            flag = "representation:inconsistent"
            if flag not in validation_flags[position]:
                validation_flags[position].append(flag)
            row_issues.append(
                {
                    "originalRow": int(original_rows.at[index]),
                    "row": int(original_rows.at[index]),
                    "source": str(column),
                    "target": "",
                    "severity": "warning",
                    "code": "inconsistent_representation",
                    "message": "Equivalent text representations were detected; values were preserved.",
                }
            )

    derived_checks, derived_mismatches = _derived_measurement_checks(
        frame, approved_mapping, missing_fn
    )
    result.derived_checks = derived_checks
    for check in derived_checks:
        _log(
            result,
            "derived_measurement_check",
            "",
            f"{check['check']}: {check['status']} ({check['mismatches']} mismatch(es)).",
            "WARN" if check["status"] == "not_assessable" else "INFO",
        )
    for index in derived_mismatches:
        validation_flags[int(index)].append("derived_measurement:mismatch")
        row_issues.append(
            {
                "originalRow": int(original_rows.at[index]),
                "row": int(original_rows.at[index]),
                "source": "derived_measurement",
                "target": "bmi",
                "severity": "warning",
                "code": "derived_measurement_mismatch",
                "message": "Recorded BMI disagrees with mapped weight/height; values were preserved and flagged.",
            }
        )

    retained_columns = [str(column) for column in frame.columns]
    requested_columns = [str(column) for column in (deduplicate_columns or retained_columns)]
    compared_columns = [column for column in requested_columns if column in retained_columns]
    if not compared_columns:
        compared_columns = retained_columns
    detection = detect_exact_duplicates(frame, compared_columns, missing_fn=missing_fn)
    duplicate_count = int(detection["duplicateCount"])

    if remove_duplicates:
        duplicate_mask = detection["duplicateMask"]
        deduped = frame.loc[~duplicate_mask].copy().reset_index(drop=True)
        kept_original_rows = [int(original_rows.at[index]) for index in frame.index[~duplicate_mask]]
        duplicates_removed = duplicate_count
    else:
        deduped = frame.copy()
        kept_original_rows = [int(original_rows.at[index]) for index in frame.index]
        duplicates_removed = 0
    new_row_by_original = {original: position + 1 for position, original in enumerate(kept_original_rows)}

    result.dataframe = deduped
    result.duplicate_count = duplicate_count
    result.duplicates_removed = duplicates_removed
    result.deduplication_report = {
        "columnsCompared": detection["columnsCompared"],
        "columnCount": len(detection["columnsCompared"]),
        "duplicateCount": duplicate_count,
        "duplicatesDetected": duplicate_count,
        "duplicatesRemoved": duplicates_removed,
        "removalPerformed": remove_duplicates,
        "rowsBeforeDedup": len(frame),
        "rowsAfterDedup": len(deduped),
        "duplicateSourceRows": detection["duplicateSourceRows"],
        "keptSourceRows": detection["keptSourceRows"],
        "policy": (
            "Opt-in exact match across the selected columns; first occurrence kept; original order preserved."
            if remove_duplicates
            else "Duplicates are reported only. All rows are preserved because removal is opt-in."
        ),
        "normalization": (
            "Values were type-normalised and safe category representations canonicalised before comparison. "
            "Missing tokens, numeric formatting, boolean tokens, dates and whitespace were compared consistently."
        ),
    }
    result.row_issues = [
        {**issue, "row": new_row_by_original[issue["originalRow"]]}
        for issue in row_issues
        if issue["originalRow"] in new_row_by_original
    ]
    result.review_count = len(result.row_issues)
    result.column_missing_counts = {
        str(column): int(deduped[column].map(missing_fn).sum()) for column in deduped.columns
    }
    result.validation_summary = {
        "rowsWithFindings": len({issue["row"] for issue in result.row_issues}),
        "errorFindings": sum(1 for issue in result.row_issues if issue["severity"] == "error"),
        "warningFindings": sum(1 for issue in result.row_issues if issue["severity"] == "warning"),
        "errorsByColumn": result.error_counts,
        "warningsByColumn": result.warning_counts,
        "missingByColumn": result.column_missing_counts,
        "derivedChecks": derived_checks,
        "preservedValues": True,
        "duplicatesDetected": duplicate_count,
        "duplicatesRemoved": duplicates_removed,
        "deduplicationEnabled": remove_duplicates,
        "rowsPreserved": not remove_duplicates,
    }

    _log(
        result,
        "duplicate_detection",
        "",
        f"Compared {len(detection['columnsCompared'])} column(s) after type normalisation and validation; "
        f"found {duplicate_count} exact duplicate record(s).",
    )
    if remove_duplicates:
        _log(
            result,
            "duplicate_removal",
            "",
            f"Removed {duplicates_removed} exact duplicate record(s); "
            "kept the first occurrence and original row order.",
            "WARN" if duplicates_removed else "INFO",
        )
        record_history(
            column="(rows)",
            transformation="exact_duplicate_removal",
            reason="Opt-in exact duplicate removal; first occurrence kept, original order preserved.",
            affected_records=duplicates_removed,
        )
    else:
        _log(
            result,
            "duplicate_preservation",
            "",
            f"Preserved all {len(frame)} row(s); {duplicate_count} exact duplicate record(s) were reported but "
            "not removed because duplicate removal is opt-in.",
        )
        record_history(
            column="(rows)",
            transformation="duplicate_detection_only",
            reason="Duplicates reported only; no rows removed because removal is opt-in.",
            affected_records=0,
        )
    _log(
        result,
        "validation_summary",
        "",
        f"Recorded {result.review_count} row-level finding(s) after duplicate handling. No invalid value was "
        "changed, imputed or discarded, and no source column was silently dropped.",
    )
    result.transformation_history = transformation_history
    return result
