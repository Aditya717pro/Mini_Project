from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import pandas as pd

from app.etl.extract import (
    AMBIGUOUS_DATE_PATTERN,
    ISO_DATE_PATTERN,
    YEAR_FIRST_DATE_PATTERN,
    infer_type_from_present,
)
from app.etl.missing_values import STRATEGY_LABELS, MissingValueConfig, MissingValueResult

ProgressCallback = Callable[[str, int, str], None]
_TYPE_SAMPLE_LIMIT = 5000
_DATE_PATTERNS = (ISO_DATE_PATTERN, YEAR_FIRST_DATE_PATTERN, AMBIGUOUS_DATE_PATTERN)


def _tokens_for(config: MissingValueConfig, column: str) -> set[str]:
    return {
        token.casefold()
        for token in (*config.tokens_for(column), *config.extra_tokens)
        if token
    }


def missing_mask(series: pd.Series, config: MissingValueConfig, column: str) -> pd.Series:
    """Vectorised, type-safe detection of recognised missing markers."""
    tokens = _tokens_for(config, column)
    native = series.isna()
    is_string = series.map(lambda value: isinstance(value, str))
    text = series.where(is_string, "").astype(str)
    stripped = text.str.strip()
    casefolded = stripped.str.casefold()

    marker = casefolded.isin(tokens - {""})
    if config.treat_empty_as_missing:
        marker |= stripped == ""
    elif config.treat_whitespace_as_missing:
        marker |= (stripped == "") & (text != "")
    return (native | (is_string & marker)).astype(bool)


