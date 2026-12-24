from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from app.models.enums import FileFormat

# Only explicit absence markers are treated as missing. Words such as "Unknown" or
# "Not recorded" can be meaningful clinical categories, so they are never coerced here.
MISSING_TOKENS = {"", "?", "na", "n/a", "n.a.", "null", "none", "nan", "<na>"}
ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$")
YEAR_FIRST_DATE_PATTERN = re.compile(r"^\d{4}/\d{1,2}/\d{1,2}$")
AMBIGUOUS_DATE_PATTERN = re.compile(r"^\d{1,2}[/-]\d{1,2}[/-]\d{2,4}$")
BOOLEAN_TOKENS = {"true", "false", "yes", "no", "y", "n"}


@dataclass
class ColumnProfile:
    name: str
    inferred_type: str
    missing: int
    missing_pct: float
    unique_sample: int
    sample_values: list[str]
    ambiguous_dates: int = 0


@dataclass
class SheetProfile:
    name: str
    row_count: int
    column_count: int
    columns: list[str] = field(default_factory=list)


@dataclass
class ExtractionProfile:
    sheet_name: str
    row_count: int
    column_count: int
    missing_cells: int
    missing_pct: float
    duplicate_rows: int
    duplicate_pct: float
    columns: list[ColumnProfile]
    preview_rows: list[dict[str, Any]]
    dtypes: dict[str, str]
    issues: list[dict[str, Any]] = field(default_factory=list)
    duplicate_columns: list[str] = field(default_factory=list)
    empty_columns: list[str] = field(default_factory=list)
    ambiguous_date_columns: list[str] = field(default_factory=list)
    source_filename: str = ""
    source_format: str = ""
    sheets: list[SheetProfile] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class ExtractResult:
    dataframe: pd.DataFrame
    profile: ExtractionProfile


def is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in MISSING_TOKENS
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def json_value(value: Any, *, missing_fn=is_missing) -> Any:
    if missing_fn(value):
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


_TYPE_SAMPLE_LIMIT = 5000


def missing_mask(series: pd.Series) -> pd.Series:
    """Vectorised equivalent of is_missing for profiling."""
    native = series.isna()
    is_string = series.map(lambda value: isinstance(value, str))
    text = series.where(is_string, "").astype(str)
    stripped = text.str.strip()
    marker = stripped.str.lower().isin(MISSING_TOKENS - {""}) | (stripped == "")
    return (native | (is_string & marker)).astype(bool)


