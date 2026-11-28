from __future__ import annotations

from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.etl.extract import build_profile, extract_dataset
from app.etl.transform import suggest_mappings
from app.models.dataset import DatasetVersion
from app.models.enums import JobStatus
from app.models.etl import ETLJob, ETLMappingDecision
from app.services.job_service import claim_job, fail_job, log_job
from app.services.medical_column_service import filter_medical_columns
from app.services.storage_service import StorageService


def profile_job(db: Session, *, settings: Settings, job: ETLJob) -> ETLJob:
    if job.status in {JobStatus.AWAITING_REVIEW, JobStatus.APPROVED}:
        return job
    if not claim_job(
        db,
        job,
        expected={JobStatus.QUEUED},
        next_status=JobStatus.PROFILING,
        stage="extract",
        progress=20,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only queued jobs can be profiled (current status: {job.status.value})",
        )

    try:
        version = db.get(DatasetVersion, job.dataset_version_id)
        if version is None:
            raise ValueError("Dataset version not found")
        storage = StorageService(settings)
        raw_path = storage.resolve(version.raw_file_path, kind="raw")
        extracted = extract_dataset(raw_path, job.dataset.format)
        medical = filter_medical_columns(extracted.dataframe)
        if len(medical.output_columns) == 0:
            raise ValueError("No medical columns were detected after automatic privacy filtering")
        sanitized_profile = build_profile(medical.frame, extracted.profile.sheet_name)
        profile = sanitized_profile.as_dict()
        profile["medicalFilter"] = medical.summary
        suggestions = suggest_mappings([column.name for column in sanitized_profile.columns])
        job.profile_json = profile
        job.suggested_mapping_json = suggestions
        job.rows_in = sanitized_profile.row_count
        job.approved_mapping_json = medical.mapping
        for decision in db.scalars(select(ETLMappingDecision).where(ETLMappingDecision.job_id == job.id)):
            db.delete(decision)
        for item in suggestions:
            target = str(item.get("target") or "").strip() or None
            decision = ETLMappingDecision(
                job_id=job.id,
                source=str(item.get("source")),
                proposed_target=target or "",
                target=target,
                decision="Approved" if target else "Unmapped",
                confidence=float(item.get("confidence") or 0.0),
                note="Automatic medical-only review; no contributor action required.",
                decided_by_id=job.initiated_by_id,
                decided_at=datetime.now(UTC),
            )
            db.add(decision)
        job.current_stage = "review"
        job.progress = 30
        job.status = JobStatus.APPROVED
        job.approved_at = datetime.now(UTC)
        job.approved_by_id = job.initiated_by_id
        version.profile_json = profile
        log_job(
            db,
            job,
            "extract",
            f"Profiled {profile['row_count']} rows and {profile['column_count']} columns; "
            f"{len(profile['issues'])} profiling finding(s).",
            findings=profile["issues"],
        )
        log_job(
            db,
            job,
            "transform",
            "Automatic medical-only mapping decisions generated; non-medical columns were excluded.",
            suggestions=len(job.suggested_mapping_json),
            excluded=medical.summary["columnsExcluded"],
            level="WARN",
        )
        db.commit()
        db.refresh(job)
        return job
    except (ValueError, FileNotFoundError) as error:
        fail_job(db, job, error, message="Profiling failed. The original file was not modified.")
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset raw file not found on disk",
        ) from error
    except Exception as error:
        fail_job(db, job, error, message="Profiling failed. The original file was not modified.")
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Profiling failed: {error}",
        ) from error
