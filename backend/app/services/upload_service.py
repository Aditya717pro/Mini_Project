from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.etl.extract import ExtractResult, build_profile, extract_dataset
from app.etl.options import EtlOptions, preservation_summary
from app.etl.transform import suggest_mappings
from app.models.dataset import Dataset, DatasetMetadata, DatasetVersion
from app.models.enums import DatasetStatus, DatasetVisibility, FileFormat, JobStatus
from app.models.etl import ETLJob, ETLJobLog
from app.models.user import User
from app.schemas.dataset import DatasetMetadataInput
from app.services.audit_service import log_audit
from app.services.medical_column_service import filter_medical_columns
from app.services.storage_service import StorageService
from app.utils.uploads import format_for_extension, validate_upload, validate_upload_path


def _checksum(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _checksum_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def create_upload(
    db: Session,
    *,
    settings: Settings,
    user: User,
    filename: str,
    content: bytes | None = None,
    source_path: Path | None = None,
    metadata: DatasetMetadataInput,
    visibility: DatasetVisibility | None = None,
    origin: str = "Original",
    provenance_json: dict | None = None,
    source_generated_dataset_id: str | None = None,
    source_repository_dataset_id: str | None = None,
    generation_job_id: str | None = None,
    generation_model: str | None = None,
    metadata_source: str = "upload",
    request: Request | None = None,
) -> tuple[Dataset, ETLJob]:
    file_format: FileFormat = format_for_extension(filename)
    visibility = visibility or DatasetVisibility(getattr(metadata, "visibility", DatasetVisibility.PRIVATE))
    dataset_id = str(uuid4())
    version_id = str(uuid4())
    job_id = str(uuid4())
    storage = StorageService(settings)
    raw_path: Path | None = None

    try:
        if source_path is not None:
            try:
                validate_upload_path(filename, source_path, settings.max_upload_bytes)
            except ValueError as error:
                message = str(error)
                status_code = (
                    status.HTTP_413_CONTENT_TOO_LARGE
                    if "limit" in message
                    else status.HTTP_422_UNPROCESSABLE_CONTENT
                )
                raise HTTPException(status_code=status_code, detail=message) from error
            raw_path, checksum, file_size = storage.save_raw_from_path(
                dataset_id, "v1.0", filename, source_path
            )
        else:
            if content is None:
                raise ValueError("Either content or source_path must be provided")
            validate_upload(filename, content, settings.max_upload_bytes)
            checksum = _checksum(content)
            file_size = len(content)
            raw_path = storage.save_raw(dataset_id, "v1.0", filename, content)
        raw_relative_path = storage.relative_path(raw_path, kind="raw")
        options = EtlOptions(
            medical_only=bool(getattr(metadata, "medical_only", False)),
            remove_duplicates=bool(getattr(metadata, "remove_duplicates", False)),
            deduplicate_columns=list(getattr(metadata, "deduplicate_columns", []) or []),
            drop_empty_columns=bool(getattr(metadata, "drop_empty_columns", False)),
        )
        extracted: ExtractResult = extract_dataset(
            raw_path, file_format, drop_empty_columns=options.drop_empty_columns
        )
        if options.medical_only:
            medical = filter_medical_columns(extracted.dataframe)
            if len(medical.output_columns) == 0:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="No medical columns were detected. The original file was retained but cannot be processed.",
                )
            profile_frame = medical.frame
            column_selection = medical.summary
            excluded_count = int(medical.summary["columnsExcluded"])
        else:
            profile_frame = extracted.dataframe
            column_selection = preservation_summary(profile_frame, options)
            excluded_count = 0
        profile = build_profile(profile_frame, extracted.profile.sheet_name)
        profile_payload = profile.as_dict()
        profile_payload["medicalFilter"] = column_selection
        profile_payload["columnSelection"] = column_selection
        profile_payload["etlOptions"] = options.as_dict()
        profile_payload["preservation"] = {
            "columnsPreserved": len(profile_frame.columns) == extracted.profile.column_count,
            "rowsPreserved": len(profile_frame) == extracted.profile.row_count,
            "columnsBefore": extracted.profile.column_count,
            "columnsAfter": len(profile_frame.columns),
            "rowsBefore": extracted.profile.row_count,
            "rowsAfter": len(profile_frame),
            "medicalOnly": options.medical_only,
            "deduplicationEnabled": options.remove_duplicates,
        }
        suggestions = suggest_mappings([column.name for column in profile.columns])

        dataset = Dataset(
            id=dataset_id,
            owner_id=user.id,
            title=metadata.title.strip(),
            description=metadata.description.strip(),
            domain=metadata.domain.strip(),
            access_classification=metadata.access,
            status=DatasetStatus.PROCESSING,
            visibility=visibility,
            is_public=visibility == DatasetVisibility.PUBLIC,
            format=file_format,
            original_filename=Path(filename).name,
            original_path=raw_relative_path,
            origin=origin,
            source_generated_dataset_id=source_generated_dataset_id,
            source_repository_dataset_id=source_repository_dataset_id,
            generation_job_id=generation_job_id,
            generation_model=generation_model,
            provenance_json=provenance_json or {},
            checksum_sha256=checksum,
            file_size_bytes=file_size,
            record_count=profile.row_count,
            column_count=profile.column_count,
            current_version_number=1,
            missing_rate=profile.missing_pct,
            duplicate_rate=profile.duplicate_pct,
            research_task=metadata.research_task.strip(),
        )
        version = DatasetVersion(
            id=version_id,
            dataset_id=dataset_id,
            version_number=1,
            version_label="v1.0",
            raw_file_path=raw_relative_path,
            checksum_sha256=checksum,
            file_size_bytes=file_size,
            record_count=profile.row_count,
            column_count=profile.column_count,
            profile_json=profile_payload,
            transformation_log_json={},
            is_current=True,
        )
        record = DatasetMetadata(
            dataset_id=dataset_id,
            keywords=metadata.tags,
            age_range=metadata.age_range.strip(),
            geography=metadata.geography,
            study_design=metadata.study_design.strip(),
            license=metadata.license.strip(),
            ethics_approved=metadata.ethics_approved,
            data_dictionary_available=metadata.data_dictionary_available,
            consent_scope="Declared by contributor" if metadata.ethics_approved else "Not declared",
            intended_tasks=metadata.intended_tasks,
            label_column=metadata.label_column.strip() if metadata.label_column else None,
            additional_json={"source": metadata_source, "checksum_algorithm": "sha256"},
        )
        job = ETLJob(
            id=job_id,
            dataset_id=dataset_id,
            dataset_version_id=version_id,
            initiated_by_id=user.id,
            status=JobStatus.QUEUED,
            current_stage="extract",
            progress=10,
            suggested_mapping_json=suggestions,
            approved_mapping_json={},
            profile_json=profile_payload,
            rows_in=profile.row_count,
            rows_out=0,
            started_at=datetime.now(UTC),
        )
        db.add_all([dataset, version, record, job])
        db.add(
            ETLJobLog(
                job_id=job_id,
                stage="extract",
                level="INFO",
                message=(
                    f"Extracted {profile.row_count} rows and {profile.column_count} columns. "
                    f"SHA-256 {checksum[:16]}... Original file retained at upload time."
                ),
                details_json={"missing_pct": profile.missing_pct, "duplicate_rows": profile.duplicate_rows},
            )
        )
        db.add(
            ETLJobLog(
                job_id=job_id,
                stage="transform",
                level="WARN" if options.medical_only and excluded_count else "INFO",
                message=(
                    "Automatic medical-only filtering was explicitly requested. "
                    f"{excluded_count} non-medical or identifying column(s) were excluded; "
                    "original values and files were not modified."
                    if options.medical_only
                    else (
                        "Automatic majority-based missing-value cleanup is enabled: columns with more than 50% "
                        "valid values are retained and rows with missing/invalid values in those columns are "
                        "removed; columns with 50% or fewer valid values are removed without deleting rows "
                        "for them; when no column exceeds 50% valid values, all columns are kept and rows "
                        "with empty values are removed instead. The original uploaded file is unchanged."
                    )
                ),
                details_json={
                    "suggestions": len(suggestions),
                    "medicalFilter": column_selection,
                    "etlOptions": options.as_dict(),
                },
            )
        )
        log_audit(
            db,
            action="dataset.uploaded",
            resource_type="dataset",
            resource_id=dataset_id,
            actor_id=user.id,
            details={
                "filename": Path(filename).name,
                "format": file_format.value,
                "checksum": checksum,
                "origin": origin,
                "visibility": visibility.value,
                **({"generatedDatasetId": source_generated_dataset_id} if source_generated_dataset_id else {}),
            },
            request=request,
        )
        db.commit()
        db.refresh(dataset)
        db.refresh(job)
        return dataset, job
    except Exception:
        db.rollback()
        if raw_path is not None:
            raw_path.unlink(missing_ok=True)
        raise
