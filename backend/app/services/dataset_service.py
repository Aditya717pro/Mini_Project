from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi import HTTPException, Request, status
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, defer, selectinload

from app.core.config import Settings
from app.models.dataset import Dataset, DatasetMetadata, DatasetVersion
from app.models.enums import AccessClassification, DatasetStatus, DatasetVisibility, RequestStatus, UserRole
from app.models.user import User
from app.schemas.dataset import DatasetDeleteResponse, DatasetDetailResponse, DatasetSummary, DatasetVersionResponse
from app.services.audit_service import log_audit
from app.services.storage_service import StorageService


def iso(value: datetime | None) -> str:
    return value.isoformat() if value else ""


def get_dataset(db: Session, dataset_id: str) -> Dataset:
    dataset = db.scalar(
        select(Dataset)
        .options(
            selectinload(Dataset.owner),
            selectinload(Dataset.metadata_record),
            selectinload(Dataset.versions),
        )
        .where(Dataset.id == dataset_id)
    )
    if dataset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset not found")
    return dataset


def dataset_visibility(dataset: Dataset) -> DatasetVisibility:
    raw = getattr(dataset, "visibility", None)
    if raw is not None:
        return raw if isinstance(raw, DatasetVisibility) else DatasetVisibility(str(raw))
    return DatasetVisibility.PUBLIC if bool(getattr(dataset, "is_public", False)) else DatasetVisibility.PRIVATE


def is_effectively_public(dataset: Dataset) -> bool:
    return dataset_visibility(dataset) == DatasetVisibility.PUBLIC and dataset.status == DatasetStatus.AVAILABLE


def can_view_dataset(dataset: Dataset, user: User) -> bool:
    return dataset.owner_id == user.id or is_effectively_public(dataset)


def current_version(dataset: Dataset) -> DatasetVersion | None:
    if not dataset.versions:
        return None
    return next((version for version in dataset.versions if version.is_current), dataset.versions[-1])


def to_summary(dataset: Dataset) -> DatasetSummary:
    metadata = dataset.metadata_record
    version = current_version(dataset)
    versions = [
        DatasetVersionResponse(
            version=item.version_label,
            date=iso(item.created_at),
            note=(
                "Initial upload. Original file retained."
                if item.version_number == 1
                else "Processed version. Original and prior versions retained."
            ),
            records=item.record_count,
            checksum=item.checksum_sha256,
            status="Current" if item.is_current else "Superseded",
        )
        for item in sorted(dataset.versions, key=lambda value: value.version_number, reverse=True)
    ]
    return DatasetSummary(
        id=dataset.id,
        title=dataset.title,
        description=dataset.description,
        domain=dataset.domain,
        access=dataset.access_classification,
        status=dataset.status,
        visibility=dataset_visibility(dataset),
        isPublic=dataset_visibility(dataset) == DatasetVisibility.PUBLIC,
        owner=dataset.owner.full_name if dataset.owner else "Unknown",
        ownerId=dataset.owner_id,
        ownerOrganisation=dataset.owner.organisation if dataset.owner else "",
        format=dataset.format,
        records=dataset.record_count,
        columns=dataset.column_count,
        sizeMb=round(dataset.file_size_bytes / (1024 * 1024), 2),
        createdAt=iso(dataset.created_at),
        updatedAt=iso(dataset.updated_at),
        version=version.version_label if version else "v1.0",
        tags=metadata.keywords if metadata else [],
        ageRange=metadata.age_range if metadata else "",
        geography=metadata.geography if metadata else [],
        ethicsApproved=metadata.ethics_approved if metadata else False,
        license=metadata.license if metadata else "",
        studyDesign=metadata.study_design if metadata else "",
        collectionPeriod=metadata.collection_period if metadata else "",
        dataDictionaryAvailable=metadata.data_dictionary_available if metadata else False,
        consentScope=metadata.consent_scope if metadata else "",
        checksum=dataset.checksum_sha256,
        origin=getattr(dataset, "origin", "Original") or "Original",
        sourceGeneratedDatasetId=getattr(dataset, "source_generated_dataset_id", None),
        sourceRepositoryDatasetId=getattr(dataset, "source_repository_dataset_id", None),
        generationJobId=getattr(dataset, "generation_job_id", None),
        generationModel=getattr(dataset, "generation_model", None),
        provenance=getattr(dataset, "provenance_json", None) or {},
        missingRate=dataset.missing_rate,
        duplicateRate=dataset.duplicate_rate,
        intendedTasks=metadata.intended_tasks if metadata else [],
        labelColumn=metadata.label_column if metadata else None,
        versions=versions,
    )


def to_detail(dataset: Dataset) -> DatasetDetailResponse:
    summary = to_summary(dataset)
    version = current_version(dataset)
    return DatasetDetailResponse(**summary.model_dump(), profile=version.profile_json if version else {})


