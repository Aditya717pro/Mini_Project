from __future__ import annotations

import hashlib
import math
import random
import re
from typing import Any

import numpy as np
import pandas as pd

from app.synthmed.services.dataset_service import analyse_dataframe, json_safe

NUMERIC_RANGE_PATTERN = re.compile(
    r"^\s*(-?\d+(?:\.\d+)?)\s*(?:-|–|—)\s*(-?\d+(?:\.\d+)?)\s*$"
)
DATE_COLUMN_PATTERN = re.compile(
    r"(?:^|[^a-z])(?:date|time|year|month|day|dob|birth|visit)(?:$|[^a-z])|^birthday$",
    re.IGNORECASE,
)
MISSING_TOKENS = {"", "?", "na", "n/a", "nan", "none", "null"}


def _missing(value: Any) -> bool:
    if value is None or value is pd.NA:
        return True
    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return str(value).strip().lower() in MISSING_TOKENS


def parse_interval(value: Any) -> tuple[float, float, int] | None:
    if _missing(value):
        return None
    match = NUMERIC_RANGE_PATTERN.match(str(value).strip())
    if match is None:
        return None
    try:
        low = float(match.group(1))
        high = float(match.group(2))
    except ValueError:
        return None
    if not math.isfinite(low) or not math.isfinite(high) or low > high:
        return None
    if 1900 <= low <= 2100 and 1 <= high <= 12:
        return None
    if 1900 <= high <= 2100 and 1 <= low <= 12:
        return None
    if 1900 <= low <= 2100 and 1900 <= high <= 2100 and high - low <= 2:
        return None
    decimals = max(
        len(part.split(".", 1)[1]) if "." in part else 0
        for part in (match.group(1), match.group(2))
    )
    return low, high, decimals


