from __future__ import annotations

from decimal import Decimal, InvalidOperation
from functools import lru_cache
from typing import Any

import numpy as np
import pandas as pd

from app.etl.extract import is_missing
from app.etl.missing_values import standardised_missing

BOOLEAN_TOKENS = {
    "true": True,
    "false": False,
    "yes": True,
    "no": False,
    "y": True,
    "n": False,
}
_SEPARATOR = "\x01"
_MISSING_KEY = "missing" + _SEPARATOR
_DECIMAL_FORMAT = r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$"


def normalize_duplicate_value(value: Any, missing_fn=is_missing) -> tuple[str, Any]:
    if missing_fn(value):
        return ("missing", "")
    if isinstance(value, bool):
        return ("boolean", value)
    if isinstance(value, pd.Timestamp):
        return ("datetime", value.isoformat())
    text = str(value).strip()
    if not text:
        return ("missing", "")
    lowered = text.casefold()
    if lowered in BOOLEAN_TOKENS:
        return ("boolean", BOOLEAN_TOKENS[lowered])
    numeric_candidate = text.replace(",", "")
    try:
        number = Decimal(numeric_candidate)
        if number.is_finite():
            return ("number", format(number.normalize(), "f"))
    except (InvalidOperation, ValueError):
        pass
    return ("text", " ".join(text.split()).casefold())


@lru_cache(maxsize=200_000)
def _normalize_string_key(text: str, *, native_only: bool = False) -> str:
    stripped = text.strip()
    if not stripped:
        return _MISSING_KEY
    lowered = stripped.casefold()
    if not native_only and lowered in {"?", "na", "n/a", "n.a.", "null", "none", "nan", "<na>"}:
        return _MISSING_KEY
    if lowered in BOOLEAN_TOKENS:
        return "boolean" + _SEPARATOR + str(BOOLEAN_TOKENS[lowered])
    candidate = stripped.replace(",", "")
    canonical = _canonical_decimal(candidate)
    if canonical is not None:
        return "number" + _SEPARATOR + canonical
    return "text" + _SEPARATOR + " ".join(stripped.split()).casefold()


def _canonical_decimal(candidate: str) -> str | None:
    if len(candidate) > 32:
        try:
            number = Decimal(candidate)
        except InvalidOperation:
            return None
        return format(number.normalize(), "f") if number.is_finite() else None
    try:
        number = float(candidate)
    except ValueError:
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    negative = candidate.startswith("-")
    body = candidate.lstrip("+-")
    if "e" in body or "E" in body:
        try:
            return format(Decimal(candidate).normalize(), "f")
        except InvalidOperation:
            return None
    int_part, dot, frac_part = body.partition(".")
    int_part = int_part.lstrip("0") or "0"
    frac_part = frac_part.rstrip("0")
    canonical = int_part + ("." + frac_part if frac_part else "")
    if negative:
        canonical = "-" + canonical
    return canonical


def _normalize_value_cached(value: Any, *, native_only: bool = False) -> str:
    if isinstance(value, str):
        return _normalize_string_key(value, native_only=native_only)
    if value is None or isinstance(value, (int, float)) and value != value:
        return _MISSING_KEY
    if isinstance(value, bool):
        return "boolean" + _SEPARATOR + str(value)
    if isinstance(value, pd.Timestamp):
        return "datetime" + _SEPARATOR + value.isoformat()
    try:
        if pd.isna(value):
            return _MISSING_KEY
    except (TypeError, ValueError):
        pass
    return _normalize_string_key(str(value), native_only=native_only)


def _normalized_column(series: pd.Series, *, missing_fn=is_missing) -> pd.Series:
    native_only = missing_fn is standardised_missing
    if missing_fn is not is_missing and not native_only:
        return series.map(lambda value: _SEPARATOR.join(map(str, normalize_duplicate_value(value, missing_fn))))
    codes, uniques = pd.factorize(series, sort=False)
    lookup = np.array(
        [_normalize_value_cached(value, native_only=native_only) for value in uniques],
        dtype=object,
    )
    result = np.empty(len(codes), dtype=object)
    valid = codes >= 0
    result[valid] = lookup[codes[valid]]
    result[~valid] = _MISSING_KEY
    return pd.Series(result, index=series.index)


def detect_exact_duplicates(
    dataframe: pd.DataFrame, compared_columns: list[str], *, missing_fn=is_missing
) -> dict[str, Any]:
    columns = [str(column) for column in compared_columns if str(column) in dataframe.columns]
    if not columns:
        return {
            "duplicateMask": pd.Series(False, index=dataframe.index),
            "duplicateCount": 0,
            "columnsCompared": [],
            "duplicateSourceRows": [],
            "keptSourceRows": [],
        }
    normalized = pd.DataFrame(
        {column: _normalized_column(dataframe[column], missing_fn=missing_fn) for column in columns},
        index=dataframe.index,
    )
    duplicate_mask = normalized.duplicated(keep="first")
    positions = np.arange(1, len(duplicate_mask) + 1)
    flags = duplicate_mask.to_numpy(dtype=bool)
    duplicate_rows = positions[flags].tolist()
    kept_rows = positions[~flags].tolist()
    return {
        "duplicateMask": duplicate_mask,
        "duplicateCount": int(duplicate_mask.sum()),
        "columnsCompared": columns,
        "duplicateSourceRows": duplicate_rows,
        "keptSourceRows": kept_rows,
    }


def remove_exact_duplicates(dataframe: pd.DataFrame, compared_columns: list[str]) -> dict[str, Any]:
    detection = detect_exact_duplicates(dataframe, compared_columns)
    deduplicated = dataframe.loc[~detection["duplicateMask"]].copy().reset_index(drop=True)
    return {
        "dataframe": deduplicated,
        "duplicateCount": detection["duplicateCount"],
        "duplicatesRemoved": detection["duplicateCount"],
        "rowsBeforeDedup": len(dataframe),
        "rowsAfterDedup": len(deduplicated),
        "columnsCompared": detection["columnsCompared"],
        "duplicateSourceRows": detection["duplicateSourceRows"],
        "keptSourceRows": detection["keptSourceRows"],
    }


def verify_no_exact_duplicates(dataframe: pd.DataFrame, compared_columns: list[str]) -> int:
    return int(detect_exact_duplicates(dataframe, compared_columns)["duplicateCount"])
