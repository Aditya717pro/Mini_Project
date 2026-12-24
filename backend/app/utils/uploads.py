from __future__ import annotations

import csv
import io
import json
import zipfile
from collections import Counter
from pathlib import Path

from app.models.enums import FileFormat

SUPPORTED_EXTENSIONS = {".csv": FileFormat.CSV, ".xlsx": FileFormat.XLSX, ".json": FileFormat.JSON}
MAX_HEADER_ROWS = 20


def extension_of(filename: str) -> str:
    return Path(filename).suffix.lower()


def format_for_extension(filename: str) -> FileFormat:
    extension = extension_of(filename)
    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError("Only CSV, XLSX and JSON files are supported")
    return SUPPORTED_EXTENSIONS[extension]


def _decode_text(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("File is not valid UTF-8 text") from error


def _validate_csv(content: bytes) -> None:
    text = _decode_text(content)
    if "\x00" in text:
        raise ValueError("CSV content contains binary data")
    try:
        rows = list(csv.reader(io.StringIO(text), strict=True))
    except csv.Error as error:
        raise ValueError("CSV is malformed") from error
    rows = [row for row in rows[:MAX_HEADER_ROWS] if any(cell.strip() for cell in row)]
    if len(rows) < 2:
        raise ValueError("CSV must contain a header row and at least one data row")
    if not any(cell.strip() for cell in rows[0]):
        raise ValueError("CSV header row is empty")
    counts = Counter(name.strip() for name in rows[0])
    duplicates = sorted(name for name, count in counts.items() if count > 1 and name)
    if duplicates:
        raise ValueError(f"Duplicate CSV column names are not supported: {', '.join(duplicates)}")
    expected = len(rows[0])
    for index, row in enumerate(rows[1:], start=2):
        if len(row) != expected:
            raise ValueError(f"Malformed CSV file: row {index} has {len(row)} columns; expected {expected}")


def _json_records(content: bytes) -> list[dict]:
    try:
        payload = json.loads(_decode_text(content))
    except json.JSONDecodeError as error:
        raise ValueError("JSON could not be parsed") from error
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        records = next((value for value in payload.values() if isinstance(value, list)), [payload])
    else:
        raise ValueError("JSON must contain records")
    if not records or not all(isinstance(record, dict) for record in records):
        raise ValueError("JSON must contain a non-empty array of objects")
    return records


def _validate_xlsx(content: bytes) -> None:
    if not content.startswith(b"PK\x03\x04"):
        raise ValueError("XLSX content is missing a ZIP signature")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if "xl/workbook.xml" not in archive.namelist():
                raise ValueError("XLSX workbook structure is invalid")
    except zipfile.BadZipFile as error:
        raise ValueError("XLSX workbook is not a valid ZIP archive") from error


def validate_upload(filename: str, content: bytes, max_bytes: int) -> FileFormat:
    declared = format_for_extension(filename)
    if not content:
        raise ValueError("File is empty")
    if len(content) > max_bytes:
        raise ValueError(f"File exceeds the {max_bytes // (1024 * 1024)} MB upload limit")

    if declared == FileFormat.CSV:
        _validate_csv(content)
    elif declared == FileFormat.JSON:
        _json_records(content)
    else:
        _validate_xlsx(content)
    return declared


def validate_upload_path(filename: str, path: Path, max_bytes: int) -> FileFormat:
    """Validate a staged upload without loading large files fully into memory."""
    declared = format_for_extension(filename)
    size = path.stat().st_size
    if size <= 0:
        raise ValueError("File is empty")
    if size > max_bytes:
        raise ValueError(f"File exceeds the {max_bytes // (1024 * 1024)} MB upload limit")

    if declared == FileFormat.CSV:
        with path.open("rb") as handle:
            sample = handle.read(256 * 1024)
        try:
            text = sample.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("File is not valid UTF-8 text") from error
        newline = text.rfind("\n")
        if newline >= 0:
            text = text[: newline + 1]
        if "\x00" in text:
            raise ValueError("CSV content contains binary data")
        reader = csv.reader(io.StringIO(text), strict=True)
        rows: list[list[str]] = []
        try:
            for row in reader:
                if any(cell.strip() for cell in row):
                    rows.append(row)
                if len(rows) > MAX_HEADER_ROWS:
                    break
        except csv.Error as error:
            raise ValueError("CSV is malformed") from error
        if len(rows) < 2:
            raise ValueError("CSV must contain a header row and at least one data row")
        if not any(cell.strip() for cell in rows[0]):
            raise ValueError("CSV header row is empty")
        counts = Counter(name.strip() for name in rows[0])
        duplicates = sorted(name for name, count in counts.items() if count > 1 and name)
        if duplicates:
            raise ValueError(f"Duplicate CSV column names are not supported: {', '.join(duplicates)}")
        expected = len(rows[0])
        for index, row in enumerate(rows[1:], start=2):
            if len(row) != expected:
                raise ValueError(f"Malformed CSV file: row {index} has {len(row)} columns; expected {expected}")
    elif declared == FileFormat.JSON:
        with path.open("rb") as handle:
            _json_records(handle.read())
    else:
        with path.open("rb") as handle:
            signature = handle.read(4)
        if not signature.startswith(b"PK\x03\x04"):
            raise ValueError("XLSX content is missing a ZIP signature")
        try:
            with zipfile.ZipFile(path) as archive:
                if "xl/workbook.xml" not in archive.namelist():
                    raise ValueError("XLSX workbook structure is invalid")
        except zipfile.BadZipFile as error:
            raise ValueError("XLSX workbook is not a valid ZIP archive") from error
    return declared
