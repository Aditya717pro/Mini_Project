from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pandas as pd

from app.etl.extract import ISO_DATE_PATTERN, YEAR_FIRST_DATE_PATTERN, infer_column_type

# Keep the configurable default in sync with the markers recognised during extraction.
# Otherwise transformation would standardise tokens that the missing-value analysis
# still counts as valid, and post-load verification would fail.
DEFAULT_TOKENS: tuple[str, ...] = ("", "?", "na", "n/a", "n.a.", "null", "none", "nan", "<na>")
AMBIGUOUS_TOKENS: tuple[str, ...] = ("none", "n/a", "na", "?")
STRATEGY_LABELS = {
    "preserve": "Keep Missing Values",
    "remove_rows": "Drop Rows (Researcher Approved)",
    "remove_columns": "Drop Columns (Researcher Approved)",
    "impute": "Impute Selected Columns (Researcher Approved)",
}
STRATEGY_OPTIONS = [
    {
        "value": "preserve",
        "label": STRATEGY_LABELS["preserve"],
        "approvalRequired": False,
        "description": "Normalise recognised markers only; keep every missing value, row and column.",
    },
    {
        "value": "impute",
        "label": STRATEGY_LABELS["impute"],
        "approvalRequired": True,
        "description": "Fill selected columns using an explicit, type-validated method approved by a researcher.",
    },
    {
        "value": "remove_rows",
        "label": STRATEGY_LABELS["remove_rows"],
        "approvalRequired": True,
        "description": "Delete rows containing missing values after reviewing the affected count.",
    },
    {
        "value": "remove_columns",
        "label": STRATEGY_LABELS["remove_columns"],
        "approvalRequired": True,
        "description": "Delete explicitly selected non-identifier columns after reviewing affected counts.",
    },
]
_STRATEGY_ALIASES = {
    "preserve": "preserve",
    "preservemissing": "preserve",
    "preservemissingvalues": "preserve",
    "keepmissing": "preserve",
    "keepmissingvalues": "preserve",
    "removerows": "remove_rows",
    "removerowswithmissing": "remove_rows",
    "droprows": "remove_rows",
    "removecolumns": "remove_columns",
    "removecolumnswithmissing": "remove_columns",
    "dropcolumns": "remove_columns",
    "impute": "impute",
    "imputation": "impute",
}
_NUMERIC_METHODS = {"mean", "median", "constant"}
_CATEGORICAL_METHODS = {"mode", "constant"}
_ALL_METHODS = _NUMERIC_METHODS | _CATEGORICAL_METHODS
_MISSING_LABELS = {"(empty)", "(null)", "(whitespace)"}
_IDENTIFIER_PATTERN = re.compile(
    r"(patient|participant|subject|record|sample|case|person|specimen)[\s_-]*id",
    re.IGNORECASE,
)
_RESERVED_IDENTIFIERS = {"id", "ids", "row_id", "rowid", "recordid", "patientid", "subjectid"}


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
                result[str(column)] = {
                    "method": method,
                    "value": rule.get("value", rule.get("constant", "")),
                }
    return result


