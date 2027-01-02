from __future__ import annotations

import codecs
import csv
import hashlib
import io
import json
import re
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import HTTPException, Request, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.dataset import Dataset, DatasetVersion
from app.models.enums import DatasetStatus, UserRole
from app.models.user import User
from app.services.audit_service import log_audit
from app.services.dataset_service import can_view_dataset, current_version, get_dataset
from app.services.storage_service import StorageService
from app.synthmed.models import SynthMedGeneratedDataset, SynthMedSourceDataset
from app.synthmed.schemas import (
    SynthMedDownloadsResponse,
    SynthMedGeneratedDatasetResponse,
    SynthMedSourceDatasetResponse,
)
from app.synthmed.services.dataset_service import read_source_dataframe
from app.synthmed.services.storage_service import SynthMedStorageService

ALLOWED_EXTENSIONS = {".csv": "CSV", ".xlsx": "XLSX", ".json": "JSON"}
CONTENT_TYPES_BY_FORMAT = {
    "CSV": "text/csv",
    "XLSX": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "JSON": "application/json",
}
UUID_PATTERN = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

ALLOWED_MIME_TYPES = {
    ".csv": {
        "text/csv",
        "application/vnd.ms-excel",
        "text/plain",
        "application/csv",
        "application/octet-stream",
    },
    ".xlsx": {
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-excel",
        "application/octet-stream",
    },
    ".json": {"application/json", "text/json", "text/plain", "application/octet-stream"},
}


def _iso(value) -> str:
    return value.isoformat() if value else ""


def _checksum(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _validate_dataset_id(dataset_id: str) -> str:
    if not UUID_PATTERN.fullmatch(dataset_id or ""):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.")
    try:
        return str(UUID(dataset_id))
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found.") from error



def _normalize_mime(content_type: str | None) -> str:
    if not content_type:
        return ""
    return content_type.split(";")[0].strip().lower()


def _validate_extension(filename: str) -> tuple[str, str]:
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unsupported file format. Upload a CSV, XLSX, or JSON file.",
        )
    return ext, ALLOWED_EXTENSIONS[ext]


def _validate_mime(ext: str, content_type: str | None) -> str:
    mime = _normalize_mime(content_type)
    if mime and mime not in ALLOWED_MIME_TYPES[ext]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unsupported MIME type '{mime}' for {ALLOWED_EXTENSIONS[ext]} files.",
        )
    return mime


def _invalid_detail(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=message)


def _csv_stats_lines(lines: Iterable[str]) -> tuple[int, int]:
    try:
        rows = [row for row in csv.reader(lines, strict=True) if any(cell.strip() for cell in row)]
    except (UnicodeDecodeError, csv.Error) as error:
        raise _invalid_detail("CSV file content is malformed or not valid UTF-8 text.") from error
    if len(rows) < 2:
        raise _invalid_detail("CSV must contain a header row and at least one data row.")
    header = rows[0]
    names = [cell.strip() for cell in header]
    if not any(names):
        raise _invalid_detail("CSV header row is empty.")
    if any("\x00" in cell for cell in header):
        raise _invalid_detail("CSV content contains binary data.")
    if any(not name for name in names):
        raise _invalid_detail("CSV contains a blank column name. Name every column before uploading.")
    counts = Counter(names)
    duplicates = sorted(name for name, count in counts.items() if count > 1)
    if duplicates:
        raise _invalid_detail(
            f"Duplicate CSV column names are not supported: {', '.join(duplicates[:5])}."
        )
    expected = len(header)
    for index, row in enumerate(rows[1:], start=2):
        if len(row) != expected:
            raise _invalid_detail(
                f"Malformed CSV file: row {index} has {len(row)} columns; expected {expected}."
            )
    return len(rows) - 1, expected


def _csv_file_lines(path: Path) -> Iterator[str]:
    decoder = codecs.getincrementaldecoder("utf-8-sig")()
    with path.open("rb") as handle:
        for raw_line in handle:
            if b"\x00" in raw_line:
                raise _invalid_detail("CSV content contains binary data.")
            yield decoder.decode(raw_line)
        tail = decoder.decode(b"", final=True)
        if tail:
            yield tail


