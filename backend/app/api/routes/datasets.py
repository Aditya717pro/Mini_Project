from __future__ import annotations

import shutil
import tempfile
from io import BytesIO
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from app.api.deps import CurrentUser, get_app_settings, require_roles
from app.core.config import Settings
from app.db.session import get_db
from app.etl.extract import extract_dataset, json_value
from app.models.dataset import Dataset
from app.models.enums import AccessClassification, DatasetStatus, DatasetVisibility, FileFormat, UserRole
from app.models.user import User
from app.schemas.dataset import (
    DatasetDecisionInput,
    DatasetDeleteRequest,
    DatasetDeleteResponse,
    DatasetDetailResponse,
    DatasetLineageResponse,
    DatasetMetadataInput,
    DatasetPreviewResponse,
    DatasetSummary,
    DatasetVersionCompareInput,
    DatasetVersionCompareResponse,
    DatasetVersionCreateInput,
    DatasetVersionHistoryResponse,
    DatasetVersionItemResponse,
    DatasetVisibilityInput,
    UploadResponse,
)
from app.services import dataset_version_service
from app.services.audit_service import log_audit
from app.services.dataset_service import (
    approve_dataset as approve_service,
)
from app.services.dataset_service import (
    can_view_dataset,
    current_version,
    get_dataset,
    has_approved_access,
    is_public_only_access,
    list_datasets,
    public_download_available,
    to_detail,
    to_summary,
)
from app.services.dataset_service import (
    delete_dataset as delete_dataset_service,
)
from app.services.dataset_service import (
    reject_dataset as reject_service,
)
from app.services.generated_ingestion_service import ingest_generated_dataset
from app.services.storage_service import StorageService
from app.services.upload_service import create_upload

router = APIRouter(prefix="/datasets", tags=["datasets"])


def _visible(dataset: Dataset, user: User) -> bool:
    return can_view_dataset(dataset, user)


def _can_view_version_metadata(db: Session, dataset: Dataset, user: User) -> bool:
    return _visible(dataset, user) and has_approved_access(db, dataset, user)


@router.get("/", response_model=list[DatasetSummary])
@router.get("", response_model=list[DatasetSummary], include_in_schema=False)
def get_datasets(
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    search: str | None = None,
    domain: str | None = None,
    access: AccessClassification | None = None,
    dataset_status: Annotated[DatasetStatus | None, Query(alias="status")] = None,
    mine: bool = False,
    repository_only: bool = False,
) -> list[DatasetSummary]:
    datasets = list_datasets(
        db,
        user=user,
        search=search,
        domain=domain,
        access=access,
        dataset_status=dataset_status,
        mine=mine,
        repository_only=repository_only,
    )
    return [to_summary(d) for d in datasets if _visible(d, user)]


