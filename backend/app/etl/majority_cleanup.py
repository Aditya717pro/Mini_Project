from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from app.etl.extract import (
    AMBIGUOUS_DATE_PATTERN,
    ISO_DATE_PATTERN,
    YEAR_FIRST_DATE_PATTERN,
    infer_type_from_present,
    missing_labels,
)
from app.etl.missing_values import STRATEGY_LABELS, MissingValueConfig, MissingValueResult

if TYPE_CHECKING:
    from app.etl.progress import EtlProgressReporter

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
    return missing_labels(
        series,
        _tokens_for(config, column),
        treat_empty=config.treat_empty_as_missing,
        treat_whitespace=config.treat_whitespace_as_missing,
    )[0]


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
    *,
    codes: np.ndarray | None = None,
    uniques: np.ndarray | None = None,
) -> pd.Series:
    """Add type-aware invalid values to the recognised missing marker mask."""
    if data_type not in {"Numeric", "Date"}:
        return mask
    if codes is None or uniques is None:
        codes, uniques = pd.factorize(series, use_na_sentinel=False, sort=False)
    values = [str(value).strip() for value in uniques]
    if data_type == "Numeric":
        parsed = pd.to_numeric(
            pd.Series([value.replace(",", "") for value in values], dtype=str), errors="coerce"
        )
        invalid_unique = np.array([bool(pd.isna(number)) for number in parsed], dtype=bool)
    else:
        invalid_unique = np.array(
            [
                not any(pattern.fullmatch(value) for pattern in _DATE_PATTERNS)
                for value in values
            ],
            dtype=bool,
        )
    native_unique = np.array([bool(pd.isna(value)) for value in uniques], dtype=bool)
    invalid_unique = invalid_unique & ~native_unique
    return mask | pd.Series(invalid_unique[codes], index=series.index, dtype=bool)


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
    reporter: EtlProgressReporter | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Apply the automatic majority-based missing-value policy.

    Analysis always uses the original row count and happens before any column or
    row deletion, so missing values in columns marked for removal never delete rows.
    """
    started = time.perf_counter()
    stages: list[dict[str, Any]] = []
    config = config or MissingValueConfig()
    _PERCENT_MAP = {
        "Analysing missing values": 42,
        "Calculating percentages": 46,
        "Removing columns": 50,
        "Removing invalid rows": 56,
        "Validating output": 60,
    }

    def report(stage: str, message: str, stage_start: float) -> None:
        stages.append(
            {"stage": stage, "durationSeconds": round(time.perf_counter() - stage_start, 4)}
        )
        if progress_callback is not None:
            progress_callback(stage, _PERCENT_MAP.get(stage, 42), message)

    total_rows = len(frame)
    total_columns = len(frame.columns)
    total_cells = total_rows * total_columns

    stage_start = time.perf_counter()
    if reporter is not None:
        reporter.start_stage(
            "analysing_missing",
            message=f"Analysing missing and invalid values across {total_columns} columns and {total_rows:,} rows.",
            total=max(total_cells, 1),
            indeterminate=total_cells == 0,
        )
    masks: dict[str, pd.Series] = {}
    types: dict[str, str] = {}
    missing_counts: dict[str, int] = {}
    for position, column in enumerate(frame.columns, start=1):
        name = str(column)
        series = frame[column]
        base, codes, _labels, uniques = missing_labels(
            series,
            _tokens_for(config, name),
            treat_empty=config.treat_empty_as_missing,
            treat_whitespace=config.treat_whitespace_as_missing,
            return_uniques=True,
        )
        data_type = infer_column_data_type(series, base, config, name)
        invalid = invalid_mask(series, base, data_type, codes=codes, uniques=uniques)
        masks[name] = invalid
        types[name] = data_type
        missing_counts[name] = int(invalid.sum())
        if reporter is not None:
            reporter.update_work(
                "analysing_missing",
                position * total_rows,
                message=f"Analysed {position} of {total_columns} columns for missing or invalid values.",
            )
    if reporter is not None:
        reporter.complete_stage(
            "analysing_missing",
            completed=total_cells,
            message=f"Analysed {total_columns} columns and {total_rows:,} rows for missing or invalid values.",
        )
    report(
        "Analysing missing values",
        f"Analysed {total_columns} columns and {total_rows} rows for missing or invalid values.",
        stage_start,
    )

    stage_start = time.perf_counter()
    if reporter is not None:
        reporter.start_stage(
            "calculating_percentages",
            message=f"Calculating valid and missing percentages for {total_columns} columns.",
            total=max(total_columns, 1),
            indeterminate=total_columns == 0,
        )
    column_stats: list[dict[str, Any]] = []
    retained: list[str] = []
    removed: list[dict[str, Any]] = []
    for position, column in enumerate(frame.columns, start=1):
        name = str(column)
        missing_count = missing_counts[name]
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
        if reporter is not None:
            reporter.update_work("calculating_percentages", position)
    fallback_applied = len(retained) == 0 and total_columns > 0
    if fallback_applied:
        retained = [str(column) for column in frame.columns]
        removed = []
        for item in column_stats:
            item["decision"] = "retain"
            item["reason"] = (
                "No column exceeded 50% valid values; complete-row fallback applied across all columns"
            )
    if reporter is not None:
        reporter.complete_stage(
            "calculating_percentages",
            completed=total_columns,
            message=(
                "No column exceeded 50% valid values; retaining all columns."
                if fallback_applied
                else f"Retaining {len(retained)} column(s); removing {len(removed)} column(s)."
            ),
        )
    report(
        "Calculating percentages",
        (
            "No column exceeded 50% valid values; retaining all columns and removing rows with empty values."
            if fallback_applied
            else f"Retaining {len(retained)} column(s); removing {len(removed)} column(s)."
        ),
        stage_start,
    )

    stage_start = time.perf_counter()
    if reporter is not None:
        reporter.start_stage(
            "identifying_columns_to_remove",
            message="Applying majority-based column selection.",
            total=max(total_columns, 1),
            indeterminate=total_columns == 0,
        )
    retained_set = set(retained)
    for position in range(1, total_columns + 1):
        if reporter is not None:
            reporter.update_work("identifying_columns_to_remove", position)
    if reporter is not None:
        reporter.complete_stage(
            "identifying_columns_to_remove",
            completed=total_columns,
            message=f"Identified {len(removed)} column(s) to remove.",
        )

    stage_start_remove = time.perf_counter()
    if reporter is not None:
        reporter.start_stage(
            "removing_columns",
            message=f"Removing {len(removed)} column(s).",
            total=max(total_columns, 1),
            indeterminate=total_columns == 0,
        )
    cleaned = frame[[column for column in frame.columns if str(column) in retained_set]].copy()
    if reporter is not None:
        reporter.complete_stage(
            "removing_columns",
            completed=total_columns,
            message=(
                "Complete-row fallback: no columns removed."
                if fallback_applied
                else f"Removed {len(removed)} column(s) with 50% or fewer valid values."
            ),
        )
    report(
        "Removing columns",
        (
            "Complete-row fallback: no columns removed."
            if fallback_applied
            else f"Removed {len(removed)} column(s) with 50% or fewer valid values."
        ),
        stage_start_remove,
    )

    stage_start = time.perf_counter()
    if reporter is not None:
        reporter.start_stage(
            "removing_invalid_rows",
            message=f"Removing rows with invalid values across {len(retained)} retained columns.",
            total=max(total_rows * max(len(retained), 1), 1),
            indeterminate=not retained,
        )
    any_invalid = pd.Series(False, index=frame.index, dtype=bool)
    rows_removed_by_column: dict[str, int] = {}
    retained_total_cells = total_rows * max(len(retained), 1)
    for position, item in enumerate([entry for entry in column_stats if entry["decision"] == "retain"], start=1):
        name = item["column"]
        mask = masks[name]
        count = missing_counts[name]
        item["rowsRemoved"] = count
        if count:
            rows_removed_by_column[name] = count
        any_invalid |= mask
        if reporter is not None:
            reporter.update_work(
                "removing_invalid_rows",
                position * total_rows,
                message=f"Evaluated {position} of {len(retained)} retained columns for row filtering.",
            )
    removed_positions = (np.flatnonzero(any_invalid.to_numpy()) + 1).tolist()
    rows_removed = len(removed_positions)
    cleaned = cleaned.loc[~any_invalid].reset_index(drop=True)
    if reporter is not None:
        reporter.complete_stage(
            "removing_invalid_rows",
            completed=retained_total_cells,
            message=f"Removed {rows_removed} row(s) containing missing values in retained columns.",
        )
    report(
        "Removing invalid rows",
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