def _csv_stats(content: bytes) -> tuple[int, int]:
    if b"\x00" in content:
        raise _invalid_detail("CSV content contains binary data.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise _invalid_detail("CSV file is not valid UTF-8 text.") from error
    return _csv_stats_lines(io.StringIO(text))


def _csv_stats_from_path(path: Path) -> tuple[int, int]:
    return _csv_stats_lines(_csv_file_lines(path))


def _json_stats(content: bytes) -> tuple[int, int]:
    try:
        payload = json.loads(content.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise _invalid_detail("JSON file content is invalid.") from error
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        records = next((value for value in payload.values() if isinstance(value, list)), [payload])
    else:
        records = []
    if not records or not all(isinstance(record, dict) for record in records):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="JSON must contain a non-empty array of objects.",
        )
    columns = len({key for record in records for key in record.keys()})
    return len(records), columns


def _json_stats_from_path(path: Path) -> tuple[int, int]:
    with path.open("rb") as handle:
        raw = handle.read()
    return _json_stats(raw)


def _xlsx_stats_target(target: Path | io.BytesIO) -> tuple[int, int]:
    if isinstance(target, io.BytesIO):
        signature = target.getvalue()[:4]
        target.seek(0)
    else:
        with target.open("rb") as handle:
            signature = handle.read(4)
    if signature != b"PK\x03\x04":
        raise _invalid_detail("XLSX file content is invalid.")
    try:
        import openpyxl

        with zipfile.ZipFile(target) as archive:
            if "xl/workbook.xml" not in archive.namelist():
                raise ValueError("missing workbook")
        workbook = openpyxl.load_workbook(target, read_only=True, data_only=True)
        try:
            if not workbook.worksheets:
                raise ValueError("missing worksheet")
            rows = workbook.worksheets[0].iter_rows(values_only=True)
            header = next(rows, None)
            if header is None:
                raise _invalid_detail("XLSX must contain a header row and at least one data row.")
            names = [str(cell).strip() if cell is not None else "" for cell in header]
            if any("\x00" in name for name in names):
                raise _invalid_detail("XLSX content contains binary data.")
            if not any(names):
                raise _invalid_detail("XLSX header row is empty.")
            if any(not name for name in names):
                raise _invalid_detail(
                    "XLSX contains a blank column name. Name every column before uploading."
                )
            counts = Counter(names)
            duplicates = sorted(name for name, count in counts.items() if count > 1)
            if duplicates:
                raise _invalid_detail(
                    f"Duplicate XLSX column names are not supported: {', '.join(duplicates[:5])}."
                )
            data_rows = sum(
                1 for row in rows if any(cell is not None and str(cell).strip() for cell in row)
            )
            if data_rows == 0:
                raise _invalid_detail("XLSX must contain at least one data row.")
            return data_rows, len(names)
        finally:
            workbook.close()
    except HTTPException:
        raise
    except Exception as error:
        raise _invalid_detail("XLSX file content is invalid.") from error


def _xlsx_stats(content: bytes) -> tuple[int, int]:
    return _xlsx_stats_target(io.BytesIO(content))


def _xlsx_stats_from_path(path: Path) -> tuple[int, int]:
    return _xlsx_stats_target(path)


def _validate_and_profile(file_format: str, content: bytes) -> tuple[int, int]:
    if file_format == "CSV":
        return _csv_stats(content)
    if file_format == "JSON":
        return _json_stats(content)
    return _xlsx_stats(content)


def _validate_and_profile_path(file_format: str, path: Path) -> tuple[int, int]:
    """Strictly validate a staged file and return the shape pandas will read.

    Using ``read_source_dataframe`` here guarantees the row/column counts match
    the source identity check performed before generation starts.
    """
    if file_format == "CSV":
        parsed_rows, parsed_columns = _csv_stats_from_path(path)
    elif file_format == "JSON":
        parsed_rows, parsed_columns = _json_stats_from_path(path)
    elif file_format == "XLSX":
        parsed_rows, parsed_columns = _xlsx_stats_from_path(path)
    else:
        raise _invalid_detail("Unsupported file format.")

    frame = read_source_dataframe(path, file_format)
    rows, columns = int(len(frame)), int(len(frame.columns))
    if file_format == "CSV" and (rows, columns) != (parsed_rows, parsed_columns):
        raise _invalid_detail("CSV row or column layout could not be validated consistently.")
    if parsed_rows < 1 or parsed_columns < 1 or rows < 1 or columns < 1:
        raise _invalid_detail("The uploaded file must contain a header row and at least one data row.")
    return rows, columns


def to_source_response(dataset: SynthMedSourceDataset) -> SynthMedSourceDatasetResponse:
    return SynthMedSourceDatasetResponse(
        id=dataset.id,
        datasetName=dataset.dataset_name,
        description=dataset.description or "",
        originalFilename=dataset.original_filename,
        fileFormat=dataset.file_format,
        fileSizeBytes=dataset.file_size_bytes,
        uploadDate=_iso(dataset.created_at),
        uploadedBy=dataset.owner.full_name if dataset.owner else "Unknown",
        uploadStatus=dataset.upload_status,
        checksumSha256=dataset.checksum_sha256,
        rowCount=dataset.row_count,
        columnCount=dataset.column_count,
    )


def generated_registration_map(db: Session, generated_ids: list[str]) -> dict[str, dict[str, str]]:
    if not generated_ids:
        return {}
    rows = db.scalars(
        select(Dataset).where(Dataset.source_generated_dataset_id.in_(generated_ids))
    ).unique()
    result: dict[str, dict[str, str]] = {}
    for row in rows:
        if not row.source_generated_dataset_id:
            continue
        if row.status == DatasetStatus.AVAILABLE:
            registration_status = "Registered in Repository"
        elif row.status in {
            DatasetStatus.PROCESSING,
            DatasetStatus.PENDING_REVIEW,
            DatasetStatus.CHANGES_REQUESTED,
        }:
            registration_status = "In Repository ETL"
        else:
            registration_status = "Repository record pending"
        result[str(row.source_generated_dataset_id)] = {
            "repositoryRegistrationStatus": registration_status,
            "repositoryDatasetId": str(row.id),
            "repositoryDatasetTitle": row.title,
        }
    return result


def to_generated_response(
    dataset: SynthMedGeneratedDataset,
    registration: dict[str, str] | None = None,
) -> SynthMedGeneratedDatasetResponse:
    status_fields: dict[str, str] = {
        "repositoryRegistrationStatus": "Not registered",
    }
    if registration:
        status_fields.update(registration)
    return SynthMedGeneratedDatasetResponse(
        id=dataset.id,
        sourceDatasetId=dataset.source_dataset_id,
        datasetName=dataset.dataset_name,
        sourceDatasetName=dataset.source_dataset_name,

        generationMethod=dataset.generation_method,
        generationMode=dataset.generation_mode,
        selectedModel=dataset.selected_model,
        recordCount=dataset.record_count,

        columnCount=dataset.column_count,
        generationDate=_iso(dataset.created_at),
        fileFormat=dataset.file_format,
        fileSizeBytes=dataset.file_size_bytes,
        fileName=Path(dataset.stored_path).name if dataset.stored_path else "",
        status=dataset.status,
        **status_fields,
    )



def _display_filename(filename: str) -> str:
    name = str(filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if not name or name in {".", ".."} or any(ord(char) < 32 for char in name):
        raise _invalid_detail("Invalid uploaded filename.")
    return name


def create_source_upload(
    db: Session,
    *,
    settings: Settings,
    user: User,
    upload: UploadFile,
    dataset_name: str,
    description: str,
    request: Request | None = None,
) -> SynthMedSourceDataset:
    filename = _display_filename(getattr(upload, "filename", None) or "upload")

    ext, file_format = _validate_extension(filename)
    mime = _validate_mime(ext, getattr(upload, "content_type", None))

    declared_size = getattr(upload, "size", None)
    if isinstance(declared_size, int) and declared_size > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds the {settings.max_upload_bytes // (1024 * 1024)} MB upload limit.",
        )

    dataset_id = str(uuid4())
    storage = SynthMedStorageService(settings)
    relative_path = ""

    def chunks() -> Iterator[bytes]:
        upload.file.seek(0)
        while True:
            chunk = upload.file.read(1024 * 1024)
            if not chunk:
                break
            yield chunk

    try:
        staged, relative_path, checksum, size = storage.save_source_from_stream(
            dataset_id, filename, chunks(), max_bytes=settings.max_upload_bytes
        )
        row_count, column_count = _validate_and_profile_path(file_format, staged)

        dataset = SynthMedSourceDataset(
            id=dataset_id,
            owner_id=user.id,
            dataset_name=dataset_name.strip() or Path(filename).stem,
            description=(description or "").strip(),
            original_filename=filename,
            stored_path=relative_path,
            file_format=file_format,
            file_size_bytes=size,
            checksum_sha256=checksum,
            row_count=row_count,
            column_count=column_count,
            upload_status="Uploaded",
            content_type=mime,
        )
        db.add(dataset)
        db.flush()
        from app.synthmed.services import versioning_service

        versioning_service.create_dataset_version(
            db,
            user=user,
            settings=settings,
            kind="source",
            source=dataset,
            metadata={"origin": "upload"},
            request=request,
        )
        log_audit(
            db,
            action="synthmed.source_uploaded",
            resource_type="synthmed_source_dataset",
            resource_id=dataset.id,
            actor_id=user.id,
            details={
                "filename": dataset.original_filename,
                "format": dataset.file_format,
                "size_bytes": dataset.file_size_bytes,
                "checksum": dataset.checksum_sha256,
            },
            request=request,
        )
        db.commit()
        db.refresh(dataset)
        return dataset

    except Exception:
        db.rollback()
        try:
            storage.remove_source(relative_path)
        except Exception:
            pass
        raise



def create_source_from_repository(
    db: Session,
    *,
    settings: Settings,
    user: User,
    dataset_id: str,
    version_id: str | None = None,
    request: Request | None = None,
) -> SynthMedSourceDataset:
    dataset = get_dataset(db, dataset_id)
    is_owner = dataset.owner_id == user.id
    is_admin = user.role == UserRole.ADMINISTRATOR
    if not can_view_dataset(dataset, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot use this repository dataset.")
    if not (is_owner or is_admin or dataset.status == DatasetStatus.AVAILABLE):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot use this repository dataset.")

    version: DatasetVersion | None = None
    if version_id:
        if not UUID_PATTERN.fullmatch(version_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset version not found.")
        version = db.scalar(
            select(DatasetVersion).where(
                DatasetVersion.id == version_id,
                DatasetVersion.dataset_id == dataset.id,
            )
        )
        if version is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset version not found.")

    if version is None:
        version = current_version(dataset)
        if version is None or not version.processed_file_path:
            version = next(
                (
                    item
                    for item in sorted(dataset.versions, key=lambda value: value.version_number, reverse=True)
                    if item.processed_file_path
                ),
                None,
            )
        if version is None and dataset.status not in {DatasetStatus.AVAILABLE, DatasetStatus.PENDING_REVIEW}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Repository dataset must complete ETL before it can be used as a SynthMed source.",
            )
    if version is not None and not version.processed_file_path:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Selected repository version has no processed medical-only output. Complete ETL first.",
        )

    file_format = "CSV" if version is not None else getattr(dataset.format, "value", str(dataset.format)).upper()
    if file_format not in CONTENT_TYPES_BY_FORMAT:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Repository dataset has an unsupported file format.",
        )

    if version is None:
        reference = dataset.original_path
        storage_kind = "raw"
    else:
        reference = version.processed_file_path
        storage_kind = "processed"

    try:
        path = StorageService(settings).resolve(reference, kind=storage_kind)
    except (ValueError, FileNotFoundError, OSError) as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Repository file not found on disk."
        ) from error
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository file not found on disk.")
    try:
        content = path.read_bytes()
    except OSError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Repository file could not be read."
        ) from error

    if not content:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Repository file is empty.")
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds the {settings.max_upload_bytes // (1024 * 1024)} MB upload limit.",
        )
    checksum = _checksum(content)
    expected_checksum = version.checksum_sha256 if version is not None else dataset.checksum_sha256
    expected_size = version.file_size_bytes if version is not None else dataset.file_size_bytes
    actual_rows, actual_columns = _validate_and_profile(file_format, content)
    filename = dataset.original_filename
    if len(content) != expected_size or checksum != expected_checksum:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Repository file checksum or size mismatch.")

    existing = db.scalar(
        select(SynthMedSourceDataset)
        .where(
            SynthMedSourceDataset.owner_id == user.id,
            SynthMedSourceDataset.checksum_sha256 == checksum,
            SynthMedSourceDataset.original_filename == filename,
            SynthMedSourceDataset.row_count == actual_rows,
            SynthMedSourceDataset.column_count == actual_columns,
        )
        .order_by(SynthMedSourceDataset.created_at.desc())
    )
    if existing is not None:
        return existing

    source_id = str(uuid4())
    storage = SynthMedStorageService(settings)
    relative_path = ""
    try:
        _, relative_path = storage.save_source(source_id, filename, content)
        source = SynthMedSourceDataset(
            id=source_id,
            owner_id=user.id,
            dataset_name=dataset.title,
            description=dataset.description or "",
            original_filename=filename,
            stored_path=relative_path,
            file_format=file_format,
            file_size_bytes=len(content),
            checksum_sha256=checksum,
            row_count=actual_rows,
            column_count=actual_columns,
            upload_status="Uploaded",
            content_type=CONTENT_TYPES_BY_FORMAT[file_format],
        )
        db.add(source)
        db.flush()
        from app.synthmed.services import versioning_service

        versioning_service.create_dataset_version(
            db,
            user=user,
            settings=settings,
            kind="source",
            source=source,
            metadata={
                "origin": "repository",
                "repositoryDatasetId": dataset.id,
                **({"repositoryVersionId": version.id} if version is not None else {}),
            },
            request=request,
        )
        log_audit(
            db,
            action="synthmed.source_created_from_repository",
            resource_type="synthmed_source_dataset",
            resource_id=source.id,
            actor_id=user.id,
            details={
                "repositoryDatasetId": dataset.id,
                **({"repositoryVersionId": version.id} if version is not None else {}),
                "format": file_format,
                "sizeBytes": len(content),
                "checksum": checksum,
            },
            request=request,
        )
        db.commit()
        db.refresh(source)
        return source
    except Exception:
        db.rollback()
        try:
            storage.remove_source(relative_path)
        except Exception:
            pass
        raise


