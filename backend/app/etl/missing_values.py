from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from app.etl.extract import infer_column_type

DEFAULT_TOKENS: tuple[str, ...] = ("", "null", "nan", "<na>")
AMBIGUOUS_TOKENS: tuple[str, ...] = ("none", "n/a", "na", "?")
STRATEGY_LABELS = {
    "preserve": "Preserve missing values",
    "remove_rows": "Remove rows containing missing values",
    "remove_columns": "Remove selected columns containing missing values",
    "impute": "Impute missing values",
}
_STRATEGY_ALIASES = {
    "preserve": "preserve",
    "preservemissing": "preserve",
    "preservemissingvalues": "preserve",
    "removerows": "remove_rows",
    "removerowswithmissing": "remove_rows",
    "removecolumns": "remove_columns",
    "removecolumnswithmissing": "remove_columns",
    "impute": "impute",
    "imputation": "impute",
}
_NUMERIC_METHODS = {"mean", "median", "constant"}
_CATEGORICAL_METHODS = {"mode", "constant"}


def _normalise_tokens(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = [value]
    return tuple(dict.fromkeys(str(item).strip().casefold() for item in value))


def normalise_strategy(value: Any) -> str:
    key = "".join(character for character in str(value or "preserve").casefold() if character.isalnum())
    return _STRATEGY_ALIASES.get(key, "preserve")


def _normalise_column_map(value: Any) -> dict[str, tuple[str, ...]]:
    if not isinstance(value, dict):
        return {}
    return {str(column): _normalise_tokens(tokens) for column, tokens in value.items()}


def _normalise_imputations(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, dict[str, Any]] = {}
    for column, rule in value.items():
        if isinstance(rule, str):
            result[str(column)] = {"method": rule.strip().casefold()}
        elif isinstance(rule, dict):
            method = str(rule.get("method", rule.get("strategy", ""))).strip().casefold()
            if method:
                result[str(column)] = {"method": method, "value": rule.get("value", rule.get("constant", ""))}
    return result


@dataclass(frozen=True)
class MissingValueConfig:
    strategy: str = "preserve"
    tokens: tuple[str, ...] = DEFAULT_TOKENS
    extra_tokens: tuple[str, ...] = ()
    column_tokens: dict[str, tuple[str, ...]] = field(default_factory=dict)
    treat_empty_as_missing: bool = True
    treat_whitespace_as_missing: bool = True
    remove_columns: tuple[str, ...] = ()
    numeric_imputation: str | None = None
    categorical_imputation: str | None = None
    date_imputation: str | None = None
    column_imputations: dict[str, dict[str, Any]] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "strategyLabel": STRATEGY_LABELS[self.strategy],
            "tokens": list(self.tokens),
            "extraTokens": list(self.extra_tokens),
            "columnTokens": {column: list(tokens) for column, tokens in self.column_tokens.items()},
            "treatEmptyAsMissing": self.treat_empty_as_missing,
            "treatWhitespaceAsMissing": self.treat_whitespace_as_missing,
            "removeColumns": list(self.remove_columns),
            "numericImputation": self.numeric_imputation,
            "categoricalImputation": self.categorical_imputation,
            "dateImputation": self.date_imputation,
            "columnImputations": {
                column: dict(rule) for column, rule in self.column_imputations.items()
            },
            "ambiguousTokens": list(AMBIGUOUS_TOKENS),
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> MissingValueConfig:
        payload = value or {}
        if not isinstance(payload, dict):
            return cls()
        tokens_value = payload.get("tokens", payload.get("missingTokens"))
        tokens = DEFAULT_TOKENS if tokens_value is None else _normalise_tokens(tokens_value)
        extra_tokens = _normalise_tokens(payload.get("extraTokens", payload.get("additionalTokens", ())))
        return cls(
            strategy=normalise_strategy(payload.get("strategy", payload.get("missingValueStrategy"))),
            tokens=tokens,
            extra_tokens=extra_tokens,
            column_tokens=_normalise_column_map(
                payload.get("columnTokens", payload.get("tokensByColumn", {}))
            ),
            treat_empty_as_missing=bool(
                payload.get("treatEmptyAsMissing", payload.get("emptyIsMissing", True))
            ),
            treat_whitespace_as_missing=bool(
                payload.get("treatWhitespaceAsMissing", payload.get("whitespaceIsMissing", True))
            ),
            remove_columns=tuple(
                str(column).strip()
                for column in (payload.get("removeColumns", payload.get("columnsToRemove", [])) or [])
                if str(column).strip()
            ),
            numeric_imputation=_method(payload.get("numericImputation", payload.get("numericStrategy"))),
            categorical_imputation=_method(
                payload.get("categoricalImputation", payload.get("categoricalStrategy"))
            ),
            date_imputation=_method(payload.get("dateImputation", payload.get("dateStrategy"))),
            column_imputations=_normalise_imputations(
                payload.get("columnImputations", payload.get("columnStrategies", {}))
            ),
        )

    def tokens_for(self, column: str) -> set[str]:
        key = str(column).strip()
        if key in self.column_tokens:
            return set(self.column_tokens[key])
        return set(self.tokens) | set(self.extra_tokens)


def _method(value: Any) -> str | None:
    if value is None or value == "":
        return None
    result = str(value).strip().casefold()
    return result if result else None


def _missing_value(value: Any, tokens: set[str], *, empty: bool, whitespace: bool) -> tuple[bool, str | None]:
    if value is None:
        return True, "(null)"
    try:
        native = pd.isna(value)
        if bool(native):
            return True, "(null)"
    except (TypeError, ValueError):
        pass
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            if not value and empty:
                return True, "(empty)"
            if empty or whitespace:
                return True, "(whitespace)" if value else "(empty)"
            return False, None
        if stripped.casefold() in tokens:
            return True, stripped
    return False, None


def missing_mask(series: pd.Series, config: MissingValueConfig, column: str) -> pd.Series:
    tokens = config.tokens_for(column)
    values = [
        _missing_value(
            value,
            tokens,
            empty=config.treat_empty_as_missing,
            whitespace=config.treat_whitespace_as_missing,
        )[0]
        for value in series
    ]
    return pd.Series(values, index=series.index, dtype=bool)


def missing_predicate(config: MissingValueConfig, column: str) -> Callable[[Any], bool]:
    tokens = config.tokens_for(column)
    return lambda value: _missing_value(
        value,
        tokens,
        empty=config.treat_empty_as_missing,
        whitespace=config.treat_whitespace_as_missing,
    )[0]


def standardised_missing(value: Any) -> bool:
    return _missing_value(value, set(), empty=False, whitespace=False)[0]


def _safe_number(value: Any) -> float | None:
    try:
        number = float(str(value).strip().replace(",", ""))
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def _same_value(left: Any, right: Any) -> bool:
    if left is right:
        return True
    try:
        if bool(pd.isna(left)):
            return bool(pd.isna(right))
    except (TypeError, ValueError):
        pass
    try:
        return bool(left == right)
    except (TypeError, ValueError):
        return False


def _percentage(count: int, total: int) -> float:
    return round((count / total) * 100, 4) if total else 0.0


def analyse_missing_values(frame: pd.DataFrame, config: MissingValueConfig) -> dict[str, Any]:
    total_rows = len(frame)
    columns: list[dict[str, Any]] = []
    representations: Counter[str] = Counter()
    total_missing = 0
    rows_with_missing = pd.Series(False, index=frame.index)
    columns_with_missing = 0

    for column in frame.columns:
        series = frame[column]
        mask = missing_mask(series, config, str(column))
        found: Counter[str] = Counter()
        for value in series[mask]:
            label = _missing_value(
                value,
                config.tokens_for(str(column)),
                empty=config.treat_empty_as_missing,
                whitespace=config.treat_whitespace_as_missing,
            )[1]
            found[label or "(empty)"] += 1
        missing = int(mask.sum())
        total_missing += missing
        rows_with_missing = rows_with_missing | mask
        if missing:
            columns_with_missing += 1
        representations.update(found)
        columns.append(
            {
                "column": str(column),
                "dataType": infer_column_type(series, missing_fn=missing_predicate(config, str(column))),
                "totalRecords": total_rows,
                "nonMissing": total_rows - missing,
                "missing": missing,
                "missingPercentage": _percentage(missing, total_rows),
                "nonMissingPercentage": _percentage(total_rows - missing, total_rows),
                "representations": dict(found),
                "configuredTokens": sorted(config.tokens_for(str(column))),
            }
        )

    return {
        "totalRecords": total_rows,
        "totalColumns": len(frame.columns),
        "totalMissingValues": total_missing,
        "columnsWithMissing": columns_with_missing,
        "rowsWithMissing": int(rows_with_missing.sum()),
        "overallMissingPercentage": _percentage(
            total_missing, total_rows * max(len(frame.columns), 1)
        ),
        "overallNonMissingPercentage": _percentage(
            total_rows * max(len(frame.columns), 1) - total_missing,
            total_rows * max(len(frame.columns), 1),
        ),
        "representations": dict(representations),
        "columns": columns,
        "denominatorNote": (
            "Percentages are missing / total records for each column. Overall percentages use all cells."
        ),
    }


@dataclass
class MissingValueResult:
    dataframe: pd.DataFrame
    before: dict[str, Any]
    after: dict[str, Any]
    standardisation: dict[str, Any]
    operations: list[dict[str, Any]]
    rows_removed: list[int]
    affected_columns: list[str]
    columns_removed: list[dict[str, Any]]
    valid_values_preserved: bool

    def as_report(self) -> dict[str, Any]:
        return {
            "strategy": self.before.get("strategy", "preserve"),
            "before": self.before,
            "after": self.after,
            "standardisation": self.standardisation,
            "imputations": self.operations,
            "rowsRemoved": len(self.rows_removed),
            "removedRowNumbers": self.rows_removed,
            "rowsAffectedColumns": self.affected_columns,
            "columnsRemoved": self.columns_removed,
            "validValuesPreserved": self.valid_values_preserved,
            "policy": (
                "Recognised missing representations are standardised to a single internal missing value. "
                "Rows and columns are retained and no value is imputed unless explicitly selected."
            ),
        }


def _imputation_rule(
    config: MissingValueConfig, column: str, data_type: str
) -> tuple[str | None, Any, str]:
    explicit = config.column_imputations.get(column) or config.column_imputations.get(column.strip())
    if explicit:
        method = explicit.get("method")
        if method not in _NUMERIC_METHODS | _CATEGORICAL_METHODS:
            raise ValueError(f"Unsupported imputation method '{method}' for column '{column}'")
        return method, explicit.get("value"), "explicit"

    if data_type == "Numeric":
        method = config.numeric_imputation
        if method and method not in _NUMERIC_METHODS:
            raise ValueError(f"Mean/median/constant are the only numeric imputation methods; got '{method}'")
        return method, None, "type"
    if data_type == "Date":
        method = config.date_imputation
        if method:
            raise ValueError(
                "Date imputation requires an explicit column rule with a selected constant date"
            )
        return None, None, "type"
    if data_type == "Empty":
        return None, None, "type"
    method = config.categorical_imputation
    if method and method not in _CATEGORICAL_METHODS:
        raise ValueError(f"Mode/constant are the only categorical imputation methods; got '{method}'")
    return method, None, "type"


def _imputation_value(
    series: pd.Series, mask: pd.Series, method: str, constant: Any, data_type: str, column: str
) -> Any:
    present = series[~mask]
    if method == "constant":
        if constant is None or str(constant).strip() == "":
            raise ValueError(f"Constant imputation for column '{column}' requires a value")
        if data_type == "Numeric":
            number = _safe_number(constant)
            if number is None:
                raise ValueError(f"Constant imputation value for numeric column '{column}' is not numeric")
            return int(number) if number.is_integer() else number
        return str(constant)
    if method == "mode":
        if present.empty:
            raise ValueError(f"Mode imputation is not available for column '{column}' with no valid values")
        counts: Counter[str] = Counter()
        representatives: dict[str, Any] = {}
        for value in present:
            key = str(value).strip().casefold()
            counts[key] += 1
            representatives.setdefault(key, value)
        best = min(counts, key=lambda key: (-counts[key], key))
        return representatives[best]
    numbers = [_safe_number(value) for value in present]
    numbers = [number for number in numbers if number is not None]
    if not numbers:
        raise ValueError(f"{method} imputation is not available for column '{column}' with no numeric values")
    result = sum(numbers) / len(numbers) if method == "mean" else float(pd.Series(numbers).median())
    rounded = round(result, 10)
    return int(rounded) if float(rounded).is_integer() else rounded


def apply_missing_values(
    frame: pd.DataFrame, config: MissingValueConfig
) -> MissingValueResult:
    before = analyse_missing_values(frame, config)
    before["strategy"] = config.strategy
    before["strategyLabel"] = STRATEGY_LABELS[config.strategy]
    before["configuration"] = config.as_dict()

    standardised = frame.copy()
    masks: dict[str, pd.Series] = {}
    standardisation_counts: Counter[str] = Counter()
    valid_values_preserved = True
    for column in frame.columns:
        mask = missing_mask(frame[column], config, str(column))
        masks[str(column)] = mask
        values: list[Any] = []
        for position, value in enumerate(frame[column]):
            if bool(mask.iloc[position]):
                label = _missing_value(
                    value,
                    config.tokens_for(str(column)),
                    empty=config.treat_empty_as_missing,
                    whitespace=config.treat_whitespace_as_missing,
                )[1]
                standardisation_counts[label or "(empty)"] += 1
                values.append(None)
                continue
            values.append(value)
            original = frame[column].iloc[position]
            if not _same_value(original, value):
                valid_values_preserved = False
        standardised[column] = pd.Series(values, index=frame.index, dtype=object)

    rows_removed: list[int] = []
    affected_columns = [name for name, mask in masks.items() if bool(mask.any())]
    output = standardised.copy()
    if config.strategy == "remove_rows":
        any_missing = pd.Series(False, index=frame.index)
        for mask in masks.values():
            any_missing = any_missing | mask
        rows_removed = [position + 1 for position, flag in enumerate(any_missing) if bool(flag)]
        output = standardised.loc[~any_missing].copy().reset_index(drop=True)

    columns_removed: list[dict[str, Any]] = []
    if config.strategy == "remove_columns":
        by_name = {str(item["column"]): item for item in before["columns"]}
        for column in config.remove_columns:
            if column not in output.columns:
                continue
            stats = by_name.get(column, {})
            columns_removed.append(
                {
                    "column": column,
                    "missing": stats.get("missing", 0),
                    "missingPercentage": stats.get("missingPercentage", 0.0),
                    "reason": "Explicitly selected for removal",
                }
            )
        if columns_removed:
            output = output.drop(columns=[item["column"] for item in columns_removed])

    operations: list[dict[str, Any]] = []
    if config.strategy == "impute":
        for column in output.columns:
            mask = missing_mask(output[column], config, str(column))
            if not bool(mask.any()):
                continue
            data_type = infer_column_type(
                output[column], missing_fn=missing_predicate(config, str(column))
            )
            method, constant, source = _imputation_rule(config, str(column), data_type)
            if method is None:
                operations.append(
                    {
                        "column": str(column),
                        "method": None,
                        "filled": 0,
                        "dataType": data_type,
                        "reason": "No imputation method was selected for this column; missing values were preserved.",
                    }
                )
                continue
            fill_value = _imputation_value(output[column], mask, method, constant, data_type, str(column))
            for index in output.index[mask]:
                output.at[index, column] = fill_value
            operations.append(
                {
                    "column": str(column),
                    "method": method,
                    "value": fill_value,
                    "filled": int(mask.sum()),
                    "dataType": data_type,
                    "source": source,
                }
            )

    after = analyse_missing_values(output, config)
    after["strategy"] = config.strategy
    after["strategyLabel"] = STRATEGY_LABELS[config.strategy]
    return MissingValueResult(
        dataframe=output,
        before=before,
        after=after,
        standardisation={
            "performed": True,
            "cellsStandardised": sum(standardisation_counts.values()),
            "representations": dict(standardisation_counts),
            "internalRepresentation": None,
        },
        operations=operations,
        rows_removed=rows_removed,
        affected_columns=affected_columns,
        columns_removed=columns_removed,
        valid_values_preserved=valid_values_preserved,
    )


def preview_missing_values(frame: pd.DataFrame, config: MissingValueConfig) -> dict[str, Any]:
    result = apply_missing_values(frame.copy(), config)
    return result.as_report()