def list_datasets(
    db: Session,
    *,
    user: User,
    search: str | None = None,
    domain: str | None = None,
    access: AccessClassification | None = None,
    dataset_status: DatasetStatus | None = None,
    mine: bool = False,
    repository_only: bool = False,
) -> list[Dataset]:
    statement = (
        select(Dataset)
        .options(
            selectinload(Dataset.owner),
            selectinload(Dataset.metadata_record).options(
                defer(DatasetMetadata.additional_json),
            ),
            selectinload(Dataset.versions).options(
                defer(DatasetVersion.profile_json),
                defer(DatasetVersion.transformation_log_json),
            ),
        )
        .order_by(Dataset.created_at.desc())
    )
    if getattr(user, "id", None):
        statement = statement.where(
            or_(
                Dataset.owner_id == user.id,
                (Dataset.visibility == DatasetVisibility.PUBLIC) & (Dataset.status == DatasetStatus.AVAILABLE),
            )
        )
    else:
        statement = statement.where(
            (Dataset.visibility == DatasetVisibility.PUBLIC) & (Dataset.status == DatasetStatus.AVAILABLE)
        )
    if mine:
        statement = statement.where(Dataset.owner_id == user.id)
    if repository_only:
        statement = statement.where(Dataset.status == DatasetStatus.AVAILABLE)
    if search:
        term = f"%{search.strip()}%"
        statement = statement.where(
            or_(Dataset.title.ilike(term), Dataset.description.ilike(term), Dataset.domain.ilike(term))
        )
    if domain:
        statement = statement.where(Dataset.domain == domain)
    if access:
        statement = statement.where(Dataset.access_classification == access)
    if dataset_status:
        statement = statement.where(Dataset.status == dataset_status)
    return list(db.scalars(statement).unique())


def approve_dataset(db: Session, dataset: Dataset, admin: User, reason: str = "") -> Dataset:
    dataset.status = DatasetStatus.AVAILABLE
    dataset.approved_at = datetime.now(UTC)
    dataset.approved_by_id = admin.id
    dataset.rejection_reason = reason or None
    return dataset


def reject_dataset(db: Session, dataset: Dataset, admin: User, reason: str) -> Dataset:
    dataset.status = DatasetStatus.CHANGES_REQUESTED
    dataset.approved_at = None
    dataset.approved_by_id = None
    dataset.rejection_reason = reason
    return dataset


def has_direct_dataset_access(db: Session, dataset: Dataset, user: User) -> bool:
    from app.models.access import AccessRequest

    if user.role == UserRole.ADMINISTRATOR or dataset.owner_id == user.id:
        return True
    if dataset.access_classification == AccessClassification.OPEN:
        return True
    request = db.scalar(
        select(AccessRequest).where(
            AccessRequest.dataset_id == dataset.id,
            AccessRequest.requester_id == user.id,
            AccessRequest.status == RequestStatus.APPROVED,
        )
    )
    return request is not None


def public_download_available(dataset: Dataset) -> bool:
    version = current_version(dataset)
    return bool(
        dataset_visibility(dataset) == DatasetVisibility.PUBLIC
        and dataset.status == DatasetStatus.AVAILABLE
        and version is not None
        and version.processed_file_path
    )


def has_approved_access(db: Session, dataset: Dataset, user: User) -> bool:
    if not can_view_dataset(dataset, user):
        return False
    return has_direct_dataset_access(db, dataset, user) or public_download_available(dataset)


def can_delete_dataset(dataset: Dataset, user: User) -> bool:
    return user.role == UserRole.ADMINISTRATOR or dataset.owner_id == user.id


def delete_dataset(
    db: Session,
    *,
    dataset_id: str,
    user: User,
    settings: Settings,
    confirmation: str,
    request: Request | None = None,
) -> DatasetDeleteResponse:
    dataset = get_dataset(db, dataset_id)
    if not can_delete_dataset(dataset, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot delete this dataset")
    if confirmation != "delete":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Confirmation must be the exact lowercase word 'delete'.",
        )

    from app.models.access import AccessRequest
    from app.models.etl import ETLJob

    derived_datasets = list(
        db.scalars(select(Dataset).where(Dataset.source_repository_dataset_id == dataset.id))
    )
    for derived in derived_datasets:
        derived.source_repository_dataset_id = None

    jobs = list(db.scalars(select(ETLJob).where(ETLJob.dataset_id == dataset.id)))
    access_requests = list(db.scalars(select(AccessRequest).where(AccessRequest.dataset_id == dataset.id)))
    versions = list(dataset.versions)
    metadata = dataset.metadata_record

    storage = StorageService(settings)
    file_candidates = [(dataset.original_path, "raw")]
    for version in versions:
        file_candidates.append((version.raw_file_path, "raw"))
        file_candidates.append((version.processed_file_path, "processed"))
    files: list[Path] = []
    seen: set[Path] = set()
    for stored_path, kind in file_candidates:
        if not stored_path:
            continue
        try:
            path = storage.resolve(stored_path, kind=kind)
        except (ValueError, FileNotFoundError):
            continue
        if path not in seen:
            seen.add(path)
            files.append(path)

    log_audit(
        db,
        action="dataset.deleted",
        resource_type="dataset",
        resource_id=dataset.id,
        actor_id=user.id,
        details={
            "datasetId": dataset.id,
            "title": dataset.title,
            "versions": len(versions),
            "etlJobs": len(jobs),
            "accessRequests": len(access_requests),
            "derivedDatasetsUpdated": len(derived_datasets),
            "filesRemoved": len(files),
        },
        request=request,
    )
    db.flush()

    removed = 0
    for path in files:
        try:
            path.unlink()
            removed += 1
        except FileNotFoundError:
            continue
        except OSError as error:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Dataset file could not be deleted: {error}",
            ) from error

    for access_request in access_requests:
        db.delete(access_request)
    for job in jobs:
        db.delete(job)
    for version in versions:
        db.delete(version)
    if metadata is not None:
        db.delete(metadata)
    db.delete(dataset)
    try:
        db.commit()
    except SQLAlchemyError as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Dataset could not be deleted: {error}",
        ) from error

    return DatasetDeleteResponse(
        datasetId=dataset.id,
        deletedFiles=removed,
        message="Dataset, its versions and governance records were deleted. Audit history was retained.",
    )


def is_public_only_access(db: Session, dataset: Dataset, user: User) -> bool:
    return not has_direct_dataset_access(db, dataset, user) and public_download_available(dataset)