def list_sources(db: Session, *, user: User) -> list[SynthMedSourceDataset]:
    stmt = (
        select(SynthMedSourceDataset)
        .where(SynthMedSourceDataset.owner_id == user.id)
        .order_by(SynthMedSourceDataset.created_at.desc())
    )
    return list(db.scalars(stmt).unique())


def get_source(db: Session, dataset_id: str) -> SynthMedSourceDataset:
    dataset = db.get(SynthMedSourceDataset, _validate_dataset_id(dataset_id))

    if dataset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source dataset not found.")
    return dataset


def ensure_source_access(dataset: SynthMedSourceDataset, user: User) -> None:
    if user.role != UserRole.ADMINISTRATOR and dataset.owner_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot access this source dataset.")


def list_generated(db: Session, *, user: User) -> list[SynthMedGeneratedDataset]:
    stmt = (
        select(SynthMedGeneratedDataset)
        .where(SynthMedGeneratedDataset.owner_id == user.id)
        .where(SynthMedGeneratedDataset.status != "Deleted")
        .order_by(SynthMedGeneratedDataset.created_at.desc())
    )
    return list(db.scalars(stmt).unique())


def get_generated(db: Session, dataset_id: str) -> SynthMedGeneratedDataset:
    dataset = db.get(SynthMedGeneratedDataset, _validate_dataset_id(dataset_id))

    if dataset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Generated dataset not found.")
    return dataset


def ensure_generated_access(dataset: SynthMedGeneratedDataset, user: User) -> None:
    if user.role != UserRole.ADMINISTRATOR and dataset.owner_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot access this generated dataset.")


def downloads_payload(db: Session, *, user: User) -> SynthMedDownloadsResponse:
    generated = list_generated(db, user=user)
    registrations = generated_registration_map(db, [item.id for item in generated])
    return SynthMedDownloadsResponse(
        sources=[to_source_response(item) for item in list_sources(db, user=user)],
        generated=[to_generated_response(item, registrations.get(item.id)) for item in generated],
    )