def _seed_for(config: dict[str, Any], column: str) -> int:
    base = config.get("numericRangeConversionSeed")
    if base is None:
        base = config.get("seed")
    if base is None:
        base = 0
    digest = hashlib.sha256(f"{base}|{column}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def _interval_counts(values: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        parsed = parse_interval(value)
        if parsed is None:
            continue
        low, high, _ = parsed
        key = f"{low:g}-{high:g}"
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _row_intervals(series: pd.Series, decimals: int) -> list[dict[str, float | int] | None]:
    intervals: list[dict[str, float | int] | None] = []
    for value in series.tolist():
        parsed = parse_interval(value)
        if parsed is None:
            intervals.append(None)
            continue
        lower, upper, _ = parsed
        intervals.append(
            {"lower": lower, "upper": upper, "decimals": int(decimals)}
        )
    return intervals


def detect_numeric_ranges(
    frame: pd.DataFrame,
    columns: list[str],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config = dict(config or {})
    enabled = bool(config.get("convertNumericRanges", True))
    analysis = analyse_dataframe(frame)
    excluded = {str(column) for column in (config.get("identifierColumns") or [])}
    excluded.update(str(column) for column in analysis.get("potentialIdentifierColumns") or [])
    report: dict[str, Any] = {
        "enabled": enabled,
        "applied": False,
        "detectedColumns": [],
        "columns": {},
        "missingValuesPreserved": True,
        "sampling": "Uniform within each observed numeric interval; bounds are retained.",
    }

    for column in columns:
        if column not in frame.columns or column in excluded or DATE_COLUMN_PATTERN.search(str(column)):
            continue
        series = frame[column]
        if (
            pd.api.types.is_numeric_dtype(series)
            or pd.api.types.is_bool_dtype(series)
            or pd.api.types.is_datetime64_any_dtype(series)
        ):
            continue
        values = [value for value in series.tolist() if not _missing(value)]
        if len(values) < 4:
            continue
        parsed = [parse_interval(value) for value in values]
        if any(item is None for item in parsed) or len({str(value).strip() for value in values}) < 2:
            continue
        bounds = [(item[0], item[1]) for item in parsed if item is not None]
        if all(low == high for low, high in bounds):
            continue
        decimals = max(item[2] for item in parsed if item is not None)
        report["detectedColumns"].append(str(column))
        report["columns"][str(column)] = {
            "sourceColumn": str(column),
            "intervalCount": len({f"{low:g}-{high:g}" for low, high in bounds}),
            "intervalCounts": _interval_counts([str(value) for value in values]),
            "observedMinimum": min(low for low, _ in bounds),
            "observedMaximum": max(high for _, high in bounds),
            "decimalPlaces": decimals,
            "integerIntervals": decimals == 0,
            "convertedValues": len(values),
            "missingValuesPreserved": int(series.map(_missing).sum()),
            "rowIntervals": _row_intervals(series, decimals),
        }

    report["applied"] = enabled and bool(report["detectedColumns"])
    if not enabled:
        report["sampling"] = "Conversion disabled; interval labels are retained as categorical values."
    return report


def _resolve_report(
    frame: pd.DataFrame,
    columns: list[str],
    config: dict[str, Any],
) -> dict[str, Any]:
    stored = config.get("numericRangeConversions")
    if isinstance(stored, dict) and "detectedColumns" in stored:
        report = json_safe(stored)
        report["detectedColumns"] = [
            str(column) for column in report.get("detectedColumns") or [] if column in columns
        ]
        report["columns"] = {
            str(column): value
            for column, value in (report.get("columns") or {}).items()
            if str(column) in report["detectedColumns"]
        }
        report["enabled"] = bool(config.get("convertNumericRanges", True))
        report["applied"] = report["enabled"] and bool(report["detectedColumns"])
        if not report["enabled"]:
            report["sampling"] = "Conversion disabled; interval labels are retained as categorical values."
        return report
    return detect_numeric_ranges(frame, columns, config)


def convert_numeric_ranges(
    frame: pd.DataFrame,
    config: dict[str, Any],
    columns: list[str],
) -> tuple[pd.DataFrame, dict[str, Any]]:
    report = _resolve_report(frame, columns, config)
    output = frame.copy()
    if not report["applied"] or not report["detectedColumns"]:
        return output, json_safe(report)

    for column in report["detectedColumns"]:
        details = report["columns"][column]
        rng = np.random.default_rng(_seed_for(config, column))
        decimals = int(details["decimalPlaces"])
        details["rowIntervals"] = _row_intervals(output[column], decimals)
        converted: list[Any] = []
        for value in output[column].tolist():
            parsed = parse_interval(value)
            if parsed is None:
                converted.append(pd.NA if _missing(value) else value)
                continue
            low, high, _ = parsed
            if decimals == 0:
                converted.append(int(rng.integers(int(low), int(high) + 1)))
            else:
                converted.append(round(float(rng.uniform(low, high)), decimals))
        missing = any(pd.isna(value) for value in converted)
        if decimals == 0:
            output[column] = pd.Series(converted, index=output.index, dtype="Int64" if missing else "int64")
        else:
            output[column] = pd.Series(converted, index=output.index, dtype="Float64" if missing else "float64")
    return output, json_safe(report)


def apply_numeric_range_conversion(
    frame: pd.DataFrame,
    config: dict[str, Any],
    columns: list[str],
) -> tuple[pd.DataFrame, dict[str, Any], dict[str, Any]]:
    updated = dict(config)
    updated.setdefault("convertNumericRanges", True)
    if updated.get("numericRangeConversionSeed") is None:
        seed = updated.get("seed")
        updated["numericRangeConversionSeed"] = int(seed) if seed is not None else random.randrange(1, 2**31)

    converted, report = convert_numeric_ranges(frame, updated, columns)
    updated["numericRangeConversions"] = json_safe(report)

    detected = [str(column) for column in (report.get("detectedColumns") or [])]
    if detected:
        numerical = [str(column) for column in (updated.get("numericalColumns") or [])]
        categorical = [str(column) for column in (updated.get("categoricalColumns") or [])]
        for column in detected:
            if report["applied"]:
                if column not in numerical:
                    numerical.append(column)
                categorical = [item for item in categorical if item != column]
            else:
                numerical = [item for item in numerical if item != column]
                if column not in categorical:
                    categorical.append(column)
        updated["numericalColumns"] = numerical
        updated["categoricalColumns"] = categorical
    return converted, updated, json_safe(report)


def constrain_generated_ranges(
    synthetic: pd.DataFrame,
    config: dict[str, Any],
) -> tuple[pd.DataFrame, dict[str, Any]]:
    conversions = config.get("numericRangeConversions") or {}
    details_by_column = conversions.get("columns") or {}
    output = synthetic.copy()
    report: dict[str, Any] = {
        "enabled": bool(conversions.get("applied")),
        "columns": {},
        "method": "Generated values are clipped to observed numeric-interval bounds.",
    }
    if not report["enabled"]:
        return output, report

    for column, details in details_by_column.items():
        if column not in output.columns:
            continue
        lower = float(details["observedMinimum"])
        upper = float(details["observedMaximum"])
        numeric = pd.to_numeric(output[column], errors="coerce")
        clipped = numeric.clip(lower=lower, upper=upper)
        changed = int(((numeric.notna() & clipped.notna()) & (numeric != clipped)).sum())
        if bool(details.get("integerIntervals")):
            output[column] = clipped.round().astype("Int64")
        else:
            output[column] = clipped
        report["columns"][str(column)] = {
            "lower": lower,
            "upper": upper,
            "clippedValues": changed,
        }
    return output, json_safe(report)