def is_protected_identifier(column: str) -> bool:
    """Return True for identity columns that must never be imputed or removed."""
    name = str(column).strip()
    return bool(_IDENTIFIER_PATTERN.search(name)) or name.casefold() in _RESERVED_IDENTIFIERS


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
    numeric_constant: Any = None
    categorical_imputation: str | None = None
    categorical_constant: Any = None
    date_imputation: str | None = None
    column_imputations: dict[str, dict[str, Any]] = field(default_factory=dict)
    approved: bool = False
    approved_by: str | None = None
    approved_at: str | None = None
    approval_note: str = ""
    indicator_columns: bool = False

    @property
    def approval_required(self) -> bool:
        return bool(
            self.strategy != "preserve"
            or self.column_imputations
            or self.numeric_imputation
            or self.categorical_imputation
            or self.date_imputation
            or self.indicator_columns
        )

    @property
    def approval_obtained(self) -> bool:
        return bool(self.approved and (self.approved_by or "").strip())

    def approval_basis(self) -> str:
        if not self.approval_obtained:
            return "No researcher approval was obtained; only default marker normalisation is permitted."
        recorded_at = self.approved_at or "time not recorded"
        basis = f"Explicit researcher approval recorded for {self.approved_by} at {recorded_at}."
        if self.approval_note:
            basis += f" Note: {self.approval_note}"
        return basis

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "strategyLabel": STRATEGY_LABELS[self.strategy],
            "strategyOptions": STRATEGY_OPTIONS,
            "tokens": list(self.tokens),
            "extraTokens": list(self.extra_tokens),
            "columnTokens": {column: list(tokens) for column, tokens in self.column_tokens.items()},
            "treatEmptyAsMissing": self.treat_empty_as_missing,
            "treatWhitespaceAsMissing": self.treat_whitespace_as_missing,
            "removeColumns": list(self.remove_columns),
            "numericImputation": self.numeric_imputation,
            "numericConstant": self.numeric_constant,
            "categoricalImputation": self.categorical_imputation,
            "categoricalConstant": self.categorical_constant,
            "dateImputation": self.date_imputation,
            "columnImputations": {
                column: dict(rule) for column, rule in self.column_imputations.items()
            },
            "ambiguousTokens": list(AMBIGUOUS_TOKENS),
            "approvalRequired": self.approval_required,
            "approvalObtained": self.approval_obtained,
            "approved": self.approved,
            "approvedBy": self.approved_by,
            "approvedAt": self.approved_at,
            "approvalNote": self.approval_note,
            "indicatorColumns": self.indicator_columns,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> MissingValueConfig:
        payload = value or {}
        if not isinstance(payload, dict):
            return cls()
        tokens_value = payload.get("tokens", payload.get("missingTokens"))
        tokens = DEFAULT_TOKENS if tokens_value is None else _normalise_tokens(tokens_value)
        extra_tokens = _normalise_tokens(payload.get("extraTokens", payload.get("additionalTokens", ())))
        approved_by = payload.get("approvedBy", payload.get("researcher", payload.get("approvedByUser")))
        approved = bool(
            payload.get("approved")
            or payload.get("approvalObtained")
            or payload.get("approvalGranted")
            or (payload.get("confirmation") in {True, "approve", "approved", "confirm"})
        )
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
            numeric_constant=payload.get("numericConstant"),
            categorical_imputation=_method(
                payload.get("categoricalImputation", payload.get("categoricalStrategy"))
            ),
            categorical_constant=payload.get("categoricalConstant"),
            date_imputation=_method(payload.get("dateImputation", payload.get("dateStrategy"))),
            column_imputations=_normalise_imputations(
                payload.get("columnImputations", payload.get("columnStrategies", {}))
            ),
            approved=approved,
            approved_by=str(approved_by).strip() if approved_by else None,
            approved_at=str(payload.get("approvedAt", "")).strip() or None,
            approval_note=str(
                payload.get("approvalNote", payload.get("approvalReason", "")) or ""
            ).strip(),
            indicator_columns=bool(
                payload.get("indicatorColumns", payload.get("addMissingIndicators", False))
            ),
        )

    def with_server_approval(self, researcher: str) -> MissingValueConfig:
        """Stamp authoritative approval provenance from the authenticated researcher."""
        if not self.approval_required:
            return self
        return MissingValueConfig(
            strategy=self.strategy,
            tokens=self.tokens,
            extra_tokens=self.extra_tokens,
            column_tokens=self.column_tokens,
            treat_empty_as_missing=self.treat_empty_as_missing,
            treat_whitespace_as_missing=self.treat_whitespace_as_missing,
            remove_columns=self.remove_columns,
            numeric_imputation=self.numeric_imputation,
            numeric_constant=self.numeric_constant,
            categorical_imputation=self.categorical_imputation,
            categorical_constant=self.categorical_constant,
            date_imputation=self.date_imputation,
            column_imputations=self.column_imputations,
            approved=self.approved,
            approved_by=str(researcher).strip() or None,
            approved_at=datetime.now(UTC).isoformat(),
            approval_note=self.approval_note,
            indicator_columns=self.indicator_columns,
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
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            if not value and empty:
                return True, "(empty)"
            if empty or whitespace:
                return True, "(whitespace)" if value else "(empty)"
            return False, None
        if tokens and stripped.casefold() in tokens:
            return True, stripped
        return False, None
    try:
        if bool(pd.isna(value)):
            return True, "(null)"
    except (TypeError, ValueError):
        pass
    return False, None


def missing_mask(series: pd.Series, config: MissingValueConfig, column: str) -> pd.Series:
    tokens = {token.casefold() for token in config.tokens_for(column) if token}
    native = series.isna()
    is_string = series.map(lambda value: isinstance(value, str))
    text = series.where(is_string, "").astype(str)
    stripped = text.str.strip()
    marker = stripped.str.casefold().isin(tokens - {""})
    if config.treat_empty_as_missing:
        marker |= stripped == ""
    elif config.treat_whitespace_as_missing:
        marker |= (stripped == "") & (text != "")
    return (native | (is_string & marker)).astype(bool)


def missing_predicate(config: MissingValueConfig, column: str) -> Callable[[Any], bool]:
    tokens = config.tokens_for(column)
    return lambda value: _missing_value(
        value,
        tokens,
        empty=config.treat_empty_as_missing,
        whitespace=config.treat_whitespace_as_missing,
    )[0]


def standardised_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return False
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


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
    """Dynamic column-wise missing-value analysis derived entirely from observed data."""
    total_rows = len(frame)
    columns: list[dict[str, Any]] = []
    representations: Counter[str] = Counter()
    total_missing = 0
    total_empty = 0
    total_whitespace = 0
    total_native = 0
    total_normalised = 0
    rows_with_missing = pd.Series(False, index=frame.index)
    columns_with_missing = 0

    for column in frame.columns:
        series = frame[column]
        name = str(column)
        mask = missing_mask(series, config, name)
        found: Counter[str] = Counter()
        empty_cells = 0
        whitespace_cells = 0
        native_cells = 0
        normalised_cells = 0
        for value in series[mask]:
            label = _missing_value(
                value,
                config.tokens_for(name),
                empty=config.treat_empty_as_missing,
                whitespace=config.treat_whitespace_as_missing,
            )[1]
            label = label or "(empty)"
            found[label] += 1
            if label == "(empty)":
                empty_cells += 1
                normalised_cells += 1
            elif label == "(whitespace)":
                whitespace_cells += 1
                normalised_cells += 1
            elif label == "(null)":
                native_cells += 1
            else:
                normalised_cells += 1
        missing = int(mask.sum())
        total_missing += missing
        total_empty += empty_cells
        total_whitespace += whitespace_cells
        total_native += native_cells
        total_normalised += normalised_cells
        rows_with_missing = rows_with_missing | mask
        if missing:
            columns_with_missing += 1
        representations.update(found)
        marker_tokens = sorted(label for label in found if label not in _MISSING_LABELS)
        columns.append(
            {
                "column": name,
                "dataType": infer_column_type(series, missing_fn=missing_predicate(config, name)),
                "totalRecords": total_rows,
                "nonMissing": total_rows - missing,
                "missing": missing,
                "missingPercentage": _percentage(missing, total_rows),
                "nonMissingPercentage": _percentage(total_rows - missing, total_rows),
                "originalEmptyCells": empty_cells,
                "originalWhitespaceCells": whitespace_cells,
                "nativeMissingValues": native_cells,
                "normalisedMarkers": normalised_cells,
                "normalizedMarkers": normalised_cells,
                "originalEmptyPercentage": _percentage(empty_cells, total_rows),
                "normalizedMarkerPercentage": _percentage(normalised_cells, total_rows),
                "recognizedMarkers": marker_tokens,
                "representations": dict(found),
                "configuredTokens": sorted(config.tokens_for(name)),
            }
        )

    total_cells = total_rows * max(len(frame.columns), 1)
    return {
        "totalRecords": total_rows,
        "totalColumns": len(frame.columns),
        "totalCells": total_cells,
        "totalMissingValues": total_missing,
        "columnsWithMissing": columns_with_missing,
        "rowsWithMissing": int(rows_with_missing.sum()),
        "originalEmptyCells": total_empty,
        "originalWhitespaceCells": total_whitespace,
        "nativeMissingValues": total_native,
        "normalisedMarkers": total_normalised,
        "normalizedMarkers": total_normalised,
        "missingPercentage": _percentage(total_missing, total_cells),
        "overallMissingPercentage": _percentage(total_missing, total_cells),
        "overallNonMissingPercentage": _percentage(total_cells - total_missing, total_cells),
        "normalizedMarkerPercentage": _percentage(total_normalised, total_cells),
        "emptyDataset": total_rows == 0 or len(frame.columns) == 0,
        "representations": dict(representations),
        "markerRepresentations": {
            token: count
            for token, count in representations.items()
            if token not in _MISSING_LABELS
        },
        "recognizedTokens": sorted(
            {token for token in representations if token not in _MISSING_LABELS}
        ),
        "columns": columns,
        "denominatorNote": (
            "Each column's percentage is (missing / total records) x 100. Overall percentages use all "
            "cells. Empty cells and native nulls are counted separately from normalised string markers."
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
    after_normalisation: dict[str, Any]
    normalisation: dict[str, Any]
    approval: dict[str, Any]
    indicator_columns: list[str] = field(default_factory=list)
    deleted_missing_by_column: dict[str, int] = field(default_factory=dict)
    majority_cleanup: dict[str, Any] | None = None
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def as_report(self) -> dict[str, Any]:
        return {
            "strategy": self.before.get("strategy", "preserve"),
            "strategyLabel": self.before.get("strategyLabel", STRATEGY_LABELS["preserve"]),
            "before": self.before,
            "afterNormalisation": self.after_normalisation,
            "after": self.after,
            "standardisation": self.standardisation,
            "normalisation": self.normalisation,
            "imputations": self.operations,
            "operations": self.operations,
            "rowsRemoved": len(self.rows_removed),
            "removedRowNumbers": self.rows_removed,
            "rowsAffectedColumns": self.affected_columns,
            "columnsRemoved": self.columns_removed,
            "indicatorColumns": self.indicator_columns,
            "deletedMissingByColumn": dict(self.deleted_missing_by_column),
            "approval": self.approval,
            "majority_cleanup": self.majority_cleanup,
            "timestamp": self.timestamp,
            "validValuesPreserved": self.valid_values_preserved,
            "policy": (
                "Step 1 normalises recognised missing markers in the processed copy only (never the "
                "original upload) without imputing. Step 2 handles missing values only under explicit "
                "researcher approval; retained missing values are never replaced with zero."
            ),
        }


def _validate_constant(constant: Any, data_type: str, column: str) -> Any:
    if constant is None or str(constant).strip() == "":
        raise ValueError(f"Constant imputation for column '{column}' requires a researcher-supplied value")
    text = str(constant).strip()
    if data_type == "Numeric":
        number = _safe_number(text)
        if number is None:
            raise ValueError(f"Constant imputation value for numeric column '{column}' is not numeric")
        return int(number) if number.is_integer() else number
    if data_type == "Date":
        if not (ISO_DATE_PATTERN.fullmatch(text) or YEAR_FIRST_DATE_PATTERN.fullmatch(text)):
            raise ValueError(
                f"Constant imputation for date column '{column}' requires an explicit ISO / year-first date"
            )
        normalised = text.replace("/", "-")
        try:
            datetime.strptime(normalised, "%Y-%m-%d")
        except ValueError as error:
            raise ValueError(
                f"Constant imputation date '{text}' for column '{column}' is not a valid calendar date"
            ) from error
        return text
    return str(constant)


def _imputation_rule(
    config: MissingValueConfig, column: str, data_type: str
) -> tuple[str | None, Any, str]:
    explicit = config.column_imputations.get(column) or config.column_imputations.get(column.strip())
    if explicit:
        method = explicit.get("method")
        if method not in _ALL_METHODS:
            raise ValueError(f"Unsupported imputation method '{method}' for column '{column}'")
        return method, explicit.get("value"), "explicit"

    if data_type == "Numeric":
        method = config.numeric_imputation
        if method and method not in _NUMERIC_METHODS:
            raise ValueError(f"Mean/median/constant are the only numeric imputation methods; got '{method}'")
        return method, config.numeric_constant if method == "constant" else None, "type"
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
    return method, config.categorical_constant if method == "constant" else None, "type"


def _imputation_value(
    series: pd.Series, mask: pd.Series, method: str, constant: Any, data_type: str, column: str
) -> tuple[Any, dict[str, Any]]:
    """Compute an imputation value and a truthful statistical summary of its derivation."""
    present = series[~mask]
    if method == "constant":
        value = _validate_constant(constant, data_type, column)
        return value, {
            "statistic": "researcher_constant",
            "value": value,
            "sourceValues": 0,
            "typeValidated": True,
            "note": "Explicit researcher-supplied constant; no clinical value was invented.",
        }
    if method == "mode":
        if present.empty:
            raise ValueError(f"Mode imputation is not available for column '{column}' with no valid values")
        counts: Counter[str] = Counter()
        representatives: dict[str, Any] = {}
        for value in present:
            key = str(value).strip().casefold()
            counts[key] += 1
            representatives.setdefault(key, value)
        best_count = max(counts.values())
        tied = sorted(key for key, count in counts.items() if count == best_count)
        best = tied[0]
        return representatives[best], {
            "statistic": "mode",
            "value": representatives[best],
            "sourceValues": len(present),
            "frequency": best_count,
            "tieCount": len(tied),
            "deterministicTieBreak": len(tied) > 1,
            "note": (
                "Deterministic tie-break by lexicographic category order."
                if len(tied) > 1
                else "Most frequent observed non-missing value."
            ),
        }
    numbers = [_safe_number(value) for value in present]
    numbers = [number for number in numbers if number is not None]
    if not numbers:
        raise ValueError(f"{method} imputation is not available for column '{column}' with no numeric values")
    result = sum(numbers) / len(numbers) if method == "mean" else float(pd.Series(numbers).median())
    rounded = round(result, 10)
    value = int(rounded) if float(rounded).is_integer() else rounded
    return value, {
        "statistic": method,
        "value": value,
        "sourceValues": len(numbers),
        "observedMin": min(numbers),
        "observedMax": max(numbers),
        "note": f"{method.title()} of observed non-missing numeric values; no clinical range assumed.",
    }


def validate_missing_value_config(
    config: MissingValueConfig,
    frame: pd.DataFrame,
    *,
    enforce_approval: bool = True,
) -> dict[str, Any]:
    """Validate medical-safety rules and return a per-column handling plan."""
    issues: list[str] = []
    warnings: list[str] = []
    columns = [str(column) for column in frame.columns]
    approval_required = config.approval_required
    approval_obtained = config.approval_obtained
    if approval_required and enforce_approval and not approval_obtained:
        issues.append(
            "Explicit researcher approval with researcher identity is required before imputation, "
            "missing-value deletion, or missing-indicator columns can be applied."
        )

    if config.strategy == "remove_columns":
        if not config.remove_columns:
            issues.append("Drop Columns requires an explicit selection of columns to remove.")
        for column in config.remove_columns:
            if column not in columns:
                issues.append(f"Selected column '{column}' for removal does not exist in this dataset.")
            elif is_protected_identifier(column):
                issues.append(f"Identifier column '{column}' cannot be removed by missing-value handling.")
    elif config.remove_columns:
        warnings.append("Selected removal columns are ignored because the strategy is not 'remove_columns'.")

    for column, rule in config.column_imputations.items():
        if column not in columns:
            issues.append(f"Imputation column '{column}' does not exist in this dataset.")
        elif is_protected_identifier(column):
            issues.append(f"Identifier column '{column}' cannot be imputed; original values must be preserved.")
        if rule.get("method") not in _ALL_METHODS:
            issues.append(f"Unsupported imputation method '{rule.get('method')}' for column '{column}'.")

    rules: dict[str, dict[str, Any]] = {}
    for column in columns:
        mask = missing_mask(frame[column], config, column)
        missing = int(mask.sum())
        data_type = infer_column_type(frame[column], missing_fn=missing_predicate(config, column))
        explicit = config.column_imputations.get(column)
        method: str | None = None
        constant: Any = None
        source = "none"
        if config.strategy == "impute" or explicit:
            method, constant, source = _imputation_rule(config, column, data_type)
            if method and missing:
                if is_protected_identifier(column):
                    issues.append(f"Identifier column '{column}' cannot be imputed.")
                if method in {"mean", "median"} and data_type != "Numeric":
                    issues.append(
                        f"Mean/median imputation is not allowed for non-numeric column '{column}' ({data_type})."
                    )
                if method == "mode" and data_type == "Numeric" and source != "explicit":
                    issues.append(
                        f"Mode imputation on numeric column '{column}' requires explicit researcher selection."
                    )
                if method == "constant":
                    try:
                        _validate_constant(constant, data_type, column)
                    except ValueError as error:
                        issues.append(str(error))
                if data_type == "Date" and method != "constant":
                    issues.append(
                        f"Date column '{column}' requires an explicitly selected constant date; "
                        "no date is inferred."
                    )
        if method:
            warnings.append(
                f"Column '{column}' ({data_type}) will use {method} imputation for {missing} missing cell(s)."
            )
        rules[column] = {
            "column": column,
            "dataType": data_type,
            "originalMissing": missing,
            "method": method,
            "constant": constant,
            "source": source,
            "protectedIdentifier": is_protected_identifier(column),
        }

    if enforce_approval and issues:
        raise ValueError("Invalid missing-value configuration: " + "; ".join(dict.fromkeys(issues)))

    return {
        "approvalRequired": approval_required,
        "approvalObtained": approval_obtained,
        "approvalBasis": config.approval_basis(),
        "blockingIssues": list(dict.fromkeys(issues)),
        "warnings": warnings,
        "canApply": not issues and (not approval_required or approval_obtained),
        "rules": rules,
    }


def _indicator_name(column: str, existing: set[str]) -> str:
    candidate = f"{column}_missing_indicator"
    suffix = 2
    while candidate in existing:
        candidate = f"{column}_missing_indicator_{suffix}"
        suffix += 1
    return candidate


def apply_missing_values(
    frame: pd.DataFrame,
    config: MissingValueConfig,
    *,
    validation: dict[str, Any] | None = None,
    enforce_approval: bool = True,
) -> MissingValueResult:
    """Normalise markers on a processed copy, then apply only explicitly approved handling."""
    check = validation or validate_missing_value_config(config, frame, enforce_approval=enforce_approval)
    timestamp = datetime.now(UTC).isoformat()
    before = analyse_missing_values(frame, config)
    before["strategy"] = config.strategy
    before["strategyLabel"] = STRATEGY_LABELS[config.strategy]
    before["configuration"] = config.as_dict()

    standardised = frame.copy()
    masks: dict[str, pd.Series] = {}
    standardisation_counts: Counter[str] = Counter()
    per_column_normalisation: dict[str, dict[str, Any]] = {}
    native_missing_total = 0
    valid_values_preserved = True
    for column in frame.columns:
        name = str(column)
        mask = missing_mask(frame[column], config, name)
        masks[name] = mask
        values: list[Any] = []
        found: Counter[str] = Counter()
        tokens = config.tokens_for(name)
        for value, is_missing_value in zip(frame[column], mask, strict=True):
            if is_missing_value:
                label = _missing_value(
                    value,
                    tokens,
                    empty=config.treat_empty_as_missing,
                    whitespace=config.treat_whitespace_as_missing,
                )[1] or "(empty)"
                if label == "(null)":
                    native_missing_total += 1
                else:
                    standardisation_counts[label] += 1
                    found[label] += 1
                values.append(None)
            else:
                values.append(value)
        standardised[column] = pd.Series(values, index=frame.index, dtype=object)
        empty_cells = int(found.get("(empty)", 0))
        whitespace_cells = int(found.get("(whitespace)", 0))
        per_column_normalisation[name] = {
            "column": name,
            "normalisedMarkers": int(sum(found.values())),
            "normalizedMarkers": int(sum(found.values())),
            "originalEmptyCells": empty_cells,
            "originalWhitespaceCells": whitespace_cells,
            "nativeMissingValues": int(mask.sum()) - int(sum(found.values())),
            "totalMissing": int(mask.sum()),
            "missingPercentage": before["columns"][list(frame.columns).index(column)]["missingPercentage"],
            "representations": dict(found),
        }

    after_normalisation = analyse_missing_values(standardised, config)
    after_normalisation["strategy"] = config.strategy
    after_normalisation["strategyLabel"] = STRATEGY_LABELS[config.strategy]
    normalisation = {
        "performed": True,
        "cellsStandardised": sum(standardisation_counts.values()),
        "nativeMissingPreserved": native_missing_total,
        "totalMissingCells": before["totalMissingValues"],
        "representations": dict(standardisation_counts),
        "perColumn": per_column_normalisation,
        "internalRepresentation": None,
        "policy": (
            "Recognised missing markers are normalised to proper missing values in the processed copy "
            "only. This is not imputation; original empty cells are counted separately from other markers."
        ),
    }

    rows_removed: list[int] = []
    affected_columns = [name for name, mask in masks.items() if bool(mask.any())]
    output = standardised.copy()
    operations: list[dict[str, Any]] = []
    deleted_missing_by_column: dict[str, int] = {}
    indicator_columns: list[str] = []
    existing_columns = {str(column) for column in output.columns}
    approval_meta = {
        "approvalRequired": bool(check["approvalRequired"]),
        "approvalObtained": bool(check["approvalObtained"]),
        "approvalBasis": check["approvalBasis"],
        "executionStatus": "completed",
        "timestamp": timestamp,
    }

    if config.strategy == "remove_rows":
        any_missing = pd.Series(False, index=frame.index)
        for mask in masks.values():
            any_missing = any_missing | mask
        rows_removed = [position + 1 for position, flag in enumerate(any_missing) if bool(flag)]
        for name, mask in masks.items():
            deleted = int(mask[any_missing].sum())
            if deleted:
                deleted_missing_by_column[name] = deleted
        output = standardised.loc[~any_missing].copy().reset_index(drop=True)
        operations.append(
            {
                "column": "(rows)",
                "strategy": "remove_rows",
                "method": "drop_rows",
                "originalMissingCount": before["totalMissingValues"],
                "imputedCount": 0,
                "deletedMissing": sum(deleted_missing_by_column.values()),
                "deletedRows": len(rows_removed),
                "deletedMissingByColumn": dict(deleted_missing_by_column),
                "remainingMissing": 0,
                **approval_meta,
            }
        )

    columns_removed: list[dict[str, Any]] = []
    if config.strategy == "remove_columns":
        by_name = {str(item["column"]): item for item in after_normalisation["columns"]}
        for column in config.remove_columns:
            if column not in output.columns:
                continue
            stats = by_name.get(column, {})
            missing = int(stats.get("missing", 0) or 0)
            columns_removed.append(
                {
                    "column": column,
                    "missing": missing,
                    "missingPercentage": stats.get("missingPercentage", 0.0),
                    "reason": "Explicitly selected and approved for removal",
                }
            )
            deleted_missing_by_column[column] = missing
            operations.append(
                {
                    "column": column,
                    "strategy": "remove_columns",
                    "method": "drop_column",
                    "originalMissingCount": missing,
                    "imputedCount": 0,
                    "deletedMissing": missing,
                    "remainingMissing": 0,
                    **approval_meta,
                }
            )
        if columns_removed:
            output = output.drop(columns=[item["column"] for item in columns_removed])

    if config.strategy == "impute" or config.column_imputations:
        for column in output.columns:
            name = str(column)
            mask = missing_mask(output[column], config, name)
            if not bool(mask.any()):
                continue
            data_type = infer_column_type(
                output[column], missing_fn=missing_predicate(config, name)
            )
            method, constant, source = _imputation_rule(config, name, data_type)
            if method is None:
                operations.append(
                    {
                        "column": name,
                        "strategy": "preserve",
                        "method": None,
                        "originalMissingCount": int(mask.sum()),
                        "imputedCount": 0,
                        "dataType": data_type,
                        "statisticalSummary": {
                            "statistic": "none",
                            "note": "No imputation method was selected for this column; missing values were preserved.",
                        },
                        "remainingMissing": int(mask.sum()),
                        "approvalRequired": False,
                        "approvalObtained": None,
                        "approvalBasis": "No imputation applied; default preservation policy.",
                        "executionStatus": "completed",
                        "timestamp": timestamp,
                    }
                )
                continue
            fill_value, summary = _imputation_value(
                output[column], mask, method, constant, data_type, name
            )
            imputed_count = int(mask.sum())
            for index in output.index[mask]:
                output.at[index, column] = fill_value
            indicator: str | None = None
            if config.indicator_columns and config.approval_obtained:
                indicator = _indicator_name(name, existing_columns)
                existing_columns.add(indicator)
                originally_missing = set(output.index[mask])
                output[indicator] = pd.Series(
                    ["originally_missing" if idx in originally_missing else "present" for idx in output.index],
                    index=output.index,
                    dtype=object,
                )
                indicator_columns.append(indicator)
            operations.append(
                {
                    "column": name,
                    "strategy": "impute",
                    "method": method,
                    "value": fill_value,
                    "filled": imputed_count,
                    "imputedCount": imputed_count,
                    "originalMissingCount": imputed_count,
                    "deletedMissing": 0,
                    "remainingMissing": 0,
                    "dataType": data_type,
                    "source": source,
                    "statisticalSummary": {**summary, "method": method},
                    "indicatorColumn": indicator,
                    **approval_meta,
                }
            )

    after = analyse_missing_values(output, config)
    after["strategy"] = config.strategy
    after["strategyLabel"] = STRATEGY_LABELS[config.strategy]
    return MissingValueResult(
        dataframe=output,
        before=before,
        after=after,
        standardisation=normalisation,
        operations=operations,
        rows_removed=rows_removed,
        affected_columns=affected_columns,
        columns_removed=columns_removed,
        valid_values_preserved=valid_values_preserved,
        after_normalisation=after_normalisation,
        normalisation=normalisation,
        approval={
            "required": bool(check["approvalRequired"]),
            "obtained": bool(check["approvalObtained"]),
            "approvedBy": config.approved_by,
            "approvedAt": config.approved_at,
            "approvalNote": config.approval_note,
            "basis": check["approvalBasis"],
        },
        indicator_columns=indicator_columns,
        deleted_missing_by_column=deleted_missing_by_column,
        timestamp=timestamp,
    )


def preview_missing_values(
    frame: pd.DataFrame,
    config: MissingValueConfig,
    *,
    enforce_approval: bool = False,
) -> dict[str, Any]:
    """Compute a read-only before/after preview without applying changes to any stored artifact."""
    check = validate_missing_value_config(config, frame, enforce_approval=False)
    if check["approvalRequired"] and not check["approvalObtained"]:
        check["blockingIssues"].append(
            "Explicit researcher approval with researcher identity is required before imputation, "
            "missing-value deletion, or missing-indicator columns can be applied."
        )
    try:
        result = apply_missing_values(frame.copy(), config, validation=check, enforce_approval=False)
        report = result.as_report()
        before = result.before
        after_normalisation = result.after_normalisation
        after = result.after
        standardisation = result.standardisation
        operations = result.operations
        rows_removed = len(result.rows_removed)
        columns_removed = [item["column"] for item in result.columns_removed]
        affected_columns = result.affected_columns
        indicator_columns = result.indicator_columns
        valid_values_preserved = result.valid_values_preserved
    except ValueError as error:
        # An incomplete preview configuration (for example, an empty constant or a
        # column with no valid values for mode/mean) must still return the baseline
        # analysis along with an actionable blocking issue.
        before = analyse_missing_values(frame, config)
        before["strategy"] = config.strategy
        before["strategyLabel"] = STRATEGY_LABELS[config.strategy]
        after_normalisation = {
            "totalMissingValues": before["totalMissingValues"],
            "totalRecords": before["totalRecords"],
        }
        after = dict(after_normalisation)
        standardisation = {
            "performed": True,
            "cellsStandardised": before["normalisedMarkers"],
            "representations": before["representations"],
        }
        operations = []
        rows_removed = 0
        columns_removed = []
        affected_columns = []
        indicator_columns = []
        valid_values_preserved = True
        check["blockingIssues"].append(str(error))
        report = {
            "strategy": config.strategy,
            "strategyLabel": STRATEGY_LABELS[config.strategy],
            "before": before,
            "afterNormalisation": after_normalisation,
            "after": after,
            "standardisation": standardisation,
            "normalisation": standardisation,
            "imputations": operations,
            "operations": operations,
            "rowsRemoved": 0,
            "removedRowNumbers": [],
            "rowsAffectedColumns": [],
            "columnsRemoved": [],
            "indicatorColumns": [],
            "deletedMissingByColumn": {},
            "approval": {
                "required": check["approvalRequired"],
                "obtained": check["approvalObtained"],
                "basis": check["approvalBasis"],
            },
            "validValuesPreserved": True,
            "policy": STRATEGY_OPTIONS[0]["description"],
        }
    report["previewOnly"] = True
    can_apply = not check["blockingIssues"] and (
        not check["approvalRequired"] or check["approvalObtained"]
    ) and valid_values_preserved
    report["canApply"] = bool(can_apply)
    report["blockingIssues"] = list(dict.fromkeys(check["blockingIssues"]))
    report["warnings"] = list(check["warnings"])
    report["summary"] = {
        "totalRecords": before["totalRecords"],
        "originalMissing": before["totalMissingValues"],
        "originalEmptyCells": before["originalEmptyCells"],
        "normalisedMarkers": standardisation.get("cellsStandardised", before["normalisedMarkers"]),
        "afterNormalisationMissing": after_normalisation["totalMissingValues"],
        "imputedCells": sum(int(item.get("imputedCount", 0)) for item in operations),
        "deletedMissing": sum(int(item.get("deletedMissing", 0)) for item in operations),
        "deletedRows": rows_removed,
        "deletedColumns": columns_removed,
        "remainingMissing": after["totalMissingValues"],
        "affectedRows": rows_removed or before["rowsWithMissing"],
        "affectedColumns": affected_columns,
        "indicatorColumns": indicator_columns,
        "approvalRequired": bool(check["approvalRequired"]),
        "approvalObtained": bool(check["approvalObtained"]),
        "canApply": bool(can_apply),
    }
    return report