def _present_values(series: pd.Series, *, missing_fn=is_missing) -> list[str]:
    # Materialise present values once using a vectorised mask for the default
    # predicate, and sample large columns deterministically for type heuristics.
    if missing_fn is is_missing:
        present = series.loc[~missing_mask(series)]
    else:
        present = series.loc[[not missing_fn(value) for value in series]]
    if len(present) > _TYPE_SAMPLE_LIMIT:
        step = max(1, len(present) // _TYPE_SAMPLE_LIMIT)
        present = present.iloc[::step]
    return [str(value).strip() for value in present]


def _date_counts(present: Sequence[str]) -> tuple[int, int]:
    unambiguous = sum(
        1
        for value in present
        if ISO_DATE_PATTERN.fullmatch(value) or YEAR_FIRST_DATE_PATTERN.fullmatch(value)
    )
    ambiguous = sum(
        1
        for value in present
        if AMBIGUOUS_DATE_PATTERN.fullmatch(value)
        and not (ISO_DATE_PATTERN.fullmatch(value) or YEAR_FIRST_DATE_PATTERN.fullmatch(value))
    )
    return unambiguous, ambiguous


def date_value_counts(series: pd.Series, *, missing_fn=is_missing) -> tuple[int, int]:
    return _date_counts(_present_values(series, missing_fn=missing_fn))


def date_value_counts_from_present(present: Sequence[str]) -> tuple[int, int]:
    return _date_counts(present)


def infer_type_from_present(present: Sequence[str]) -> tuple[str, int, int]:
    """Infer a column type and return its date counts from already-clean values."""
    if not present:
        return "Empty", 0, 0
    numeric = sum(1 for value in present if _is_numeric(value))
    booleans = sum(1 for value in present if value.lower() in BOOLEAN_TOKENS)
    unambiguous_dates, ambiguous_dates = _date_counts(present)

    def ratio(count: int) -> float:
        return count / len(present)

    if ratio(booleans) >= 0.95:
        inferred = "Boolean"
    elif ratio(numeric) >= 0.9 and unambiguous_dates == 0:
        inferred = "Numeric"
    elif unambiguous_dates / len(present) >= 0.8:
        inferred = "Date"
    elif ambiguous_dates / len(present) >= 0.8:
        inferred = "Mixed"
    else:
        # A small, stable set of repeated, non-numeric labels is a category, not
        # free text. Require enough rows and repeated values so short free-text
        # columns are never misclassified. Thresholds are relative to the data.
        distinct = len({value.casefold() for value in present})
        category_limit = max(2, min(25, int(len(present) ** 0.5) + 1))
        if (
            len(present) >= 4
            and 1 < distinct < len(present)
            and distinct <= category_limit
            and ambiguous_dates == 0
        ):
            inferred = "Categorical"
        elif ratio(numeric) >= 0.5 or unambiguous_dates / len(present) >= 0.5:
            inferred = "Mixed"
        else:
            inferred = "Text"
    return inferred, unambiguous_dates, ambiguous_dates


def infer_column_type(series: pd.Series, *, missing_fn=is_missing) -> str:
    inferred, _, _ = infer_type_from_present(_present_values(series, missing_fn=missing_fn))
    return inferred


def _is_numeric(value: str) -> bool:
    try:
        float(value.replace(",", ""))
    except ValueError:
        return False
    return True


def _read_csv(path: Path) -> tuple[pd.DataFrame, str, list[str], list[SheetProfile]]:
    try:
        text = path.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("CSV file must be UTF-8 encoded; the file could not be decoded") from error
    try:
        header = next(csv.reader(io.StringIO(text)))
    except StopIteration as error:
        raise ValueError("CSV file is empty") from error
    counts = Counter(name.strip() for name in header)
    duplicates = sorted(name for name, count in counts.items() if count > 1 and name)
    if duplicates:
        raise ValueError(f"Duplicate CSV column names are not supported: {', '.join(duplicates)}")
    try:
        frame = pd.read_csv(
            io.StringIO(text),
            dtype=str,
            keep_default_na=False,
            skip_blank_lines=True,
            on_bad_lines="error",
        )
    except pd.errors.ParserError as error:
        raise ValueError(f"Malformed CSV file: {error}") from error
    return (
        frame,
        "CSV data",
        duplicates,
        [
            SheetProfile(
                name="CSV data",
                row_count=len(frame),
                column_count=len(frame.columns),
                columns=list(frame.columns),
            )
        ],
    )


def _read_xlsx(
    path: Path, *, drop_empty_columns: bool = False
) -> tuple[pd.DataFrame, str, list[str], list[SheetProfile]]:
    workbook = pd.ExcelFile(path, engine="openpyxl")
    frames: list[pd.DataFrame] = []
    sheets: list[SheetProfile] = []
    duplicates: list[str] = []
    primary_sheet = str(workbook.sheet_names[0]) if workbook.sheet_names else "Sheet1"
    for index, name in enumerate(workbook.sheet_names):
        sheet_name = str(name)
        try:
            header = pd.read_excel(
                workbook,
                sheet_name=sheet_name,
                header=None,
                nrows=1,
                dtype=object,
                engine="openpyxl",
            )
        except ValueError as error:
            raise ValueError(f"Worksheet '{sheet_name}' could not be read: {error}") from error
        if header.empty:
            sheets.append(SheetProfile(name=sheet_name, row_count=0, column_count=0))
            continue
        counts = Counter(str(value).strip() for value in header.iloc[0] if str(value).strip())
        sheet_duplicates = sorted(name for name, count in counts.items() if count > 1)
        duplicates.extend(sheet_duplicates)
        if sheet_duplicates:
            raise ValueError(
                f"Duplicate column names in worksheet '{sheet_name}' are not supported: {', '.join(sheet_duplicates)}"
            )
        frame = pd.read_excel(workbook, sheet_name=sheet_name, dtype=object, engine="openpyxl")
        if drop_empty_columns:
            frame = frame.dropna(axis=1, how="all")
        if len(frame) == 0:
            sheets.append(SheetProfile(name=sheet_name, row_count=0, column_count=0))
            continue
        if index == 0:
            primary_sheet = sheet_name
        sheets.append(
            SheetProfile(
                name=sheet_name,
                row_count=len(frame),
                column_count=len(frame.columns),
                columns=[str(column) for column in frame.columns],
            )
        )
        frames.append(frame)
    workbook.close()
    if not frames:
        raise ValueError("Workbook does not contain any data rows")
    combined = pd.concat(frames, ignore_index=True, sort=False)
    return combined, primary_sheet, sorted(set(duplicates)), sheets


def _read_json(path: Path) -> tuple[pd.DataFrame, str, list[str], list[SheetProfile]]:
    with path.open("r", encoding="utf-8-sig") as handle:
        payload = json.load(handle)
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        records = next((value for value in payload.values() if isinstance(value, list)), [payload])
    else:
        raise ValueError("JSON file must contain a record list")
    frame = pd.DataFrame.from_records(records)
    return (
        frame,
        "JSON records",
        [],
        [
            SheetProfile(
                name="JSON records",
                row_count=len(frame),
                column_count=len(frame.columns),
                columns=list(frame.columns),
            )
        ],
    )


def build_profile(
    frame: pd.DataFrame,
    sheet_name: str,
    *,
    duplicate_columns: list[str] | None = None,
    source_filename: str = "",
    source_format: str = "",
    sheets: list[SheetProfile] | None = None,
    missing_fn=is_missing,
) -> ExtractionProfile:
    if len(frame) == 0:
        raise ValueError("Dataset does not contain any data rows")
    if frame.shape[1] == 0:
        raise ValueError("Dataset does not contain any usable columns")

    duplicate_columns = duplicate_columns or []
    issues: list[dict[str, Any]] = []
    empty_columns: list[str] = []
    ambiguous_date_columns: list[str] = []
    columns: list[ColumnProfile] = []
    missing_cells = 0

    for column in frame.columns:
        series = frame[column]
        missing_mask = series.map(missing_fn)
        missing = int(missing_mask.sum())
        present = series[~missing_mask]
        present_values = _present_values(present, missing_fn=lambda _: False)
        missing_cells += missing
        name = str(column)
        if missing == len(frame):
            empty_columns.append(name)
            columns.append(
                ColumnProfile(
                    name=name,
                    inferred_type="Empty",
                    missing=missing,
                    missing_pct=100.0,
                    unique_sample=0,
                    sample_values=[],
                )
            )
            continue
        inferred_type, unambiguous_dates, ambiguous_dates = infer_type_from_present(present_values)
        if ambiguous_dates:
            ambiguous_date_columns.append(name)
            issues.append(
                {
                    "code": "ambiguous_date",
                    "severity": "warning",
                    "field": name,
                    "message": (
                        f"{ambiguous_dates} value(s) use an ambiguous day/month order and were not parsed. "
                        "Supply an explicit date convention during mapping review."
                    ),
                }
            )
        if inferred_type == "Mixed":
            issues.append(
                {
                    "code": "inconsistent_type",
                    "severity": "warning",
                    "field": name,
                    "message": "Values are not consistently typed; the column requires manual review.",
                }
            )
        samples: list[str] = []
        for value in present.head(20):
            text = str(json_value(value, missing_fn=missing_fn))
            if text not in samples:
                samples.append(text[:80])
            if len(samples) == 3:
                break
        columns.append(
            ColumnProfile(
                name=name,
                inferred_type=inferred_type,
                missing=missing,
                missing_pct=round((missing / len(frame)) * 100, 2),
                unique_sample=int(present.astype(str).nunique()),
                sample_values=samples,
                ambiguous_dates=ambiguous_dates,
            )
        )

    for name in empty_columns:
        issues.append(
            {
                "code": "empty_column",
                "severity": "warning",
                "field": name,
                "message": "The column contains no usable values and was excluded from mapping suggestions.",
            }
        )

    total_cells = len(frame) * len(frame.columns)
    duplicate_rows = int(frame.duplicated().sum())
    preview_rows = [
        {str(column): json_value(value, missing_fn=missing_fn) for column, value in row.items()}
        for row in frame.head(5).to_dict(orient="records")
    ]
    return ExtractionProfile(
        sheet_name=sheet_name,
        row_count=len(frame),
        column_count=len(frame.columns),
        missing_cells=missing_cells,
        missing_pct=round((missing_cells / total_cells) * 100, 2),
        duplicate_rows=duplicate_rows,
        duplicate_pct=round((duplicate_rows / len(frame)) * 100, 2),
        columns=columns,
        preview_rows=preview_rows,
        dtypes={str(column): str(dtype) for column, dtype in frame.dtypes.items()},
        issues=issues,
        duplicate_columns=duplicate_columns,
        empty_columns=empty_columns,
        ambiguous_date_columns=ambiguous_date_columns,
        source_filename=source_filename,
        source_format=source_format,
        sheets=sheets or [],
    )


def read_raw_frame(path: str | Path, file_format: FileFormat) -> pd.DataFrame:
    """Read the raw file into a DataFrame without computing a full ETL profile."""
    source = Path(path)
    if file_format == FileFormat.CSV:
        return _read_csv(source)[0]
    if file_format == FileFormat.XLSX:
        return _read_xlsx(source)[0]
    if file_format == FileFormat.JSON:
        return _read_json(source)[0]
    raise ValueError(f"Unsupported file format: {file_format}")


def extract_dataset(
    path: str | Path,
    file_format: FileFormat,
    *,
    drop_empty_columns: bool = False,
) -> ExtractResult:
    source = Path(path)
    if file_format == FileFormat.CSV:
        frame, sheet_name, duplicates, sheets = _read_csv(source)
    elif file_format == FileFormat.XLSX:
        frame, sheet_name, duplicates, sheets = _read_xlsx(
            source, drop_empty_columns=drop_empty_columns
        )
    elif file_format == FileFormat.JSON:
        frame, sheet_name, duplicates, sheets = _read_json(source)
    else:
        raise ValueError(f"Unsupported file format: {file_format}")
    format_name = getattr(file_format, "value", str(file_format)).upper()
    return ExtractResult(
        dataframe=frame,
        profile=build_profile(
            frame,
            sheet_name,
            duplicate_columns=duplicates,
            source_filename=source.name,
            source_format=format_name,
            sheets=sheets,
        ),
    )
