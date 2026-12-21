from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

import pandas as pd

from app.etl.extract import is_missing

BOOLEAN_TOKENS = {
    "true": True,
    "false": False,
    "yes": True,
    "no": False,
    "y": True,
    "n": False,
}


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
        {
            column: dataframe[column].map(lambda value: normalize_duplicate_value(value, missing_fn))
            for column in columns
        },
        index=dataframe.index,
    )
    duplicate_mask = normalized.duplicated(keep="first")
    duplicate_rows = [position + 1 for position, duplicate in enumerate(duplicate_mask) if duplicate]
    kept_rows = [position + 1 for position, duplicate in enumerate(duplicate_mask) if not duplicate]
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
