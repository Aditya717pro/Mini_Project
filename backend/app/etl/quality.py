from __future__ import annotations

import re
from typing import Any

import pandas as pd

from app.etl.duplicate_service import normalize_duplicate_value
from app.etl.extract import ExtractionProfile, infer_column_type, is_missing
from app.etl.options import EtlOptions
from app.etl.transform import (
    COMMON_SCHEMA,
    TransformResult,
    _derived_measurement_checks,
    _looks_like_range_category,
    _validate_values,
)


def _percentage(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round((numerator / denominator) * 100, 4)


def _missing_count(series: pd.Series) -> int:
    return int(series.map(is_missing).sum())


def _duplicate_mask(keys: pd.Series) -> pd.Series:
    return keys.map(normalize_duplicate_value).duplicated(keep="first")


# Only columns explicitly mapped to a participant identity, or named as an
# identifier, are counted. No identifier values are ever written to a report.
IDENTIFIER_TARGETS = {"participant_id", "patient_id", "subject_id", "record_id", "sample_id"}
IDENTIFIER_NAME_PATTERN = re.compile(
    r"(patient|participant|subject|record|sample)[\s_-]*id", re.IGNORECASE
)
TYPE_SAMPLE_LIMIT = 1000


def _validation_rule(target: str, dtype: str) -> str:
    if dtype == "numeric":
        return (
            f"Numeric values for '{target}' must parse as finite numbers and stay within the "
            "documented plausibility bounds. Range categories are preserved and flagged."
        )
    if dtype == "date":
        return (
            f"Dates for '{target}' must parse unambiguously as ISO or year-first dates. "
            "Ambiguous formats are preserved and flagged."
        )
    if dtype == "category":
        return (
            f"Known category representations for '{target}' are canonicalised; "
            "unrecognised labels are preserved and flagged for review."
        )
    return f"No value-level rule is published for '{target}'."


def _schema_comparison(
    raw_profile: ExtractionProfile,
    frame: pd.DataFrame,
) -> dict[str, Any]:
    """Compare the observed structure and inferred types before and after ETL.

    The ETL engine never renames a column. An approved mapping assigns a validation
    role to a source column; it does not change the physical column name.
    """
    before_columns = [str(column.name) for column in raw_profile.columns]
    after_columns = [str(column) for column in frame.columns]
    before_types = {
        str(column.name): str(column.inferred_type) for column in raw_profile.columns
    }
    after_types: dict[str, str] = {}
    for column in after_columns:
        # A bounded sample keeps large datasets responsive. Types describe what was
        # observed, never a guessed clinical type or unit.
        after_types[column] = infer_column_type(frame[column].head(TYPE_SAMPLE_LIMIT))
    dtype_changes = [
        {
            "column": column,
            "before": before_types.get(column),
            "after": after_types.get(column),
            "changed": before_types.get(column) != after_types.get(column),
            "pandasDtypeBefore": raw_profile.dtypes.get(column),
            "pandasDtypeAfter": str(frame[column].dtype) if column in after_columns else None,
        }
        for column in dict.fromkeys(before_columns + after_columns)
    ]
    return {
        "originalColumns": before_columns,
        "processedColumns": after_columns,
        "addedColumns": [column for column in after_columns if column not in before_columns],
        "removedColumns": [column for column in before_columns if column not in after_columns],
        "renamedColumns": [],
        "renamedColumnsNote": (
            "The ETL engine does not rename columns. Approved mappings assign validation "
            "roles without changing physical column names."
        ),
        "dataTypesBefore": before_types,
        "dataTypesAfter": after_types,
        "dataTypeChanges": dtype_changes,
        "columnsWithChangedType": [
            item["column"] for item in dtype_changes if item["changed"]
        ],
        "note": (
            "Types are inferred from observed values (a bounded sample after transformation). "
            "Changes reflect safe value normalisation, not invented units or clinical types."
        ),
    }


def _repeated_identifiers(
    frame: pd.DataFrame,
    effective_mapping: dict[str, str | None],
) -> dict[str, Any]:
    """Count repeated identifier values without exposing any identifier value."""
    columns: list[str] = []
    for column in frame.columns:
        name = str(column)
        target = effective_mapping.get(name)
        if (target and str(target) in IDENTIFIER_TARGETS) or IDENTIFIER_NAME_PATTERN.search(name):
            columns.append(name)
    by_column: dict[str, Any] = {}
    for name in columns:
        normalized = frame[name].map(normalize_duplicate_value)
        repeated = normalized.duplicated(keep="first")
        by_column[name] = {
            "column": name,
            "evaluated": int(len(frame)),
            "distinctValues": int(normalized.nunique(dropna=False)),
            "repeatedRows": int(repeated.sum()),
            "repeatedDistinctValues": int(normalized[repeated].nunique(dropna=False)),
            "ruleApplied": True,
            "note": (
                "Repeated identifiers are counted separately and are never classified as "
                "exact duplicate records."
            ),
        }
    return {
        "status": "evaluated" if columns else "not_evaluated",
        "identifierColumns": columns,
        "totalRepeatedRows": sum(int(item["repeatedRows"]) for item in by_column.values()),
        "byColumn": by_column,
        "note": (
            "Counts and column names only; no patient identifier value is written to reports or logs."
        ),
    }


def assess_quality(
    *,
    frame: pd.DataFrame,
    raw_profile: ExtractionProfile,
    effective_mapping: dict[str, str | None],
    transformed: TransformResult,
    options: EtlOptions,
) -> dict[str, Any]:
    """Assess four independent quality dimensions on the processed dataset.

    Every percentage is derived from observed counts. Dimensions without an applicable
    rule are reported as not evaluated instead of receiving a fabricated score.
    """
    missing_handling_approved = options.missing_values.approval_obtained and (
        options.missing_values.strategy != "preserve"
        or bool(options.missing_values.column_imputations)
    )
    row_count = len(frame)
    columns = [str(column) for column in frame.columns]

    # --- Completeness -------------------------------------------------------------
    raw_missing = {
        str(column.name): {"missing": int(column.missing), "missingPct": float(column.missing_pct)}
        for column in raw_profile.columns
    }
    processed_missing: dict[str, dict[str, float | int]] = {}
    completeness_by_column: dict[str, dict[str, Any]] = {}
    for column in columns:
        missing = _missing_count(frame[column])
        complete = row_count - missing
        processed_missing[column] = {
            "missing": missing,
            "missingPct": round((missing / row_count) * 100, 4) if row_count else 0.0,
        }
        completeness_by_column[column] = {
            "column": column,
            "evaluated": row_count,
            "complete": complete,
            "missing": missing,
            "missingPct": processed_missing[column]["missingPct"],
            "percentage": _percentage(complete, row_count),
            "rule": "Non-missing cells / total cells in this column.",
        }

    total_cells = row_count * max(len(columns), 1)
    missing_cells = sum(int(item["missing"]) for item in processed_missing.values())
    completeness = {
        "label": "Completeness",
        "numerator": total_cells - missing_cells,
        "denominator": total_cells,
        "percentage": _percentage(total_cells - missing_cells, total_cells),
        "rule": (
            "Non-missing values / expected values (cells). Empty cells, NULL, NaN, N/A and '?' "
            "are counted as missing. "
            + (
                "Recognised markers are normalised; any imputation or deletion was explicitly "
                "approved by a researcher and is recorded in the transformation history."
                if missing_handling_approved
                else "Missing values are preserved, not imputed or deleted."
            )
        ),
        "formula": "(total cells - missing cells) / total cells * 100",
        "missingValuesDetected": missing_cells,
        "byColumn": completeness_by_column,
        "issues": [
            {
                "code": "missing_values",
                "column": column,
                "severity": "warning",
                "affected": int(values["missing"]),
                "message": (
                    "Missing values were detected after approved missing-value handling."
                    if missing_handling_approved
                    else "Missing values were detected and preserved for review."
                ),
            }
            for column, values in processed_missing.items()
            if int(values["missing"]) > 0
        ],
    }

    # --- Uniqueness ---------------------------------------------------------------
    compared_columns = [
        str(column)
        for column in (transformed.deduplication_report.get("columnsCompared") or columns)
        if str(column) in columns
    ]
    if compared_columns:
        row_keys = pd.DataFrame(
            {column: frame[column].map(normalize_duplicate_value) for column in compared_columns},
            index=frame.index,
        )
        duplicate_mask = row_keys.duplicated(keep="first")
    else:
        duplicate_mask = pd.Series(False, index=frame.index)
    duplicate_rows = [position + 1 for position, duplicate in enumerate(duplicate_mask) if duplicate]
    exact_duplicates = len(duplicate_rows)
    unique_records = row_count - exact_duplicates

    uniqueness_by_column: dict[str, dict[str, Any]] = {}
    for column in columns:
        duplicates = int(_duplicate_mask(frame[column]).sum())
        uniqueness_by_column[column] = {
            "column": column,
            "evaluated": row_count,
            "uniqueValues": row_count - duplicates,
            "duplicateValues": duplicates,
            "percentage": _percentage(row_count - duplicates, row_count),
            "rule": "Rows with a unique normalised value in this column / total rows.",
        }
    uniqueness = {
        "label": "Uniqueness",
        "numerator": unique_records,
        "denominator": row_count,
        "percentage": _percentage(unique_records, row_count),
        "rule": (
            "Non-duplicate records / total records in the processed output. Exact duplicates are "
            "compared across selected columns after safe normalisation; repeated identifiers alone "
            "are not treated as duplicates."
        ),
        "formula": "(total records - exact duplicate records) / total records * 100",
        "totalRecords": row_count,
        "uniqueRecords": unique_records,
        "exactDuplicateRecordsDetected": exact_duplicates,
        "originalExactDuplicateRows": int(raw_profile.duplicate_rows),
        "originalDuplicateNote": (
            "Original duplicates are counted across all source columns before transformation; "
            "processed duplicates are counted across selected columns after safe normalisation."
        ),
        "duplicatesDetectedBeforeRemoval": int(transformed.duplicate_count),
        "duplicatePercentage": _percentage(exact_duplicates, row_count) or 0.0,
        "exactDuplicateRecordsRemoved": int(transformed.duplicates_removed),
        "duplicateDetectionMethod": transformed.deduplication_report.get("policy"),
        "duplicateSourceRows": duplicate_rows[:100],
        "columnsCompared": compared_columns,
        "byColumn": uniqueness_by_column,
        "issues": (
            [
                {
                    "code": "exact_duplicate_records",
                    "severity": "warning",
                    "affected": exact_duplicates,
                    "message": "Exact duplicate records were detected.",
                    "rows": duplicate_rows[:100],
                }
            ]
            if exact_duplicates
            else []
        ),
    }

    # --- Validity -----------------------------------------------------------------
    validity_by_column: dict[str, dict[str, Any]] = {}
    validity_by_target: dict[str, dict[str, Any]] = {}
    used_targets: set[str] = set()
    applied_targets: set[str] = set()
    validity_evaluated = 0
    validity_invalid = 0
    validation_issues: list[dict[str, Any]] = []
    for column in columns:
        target = effective_mapping.get(column)
        target_name = str(target) if target else ""
        rule = COMMON_SCHEMA.get(target_name)
        if not target_name or not rule or target_name in used_targets:
            validity_by_column[column] = {
                "column": column,
                "target": target_name or None,
                "ruleApplied": False,
                "status": "not_evaluated",
                "evaluated": 0,
                "valid": 0,
                "invalid": 0,
                "missingExcluded": _missing_count(frame[column]),
                "percentage": None,
                "note": (
                    "No approved, unique common-schema target was available for this column; "
                    "validity was not evaluated."
                ),
            }
            continue
        used_targets.add(target_name)
        dtype = str(rule.get("dtype", "string"))
        present_values = [value for value in frame[column] if not is_missing(value)]
        range_values = [value for value in present_values if _looks_like_range_category(value)]
        missing = _missing_count(frame[column])
        if dtype == "numeric" and present_values and len(range_values) == len(present_values):
            # Every observed value is a category label such as "40-49" or "0-2".
            # Numeric plausibility is not applicable; do not fabricate a percentage.
            reason = (
                "Numeric plausibility was not evaluated because every observed value is a "
                "categorical range label. Labels were preserved unchanged and flagged for review."
            )
            validity_by_column[column] = {
                "column": column,
                "target": target_name,
                "dtype": dtype,
                "ruleApplied": False,
                "status": "not_evaluated",
                "evaluated": 0,
                "valid": 0,
                "invalid": 0,
                "missingExcluded": missing,
                "percentage": None,
                "note": reason,
                "rangeCategoriesPreserved": len(range_values),
                "sampleValues": [str(value) for value in range_values[:5]],
            }
            validation_issues.append(
                {
                    "code": "range_categories_preserved",
                    "column": column,
                    "target": target_name,
                    "severity": "warning",
                    "affected": len(range_values),
                    "message": reason,
                    "rows": [
                        position + 1
                        for position, value in enumerate(frame[column])
                        if _looks_like_range_category(value)
                    ][:50],
                }
            )
            continue
        applied_targets.add(target_name)
        errors, warnings = _validate_values(frame[column], target_name)
        evaluated = row_count - missing
        invalid = int(errors.sum())
        valid = max(evaluated - invalid, 0)
        validity_evaluated += evaluated
        validity_invalid += invalid
        detail = {
            "column": column,
            "target": target_name,
            "dtype": dtype,
            "ruleApplied": True,
            "status": "passed" if invalid == 0 else "failed",
            "rule": _validation_rule(target_name, dtype),
            "evaluated": evaluated,
            "valid": valid,
            "invalid": invalid,
            "missingExcluded": missing,
            "warnings": int(warnings.sum()),
            "percentage": _percentage(valid, evaluated),
            "invalidRows": [position + 1 for position, bad in enumerate(errors) if bad][:50],
        }
        validity_by_column[column] = detail
        validity_by_target[target_name] = detail
        if invalid:
            validation_issues.append(
                {
                    "code": "invalid_values",
                    "column": column,
                    "target": target_name,
                    "severity": "error",
                    "affected": invalid,
                    "message": detail["rule"],
                    "rows": detail["invalidRows"],
                }
            )
    validity_percentage = _percentage(validity_evaluated - validity_invalid, validity_evaluated)
    validity = {
        "label": "Validity",
        "numerator": max(validity_evaluated - validity_invalid, 0),
        "denominator": validity_evaluated,
        "percentage": validity_percentage,
        "notEvaluated": validity_evaluated == 0,
        "rule": (
            "Values passing validation rules / non-missing values evaluated. Missing values are "
            "excluded. Columns without a unique approved rule are marked not evaluated."
        ),
        "formula": "(evaluated values - invalid values) / evaluated values * 100",
        "validValueCount": max(validity_evaluated - validity_invalid, 0),
        "invalidValueCount": validity_invalid,
        "status": "not_evaluated" if validity_evaluated == 0 else (
            "passed" if validity_invalid == 0 else "failed"
        ),
        "statusCounts": {
            "passed": sum(
                1 for item in validity_by_column.values() if item.get("status") == "passed"
            ),
            "failed": sum(
                1 for item in validity_by_column.values() if item.get("status") == "failed"
            ),
            "not_evaluated": sum(
                1 for item in validity_by_column.values() if item.get("status") == "not_evaluated"
            ),
        },
        "validationRulesApplied": sorted(applied_targets),
        "invalidValueExamples": validation_issues[:20],
        "byColumn": validity_by_column,
        "byTarget": validity_by_target,
        "issues": validation_issues,
    }

    # --- Consistency --------------------------------------------------------------
    checks, mismatch_indexes = _derived_measurement_checks(frame, effective_mapping)
    assessed_checks = [check for check in checks if check.get("status") == "assessed"]
    mismatch_rows = len({int(index) for index in mismatch_indexes})
    consistency_by_column: dict[str, dict[str, Any]] = {}
    if assessed_checks:
        evaluated = row_count
        numerator = max(evaluated - mismatch_rows, 0)
        consistency_percentage = _percentage(numerator, evaluated)
        checked_columns = {
            str(column)
            for check in assessed_checks
            for column in (check.get("columns") or [])
        }
        for column in columns:
            if column in checked_columns:
                consistency_by_column[column] = {
                    "column": column,
                    "evaluated": evaluated,
                    "mismatches": mismatch_rows,
                    "percentage": consistency_percentage,
                    "ruleApplied": True,
                    "checks": [str(check.get("check")) for check in assessed_checks],
                    "rule": "Records with no mismatch in the assessed derived checks / records evaluated.",
                }
            else:
                consistency_by_column[column] = {
                    "column": column,
                    "evaluated": 0,
                    "mismatches": 0,
                    "percentage": None,
                    "ruleApplied": False,
                    "note": "No assessed consistency check involves this column.",
                }
        consistency_issues = [
            {
                "code": "derived_measurement_mismatch",
                "check": str(check.get("check")),
                "severity": "warning",
                "affected": int(check.get("mismatches", 0)),
                "columns": check.get("columns") or [],
                "message": str(check.get("reason") or "Derived values disagree."),
            }
            for check in assessed_checks
            if int(check.get("mismatches", 0) or 0) > 0
        ]
    else:
        numerator = 0
        evaluated = 0
        consistency_percentage = None
        consistency_by_column = {
            column: {
                "column": column,
                "evaluated": 0,
                "mismatches": 0,
                "percentage": None,
                "ruleApplied": False,
                "note": "No assessed consistency check involves this column.",
            }
            for column in columns
        }
        consistency_issues = []
    consistency = {
        "label": "Consistency",
        "numerator": numerator,
        "denominator": evaluated,
        "percentage": consistency_percentage,
        "notEvaluated": not assessed_checks,
        "rule": (
            "Records passing all assessed cross-column consistency checks / records evaluated. "
            "A check is assessed only when its required mapped columns are present."
        ),
        "formula": "(evaluated records - records with mismatches) / evaluated records * 100",
        "consistencyIssues": mismatch_rows,
        "rulesApplied": [str(check.get("check")) for check in assessed_checks],
        "detectedInconsistencies": consistency_issues,
        "checks": checks,
        "byColumn": consistency_by_column,
        "issues": consistency_issues,
    }

    return {
        "completeness": completeness,
        "uniqueness": uniqueness,
        "validity": validity,
        "consistency": consistency,
        "schemaComparison": _schema_comparison(raw_profile, frame),
        "repeatedIdentifiers": _repeated_identifiers(frame, effective_mapping),
        "missingBeforeByColumn": raw_missing,
        "missingAfterByColumn": processed_missing,
        "overallScoreExcluded": True,
    }