@router.get("/{dataset_id}", response_model=DatasetDetailResponse)
def get_dataset_detail(
    dataset_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> DatasetDetailResponse:
    dataset = get_dataset(db, dataset_id)
    if not _visible(dataset, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot view this dataset")
    return to_detail(dataset)


@router.get("/{dataset_id}/versions", response_model=DatasetVersionHistoryResponse)
def get_version_history(
    dataset_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> DatasetVersionHistoryResponse:
    dataset = get_dataset(db, dataset_id)
    if not _can_view_version_metadata(db, dataset, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot view this dataset")
    return DatasetVersionHistoryResponse.model_validate(dataset_version_service.get_history(db, settings, dataset))


@router.post(
    "/{dataset_id}/versions",
    response_model=DatasetVersionItemResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_version_snapshot(
    dataset_id: str,
    payload: DatasetVersionCreateInput,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> DatasetVersionItemResponse:
    dataset = get_dataset(db, dataset_id)
    if not _visible(dataset, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot view this dataset")
    version = dataset_version_service.create_snapshot_version(
        db,
        settings=settings,
        dataset=dataset,
        user=user,
        note=payload.note,
        request=request,
    )
    db.commit()
    db.refresh(dataset)
    return DatasetVersionItemResponse.model_validate(
        dataset_version_service.get_version(db, settings, dataset, version.id)
    )


@router.post("/{dataset_id}/versions/compare", response_model=DatasetVersionCompareResponse)
def compare_dataset_versions(
    dataset_id: str,
    payload: DatasetVersionCompareInput,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> DatasetVersionCompareResponse:
    dataset = get_dataset(db, dataset_id)
    if not _can_view_version_metadata(db, dataset, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot view this dataset")
    result = dataset_version_service.compare_versions(
        db,
        settings,
        dataset,
        payload.versionAId,
        payload.versionBId,
    )
    return DatasetVersionCompareResponse.model_validate(result)


@router.get("/{dataset_id}/lineage", response_model=DatasetLineageResponse)
def get_dataset_lineage(
    dataset_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> DatasetLineageResponse:
    dataset = get_dataset(db, dataset_id)
    if not _can_view_version_metadata(db, dataset, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot view this dataset")
    return DatasetLineageResponse.model_validate(dataset_version_service.get_lineage(db, settings, dataset))


@router.get("/{dataset_id}/versions/{version_id}", response_model=DatasetVersionItemResponse)
def get_dataset_version(
    dataset_id: str,
    version_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> DatasetVersionItemResponse:
    dataset = get_dataset(db, dataset_id)
    if not _can_view_version_metadata(db, dataset, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot view this dataset")
    return DatasetVersionItemResponse.model_validate(
        dataset_version_service.get_version(db, settings, dataset, version_id)
    )


@router.get("/{dataset_id}/versions/{version_id}/lineage", response_model=DatasetLineageResponse)
def get_version_lineage(
    dataset_id: str,
    version_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> DatasetLineageResponse:
    dataset = get_dataset(db, dataset_id)
    if not _can_view_version_metadata(db, dataset, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot view this dataset")
    return DatasetLineageResponse.model_validate(
        dataset_version_service.version_for_lineage(db, settings, dataset, version_id)
    )


@router.post(
    "/{dataset_id}/versions/{version_id}/restore",
    response_model=DatasetVersionItemResponse,
    status_code=status.HTTP_201_CREATED,
)
def restore_dataset_version(
    dataset_id: str,
    version_id: str,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> DatasetVersionItemResponse:
    dataset = get_dataset(db, dataset_id)
    if not _visible(dataset, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot view this dataset")
    restored = dataset_version_service.restore_version(
        db,
        settings=settings,
        dataset=dataset,
        version_id=version_id,
        user=user,
        request=request,
    )
    db.commit()
    db.refresh(dataset)
    return DatasetVersionItemResponse.model_validate(
        dataset_version_service.get_version(db, settings, dataset, restored.id)
    )


@router.get("/{dataset_id}/versions/{version_id}/download")
def download_dataset_version(
    dataset_id: str,
    version_id: str,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
):
    dataset = get_dataset(db, dataset_id)
    if not has_approved_access(db, dataset, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to download this dataset. Please request access.",
        )
    version, path, filename, media_type = dataset_version_service.version_download_path(
        db, settings, dataset, version_id
    )
    log_audit(
        db,
        action="dataset.version_downloaded",
        resource_type="dataset_version",
        resource_id=version.id,
        actor_id=user.id,
        details={
            "dataset_id": dataset.id,
            "version_label": version.version_label,
            "checksum_sha256": version.checksum_sha256,
            "maskingApplied": False,
        },
        request=request,
    )
    db.commit()
    content = path.read_bytes()
    media = media_type
    quoted = quote(filename, safe="")
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


@router.post("/{dataset_id}/approve", response_model=DatasetSummary)
def approve_dataset_endpoint(
    dataset_id: str,
    payload: DatasetDecisionInput,
    db: Annotated[Session, Depends(get_db)],
    admin: Annotated[User, Depends(require_roles(UserRole.ADMINISTRATOR))],
) -> DatasetSummary:
    dataset = get_dataset(db, dataset_id)
    approve_service(db, dataset, admin, payload.reason)
    log_audit(
        db,
        action="dataset.approved",
        resource_type="dataset",
        resource_id=dataset.id,
        actor_id=admin.id,
        details={"reason": payload.reason},
    )
    db.commit()
    db.refresh(dataset)
    return to_summary(dataset)


@router.post("/{dataset_id}/reject", response_model=DatasetSummary)
def reject_dataset_endpoint(
    dataset_id: str,
    payload: DatasetDecisionInput,
    db: Annotated[Session, Depends(get_db)],
    admin: Annotated[User, Depends(require_roles(UserRole.ADMINISTRATOR))],
) -> DatasetSummary:
    dataset = get_dataset(db, dataset_id)
    reject_service(db, dataset, admin, payload.reason)
    log_audit(
        db,
        action="dataset.changes_requested",
        resource_type="dataset",
        resource_id=dataset.id,
        actor_id=admin.id,
        details={"reason": payload.reason},
    )
    db.commit()
    db.refresh(dataset)
    return to_summary(dataset)


@router.patch("/{dataset_id}/visibility", response_model=DatasetSummary)
def update_dataset_visibility(
    dataset_id: str,
    payload: DatasetVisibilityInput,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> DatasetSummary:
    dataset = get_dataset(db, dataset_id)
    if dataset.owner_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot change this dataset's visibility")
    target = payload.resolved_visibility()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Provide a valid visibility ('public' or 'private') or isPublic value",
        )
    if target == DatasetVisibility.PUBLIC and dataset.status != DatasetStatus.AVAILABLE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only available datasets can be made public",
        )
    dataset.visibility = target
    dataset.is_public = target == DatasetVisibility.PUBLIC
    log_audit(
        db,
        action="dataset.visibility_changed",
        resource_type="dataset",
        resource_id=dataset.id,
        actor_id=user.id,
        details={"visibility": target.value, "isPublic": dataset.is_public},
        request=request,
    )
    db.commit()
    db.refresh(dataset)
    return to_summary(dataset)




@router.delete("/{dataset_id}", response_model=DatasetDeleteResponse)
def delete_dataset_endpoint(
    dataset_id: str,
    payload: DatasetDeleteRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> DatasetDeleteResponse:
    return delete_dataset_service(
        db,
        dataset_id=dataset_id,
        user=user,
        settings=settings,
        confirmation=payload.confirmation,
        request=request,
    )
@router.get("/{dataset_id}/preview", response_model=DatasetPreviewResponse)
def preview_dataset_endpoint(
    dataset_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> DatasetPreviewResponse:
    dataset = get_dataset(db, dataset_id)
    if not has_approved_access(db, dataset, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to preview this dataset. Please request access.",
        )
    version = current_version(dataset)
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset has no versions")
    public_only = is_public_only_access(db, dataset, user)
    if public_only and not public_download_available(dataset):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Public preview is available only for sanitised processed datasets.",
        )
    processed = bool(version.processed_file_path) or public_only
    file_path = version.processed_file_path if processed else version.raw_file_path
    try:
        path = StorageService(settings).resolve(file_path, kind="processed" if processed else "raw")
    except (ValueError, FileNotFoundError) as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset file not found on disk") from error
    try:
        if processed:
            frame = pd.read_csv(path, dtype=str, keep_default_na=False)
        else:
            file_format = str(getattr(dataset.format, "value", dataset.format)).upper()
            frame = extract_dataset(path, FileFormat(file_format)).dataframe
            frame = frame.astype("string").where(~frame.isna(), None)
    except (ValueError, OSError, pd.errors.ParserError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error
    columns = [str(column) for column in frame.columns]
    rows = [
        {column: json_value(row[column]) for column in columns}
        for _, row in frame.head(limit).iterrows()
    ]
    log = version.transformation_log_json or {}
    quality = log.get("etl_quality_report") or {}
    verification = log.get("verification") or quality.get("loadVerification") or {}
    return DatasetPreviewResponse(
        datasetId=dataset.id,
        versionId=version.id,
        versionLabel=version.version_label,
        kind="Processed" if processed else "Original",
        columns=columns,
        rows=rows,
        totalRows=len(frame),
        totalColumns=len(columns),
        truncated=len(frame) > len(rows),
        etlQualityReport=quality,
        verification=verification,
    )


@router.get("/{dataset_id}/download")
def download_dataset_endpoint(
    dataset_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
    format: Annotated[Literal["csv", "xlsx"], Query()] = "csv",
):
    dataset = get_dataset(db, dataset_id)
    if not has_approved_access(db, dataset, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to download this dataset. Please request access.",
        )
    version = current_version(dataset)
    if not version:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset has no versions")
    public_only = is_public_only_access(db, dataset, user)
    if public_only and not public_download_available(dataset):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Public downloads are available only for sanitised processed datasets.",
        )

    file_path = version.processed_file_path or (None if public_only else version.raw_file_path)
    kind = "processed" if file_path == version.processed_file_path else "raw"
    try:
        path = StorageService(settings).resolve(file_path, kind=kind)
    except (ValueError, FileNotFoundError) as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset file not found on disk") from error
    if (
        kind == "processed"
        and version.checksum_sha256
        and dataset_version_service.sha256_file(path) != version.checksum_sha256
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Dataset checksum mismatch; download blocked.")

    if format == "xlsx" and kind != "processed":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Excel export is available only for the processed ETL output",
        )
    log_audit(
        db,
        action="dataset.downloaded",
        resource_type="dataset",
        resource_id=dataset.id,
        actor_id=user.id,
        details={"version": version.version_label, "format": format},
    )
    db.commit()

    file_format = "XLSX" if format == "xlsx" else (
        "CSV" if kind == "processed" else str(getattr(dataset.format, "value", dataset.format)).upper()
    )
    if format == "xlsx":
        frame = pd.read_csv(path, dtype=str, keep_default_na=False)
        buffer = BytesIO()
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            frame.to_excel(writer, index=False, sheet_name="Processed")
        content = buffer.getvalue()
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    elif kind == "processed":
        content = path.read_bytes()
        media = "text/csv"
    else:
        content = path.read_bytes()
        media = {
            "CSV": "text/csv",
            "XLSX": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "JSON": "application/json",
        }.get(file_format, "application/octet-stream")
    prefix = "processed" if kind == "processed" else "original"
    filename = f"{prefix}-{dataset.title.replace(' ', '_')}_{version.version_label}.{file_format.lower()}"
    quoted = quote(filename, safe="")
    return Response(
        content=content,
        media_type=media,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"},
    )


@router.post("/", response_model=UploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_dataset(
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> UploadResponse:
    if user.role not in {UserRole.CONTRIBUTOR, UserRole.ADMINISTRATOR}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only contributors can upload datasets")
    max_bytes = settings.max_upload_bytes
    try:
        form = await request.form(max_part_size=max_bytes + 2 * 1024 * 1024, max_files=2, max_fields=10)
    except Exception as error:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Upload could not be parsed. Ensure the file is within the {max_bytes // (1024 * 1024)} MB limit.",
        ) from error

    metadata_raw = form.get("metadata")
    if not isinstance(metadata_raw, str):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Missing upload metadata")
    try:
        parsed_metadata = DatasetMetadataInput.model_validate_json(metadata_raw)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid metadata: {error}",
        ) from error

    visibility_raw = form.get("visibility")
    if visibility_raw is not None:
        if not isinstance(visibility_raw, str):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Invalid visibility value",
            )
        try:
            parsed_metadata.visibility = DatasetVisibility(visibility_raw.strip().lower())
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Visibility must be 'public' or 'private'",
            ) from error

    generated_dataset_id = form.get("generated_dataset_id")
    if not isinstance(generated_dataset_id, str) or not generated_dataset_id.strip():
        generated_dataset_id = None

    try:
        if generated_dataset_id:
            dataset, job = await run_in_threadpool(
                ingest_generated_dataset,
                db,
                settings=settings,
                user=user,
                generated_dataset_id=generated_dataset_id,
                metadata=parsed_metadata,
                request=request,
            )
            message = (
                "Generated dataset queued for the same governed ETL pipeline as direct uploads. "
                "Review every mapping suggestion, then approve and run the pipeline."
            )
        else:
            file = form.get("file")
            if not isinstance(file, UploadFile) or not file.filename:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Select a file or provide a generated dataset ID",
                )
            suffix = Path(file.filename).suffix
            temp_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                    temp_path = Path(tmp.name)
                    shutil.copyfileobj(file.file, tmp)
                size = temp_path.stat().st_size
                if size <= 0:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="The uploaded file is empty",
                    )
                if size > settings.max_upload_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"File exceeds the {settings.max_upload_bytes // (1024 * 1024)} MB limit",
                    )
                dataset, job = await run_in_threadpool(
                    create_upload,
                    db,
                    settings=settings,
                    user=user,
                    filename=file.filename or "upload",
                    content=None,
                    source_path=temp_path,
                    metadata=parsed_metadata,
                    request=request,
                )
            finally:
                if temp_path is not None:
                    temp_path.unlink(missing_ok=True)
            message = (
                "Upload accepted. The ETL job is queued; start profiling, review every mapping suggestion, "
                "then approve and run the pipeline."
            )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error

    return UploadResponse(dataset=to_summary(dataset), jobId=job.id, message=message)