def _present_sample(series: pd.Series, mask: pd.Series) -> list[str]:
    present = series.loc[~mask]
    if len(present) == 0:
        return []
    if len(present) > _TYPE_SAMPLE_LIMIT:
        step = max(1, len(present) // _TYPE_SAMPLE_LIMIT)
        present = present.iloc[::step]
    return [str(value).strip() for value in present]


def infer_column_data_type(
    series: pd.Series, mask: pd.Series, config: MissingValueConfig, column: str
) -> str:
    sample = _present_sample(series, mask)
    inferred, _, _ = infer_type_from_present(sample)
    if sample:
        numeric = pd.to_numeric(
            pd.Series(sample, dtype=str).str.replace(",", "", regex=False), errors="coerce"
        )
        numeric_ratio = float(numeric.notna().mean())
        if inferred == "Mixed" and numeric_ratio >= 0.9:
            return "Numeric"
        if inferred in {"Text", "Mixed"} and numeric_ratio >= 0.6:
            return "Numeric"
    return inferred


def invalid_mask(
    series: pd.Series,
    mask: pd.Series,
    data_type: str,
) -> pd.Series:
    """Add type-aware invalid values to the recognised missing marker mask."""
    if data_type == "Numeric":
        present = series.loc[~mask].astype(str).str.replace(",", "", regex=False)
        parsed = pd.to_numeric(present, errors="coerce")
        invalid = pd.Series(False, index=series.index, dtype=bool)
        invalid.loc[parsed.index] = parsed.isna()
        return mask | invalid
    if data_type == "Date":
        present = series.loc[~mask].astype(str).str.strip()
        valid = pd.Series(False, index=present.index, dtype=bool)
        for pattern in _DATE_PATTERNS:
            valid |= present.str.fullmatch(pattern).fillna(False)
        invalid = pd.Series(False, index=series.index, dtype=bool)
        invalid.loc[present.index] = ~valid
        return mask | invalid
    return mask


def _round(value: float) -> float:
    return round(float(value), 2)


def _explanation(item: dict[str, Any]) -> str:
    name = item["column"]
    valid_pct = item["validPercentage"]
    missing_pct = item["missingPercentage"]
    valid_count = item["validCount"]
    missing_count = item["missingCount"]
    rows_removed = item["rowsRemoved"]
    if item["decision"] == "remove":
        if valid_count == 0:
            cause = "all values missing or invalid (100% missing)"
        elif valid_pct == 50:
            cause = "50% or fewer valid values (exactly 50% valid / 50% missing)"
        else:
            cause = "50% or fewer valid values"
        return (
            f"{name}: {valid_pct:g}% valid ({valid_count}), {missing_pct:g}% missing "
            f"({missing_count}). Column removed ({cause}). "
            f"No rows were deleted because of {name}."
        )
    if rows_removed:
        return (
            f"{name}: {valid_pct:g}% valid ({valid_count}), {missing_pct:g}% missing "
            f"({missing_count}). Column retained. {rows_removed} rows containing missing "
            f"{name} values were removed."
        )
    return (
        f"{name}: {valid_pct:g}% valid ({valid_count}), {missing_pct:g}% missing "
        f"({missing_count}). Column retained. No rows removed for {name}."
    )


def apply_majority_cleanup(
    frame: pd.DataFrame,
    config: MissingValueConfig | None = None,
    *,
    progress_callback: ProgressCallback | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Apply the automatic majority-based missing-value policy.

    Analysis always uses the original row count and happens before any column or
    row deletion, so missing values in columns marked for removal never delete rows.
    """
    started = time.perf_counter()
    stages: list[dict[str, Any]] = []
    config = config or MissingValueConfig()

    def report(stage: str, percent: int, message: str, stage_start: float) -> None:
        stages.append(
            {"stage": stage, "durationSeconds": round(time.perf_counter() - stage_start, 4)}
        )
        if progress_callback is not None:
            progress_callback(stage, percent, message)

    total_rows = len(frame)
    total_columns = len(frame.columns)
    stage_start = time.perf_counter()
    masks: dict[str, pd.Series] = {}
    types: dict[str, str] = {}
    for column in frame.columns:
        name = str(column)
        series = frame[column]
        base = missing_mask(series, config, name)
        data_type = infer_column_data_type(series, base, config, name)
        masks[name] = invalid_mask(series, base, data_type)
        types[name] = data_type
    report(
        "Analysing missing values",
        42,
        f"Analysed {total_columns} columns and {total_rows} rows for missing or invalid values.",
        stage_start,
    )

    stage_start = time.perf_counter()
    column_stats: list[dict[str, Any]] = []
    retained: list[str] = []
    removed: list[dict[str, Any]] = []
    for column in frame.columns:
        name = str(column)
        invalid = masks[name]
        missing_count = int(invalid.sum())
        valid_count = total_rows - missing_count
        valid_pct = _round((valid_count / total_rows) * 100) if total_rows else 0.0
        missing_pct = _round((missing_count / total_rows) * 100) if total_rows else 0.0
        keep = total_rows > 0 and valid_count > total_rows / 2
        item: dict[str, Any] = {
            "column": name,
            "dataType": types[name],
            "totalRows": total_rows,
            "validCount": valid_count,
            "missingCount": missing_count,
            "validPercentage": valid_pct,
            "missingPercentage": missing_pct,
            "decision": "retain" if keep else "remove",
            "reason": (
                "More than 50% valid values; rows with missing/invalid values are removed"
                if keep
                else (
                    "100% missing or invalid values"
                    if valid_count == 0
                    else "50% or fewer valid values"
                )
            ),
            "rowsRemoved": 0,
        }
        column_stats.append(item)
        if keep:
            retained.append(name)
        else:
            removed.append(
                {
                    "column": name,
                    "reason": item["reason"],
                    "validCount": valid_count,
                    "missingCount": missing_count,
                    "validPercentage": valid_pct,
                    "missingPercentage": missing_pct,
                    "dataType": item["dataType"],
                }
            )
    fallback_applied = len(retained) == 0 and total_columns > 0
    if fallback_applied:
        retained = [str(column) for column in frame.columns]
        removed = []
        for item in column_stats:
            item["decision"] = "retain"
            item["reason"] = (
                "No column exceeded 50% valid values; complete-row fallback applied across all columns"
            )
    report(
        "Calculating percentages",
        46,
        (
            "No column exceeded 50% valid values; retaining all columns and removing rows with empty values."
            if fallback_applied
            else f"Retaining {len(retained)} column(s); removing {len(removed)} column(s)."
        ),
        stage_start,
    )

    stage_start = time.perf_counter()
    cleaned = frame[[column for column in frame.columns if str(column) in set(retained)]].copy()
    report(
        "Removing columns",
        50,
        (
            "Complete-row fallback: no columns removed."
            if fallback_applied
            else f"Removed {len(removed)} column(s) with 50% or fewer valid values."
        ),
        stage_start,
    )

    stage_start = time.perf_counter()
    any_invalid = pd.Series(False, index=frame.index, dtype=bool)
    rows_removed_by_column: dict[str, int] = {}
    for item in column_stats:
        if item["decision"] != "retain":
            continue
        name = item["column"]
        mask = masks[name]
        count = int(mask.sum())
        item["rowsRemoved"] = count
        if count:
            rows_removed_by_column[name] = count
        any_invalid |= mask
    removed_positions = [position + 1 for position, flag in enumerate(any_invalid) if bool(flag)]
    rows_removed = len(removed_positions)
    cleaned = cleaned.loc[~any_invalid].reset_index(drop=True)
    report(
        "Removing invalid rows",
        56,
        f"Removed {rows_removed} row(s) containing missing values in retained columns.",
        stage_start,
    )

    stage_start = time.perf_counter()
    final_missing = sum(int(masks[name][~any_invalid].sum()) for name in retained)
    validation_status = "passed" if final_missing == 0 else "failed"
    duration = round(time.perf_counter() - started, 4)
    explanations = [_explanation(item) for item in column_stats]
    cleanup_report: dict[str, Any] = {
        "policy": (
            "Automatic majority-based handling: columns with more than 50% valid values are retained "
            "and rows with missing/invalid values in those retained columns are removed; columns with "
            "50% or fewer valid values are removed without deleting rows for them. "
            "When no column exceeds 50% valid values, all columns are retained and rows with empty "
            "values are removed instead."
        ),
        "fallbackApplied": fallback_applied,
        "originalRows": total_rows,
        "originalColumns": total_columns,
        "finalRows": len(cleaned),
        "finalColumns": len(cleaned.columns),
        "rowsRemoved": rows_removed,
        "removedRowNumbers": removed_positions,
        "rowsRemovedByColumn": rows_removed_by_column,
        "columns": column_stats,
        "columnsRetained": retained,
        "columnsRemoved": removed,
        "finalMissingValueCount": final_missing,
        "processingDurationSeconds": duration,
        "validationStatus": validation_status,
        "explanations": explanations,
        "stages": stages,
    }
    report(
        "Validating output",
        60,
        f"Validated {len(cleaned)} rows and {len(cleaned.columns)} columns; "
        f"{final_missing} missing value(s) remain.",
        stage_start,
    )
    return cleaned, compatibility_missing_result(cleanup_report, cleaned, config)


def compatibility_missing_result(
    cleanup_report: dict[str, Any],
    cleaned: pd.DataFrame,
    config: MissingValueConfig,
) -> MissingValueResult:
    """Build a legacy-compatible MissingValueResult from the majority analysis."""
    before_columns = [
        {
            "column": item["column"],
            "dataType": item["dataType"],
            "totalRecords": item["totalRows"],
            "nonMissing": item["validCount"],
            "missing": item["missingCount"],
            "missingPercentage": item["missingPercentage"],
            "nonMissingPercentage": item["validPercentage"],
            "originalEmptyCells": 0,
            "originalWhitespaceCells": 0,
            "nativeMissingValues": 0,
            "normalisedMarkers": item["missingCount"],
            "normalizedMarkers": item["missingCount"],
            "originalEmptyPercentage": 0.0,
            "normalizedMarkerPercentage": item["missingPercentage"],
            "recognizedMarkers": [],
            "representations": {},
            "configuredTokens": sorted(config.tokens_for(item["column"])),
        }
        for item in cleanup_report["columns"]
    ]
    original_total_cells = cleanup_report["originalRows"] * max(cleanup_report["originalColumns"], 1)
    total_missing = sum(item["missingCount"] for item in cleanup_report["columns"])
    before = {
        "strategy": "majority_cleanup",
        "strategyLabel": "Automatic Majority-Based Cleanup",
        "totalRecords": cleanup_report["originalRows"],
        "totalColumns": cleanup_report["originalColumns"],
        "totalCells": original_total_cells,
        "totalMissingValues": total_missing,
        "columnsWithMissing": sum(1 for item in before_columns if item["missing"]),
        "rowsWithMissing": len(set(cleanup_report["removedRowNumbers"])),
        "originalEmptyCells": 0,
        "originalWhitespaceCells": 0,
        "nativeMissingValues": 0,
        "normalisedMarkers": total_missing,
        "normalizedMarkers": total_missing,
        "missingPercentage": _round((total_missing / max(original_total_cells, 1)) * 100),
        "overallMissingPercentage": _round((total_missing / max(original_total_cells, 1)) * 100),
        "overallNonMissingPercentage": _round(
            ((original_total_cells - total_missing) / max(original_total_cells, 1)) * 100
        ),
        "normalizedMarkerPercentage": _round((total_missing / max(original_total_cells, 1)) * 100),
        "emptyDataset": cleanup_report["originalRows"] == 0,
        "representations": {},
        "markerRepresentations": {},
        "recognizedTokens": [],
        "columns": before_columns,
        "denominatorNote": (
            "Each column's percentage is (missing or invalid / original row count) x 100, "
            "calculated before any rows or columns are removed."
        ),
    }
    after_columns = [
        {
            "column": str(column),
            "missing": 0,
            "missingPercentage": 0.0,
            "totalRecords": cleanup_report["finalRows"],
        }
        for column in cleaned.columns
    ]
    after = {
        "strategy": "majority_cleanup",
        "strategyLabel": "Automatic Majority-Based Cleanup",
        "totalRecords": cleanup_report["finalRows"],
        "totalColumns": cleanup_report["finalColumns"],
        "totalCells": cleanup_report["finalRows"] * cleanup_report["finalColumns"],
        "totalMissingValues": cleanup_report["finalMissingValueCount"],
        "columnsWithMissing": 0,
        "rowsWithMissing": 0,
        "originalEmptyCells": 0,
        "originalWhitespaceCells": 0,
        "nativeMissingValues": 0,
        "normalisedMarkers": 0,
        "normalizedMarkers": 0,
        "missingPercentage": 0.0,
        "overallMissingPercentage": 0.0,
        "overallNonMissingPercentage": 100.0,
        "normalizedMarkerPercentage": 0.0,
        "emptyDataset": cleanup_report["finalRows"] == 0,
        "representations": {},
        "markerRepresentations": {},
        "recognizedTokens": [],
        "columns": after_columns,
        "denominatorNote": before["denominatorNote"],
    }
    standardisation = {
        "performed": True,
        "cellsStandardised": 0,
        "nativeMissingPreserved": 0,
        "representations": {},
        "policy": cleanup_report["policy"],
    }
    return MissingValueResult(
        dataframe=cleaned,
        before=before,
        after=after,
        standardisation=standardisation,
        operations=[],
        rows_removed=list(cleanup_report["removedRowNumbers"]),
        affected_columns=list(cleanup_report["columnsRetained"]),
        columns_removed=list(cleanup_report["columnsRemoved"]),
        valid_values_preserved=True,
        after_normalisation=before,
        normalisation=standardisation,
        approval={
            "required": False,
            "obtained": False,
            "basis": (
                "Automatic governed majority-based cleanup; no imputation or synthetic values. "
                "Original uploaded file is unchanged."
            ),
        },
        indicator_columns=[],
        deleted_missing_by_column=dict(cleanup_report["rowsRemovedByColumn"]),
        majority_cleanup=cleanup_report,
    )


__all__ = [
    "STRATEGY_LABELS",
    "apply_majority_cleanup",
    "compatibility_missing_result",
    "invalid_mask",
    "missing_mask",
]
