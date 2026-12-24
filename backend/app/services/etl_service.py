from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd
from fastapi import HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.etl.missing_values import MissingValueConfig, analyse_missing_values
from app.etl.options import EtlOptions
from app.etl.pipeline import run_pipeline
from app.models.dataset import DatasetVersion
from app.models.enums import DatasetStatus, JobStatus
from app.models.etl import ETLJob
from app.models.user import User
from app.services.audit_service import log_audit
from app.services.dataset_version_service import create_processed_version
from app.services.job_service import claim_job, fail_job, log_job, set_job_progress
from app.services.storage_service import StorageService


def run_etl(
    db: Session,
    *,
    settings: Settings,
    job: ETLJob,
    actor: User,
    approved_mapping: dict[str, str | None],
    research_task: str | None = None,
    missing_values: dict[str, Any] | None = None,
    request: Request | None = None,
) -> ETLJob:
    if job.status == JobStatus.COMPLETED and job.dataset_version_id:
        return job
    if job.status != JobStatus.APPROVED or not approved_mapping:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="ETL can only run for an approved job with reviewed mappings",
        )

    dataset = job.dataset
    version = db.get(DatasetVersion, job.dataset_version_id)
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dataset version not found")
    if research_task:
        dataset.research_task = research_task.strip()

    storage = StorageService(settings)
    try:
        raw_path = storage.resolve(version.raw_file_path, kind="raw")
    except (ValueError, FileNotFoundError) as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dataset raw file not found on disk",
        ) from error

    job.approved_mapping_json = approved_mapping
    log_job(
        db,
        job,
        "transform",
        "Starting extraction, transformation and validation.",
        mappings=len([value for value in approved_mapping.values() if value]),
    )
    if not claim_job(
        db,
        job,
        expected={JobStatus.APPROVED},
        next_status=JobStatus.RUNNING,
        stage="extract",
        progress=40,
        started=True,
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="ETL job is no longer approved; it may already be running or completed",
        )

    processed_version_id = str(uuid4())
    options = EtlOptions.from_profile(job.profile_json)
    if missing_values is not None:
        config = MissingValueConfig.from_dict(missing_values)
        if config.approval_required:
            # Authoritative approval provenance comes from the authenticated researcher,
            # never from a client-supplied identity string.
            config = config.with_server_approval(actor.email)
        options = replace(options, missing_values=config)
    def report_pipeline_progress(stage: str, progress: int, message: str) -> None:
        set_job_progress(db, job, stage=stage, progress=min(progress, 70))
        log_job(db, job, stage, message)

    try:
        pipeline = run_pipeline(
            raw_path=raw_path,
            file_format=dataset.format,
            approved_mapping=approved_mapping,
            storage=storage,
            dataset_id=dataset.id,
            version_id=processed_version_id,
            source_checksum=version.checksum_sha256 or "",
            options=options,
            progress_callback=report_pipeline_progress,
        )
        set_job_progress(db, job, stage="load", progress=75)
        log_job(
            db,
            job,
            "load",
            (
                "Processed output published atomically. Original upload remains unchanged. "
                f"Missing-value strategy: {options.missing_values.as_dict()['strategyLabel']}; "
                f"{pipeline.missing_result.before['totalMissingValues']} missing value(s) detected. "
                f"Rows/columns removed by missing-value handling: "
                f"{len(pipeline.missing_result.rows_removed)}/"
                f"{len(pipeline.missing_result.columns_removed)}."
            ),
            rows_in=pipeline.transformation_log.get("rows_in", len(pipeline.extracted.dataframe)),
            rows_out=pipeline.transformation_log.get("rows_out", len(pipeline.transformed.dataframe)),
            duplicates_removed=pipeline.transformation_log.get("duplicates_removed", 0),
        )
        set_job_progress(db, job, stage="verify", progress=95)
        verification = verify_processed_output(
            pipeline=pipeline,
            processed_path=Path(pipeline.processed_path),
            storage=storage,
        )
        pipeline.transformation_log["verification"] = verification
        pipeline.transformation_log["etl_quality_report"]["verificationPassed"] = verification["passed"]
        pipeline.transformation_log["etl_quality_report"]["verification"] = verification
        log_job(
            db,
            job,
            "verify",
            "Post-load verification passed for processed output.",
            **verification,
        )
        db.add(job)
        processed_version = create_processed_version(
            db,
            settings=settings,
            dataset=dataset,
            job=job,
            actor=actor,
            pipeline=pipeline,
            version_id=processed_version_id,
            request=request,
        )
        db.flush()

        output_rows = pipeline.transformation_log.get("rows_out", len(pipeline.transformed.dataframe))
        output_cols = pipeline.transformation_log.get("columns_out", len(pipeline.transformed.dataframe.columns))
        dataset.record_count = int(output_rows)
        dataset.column_count = int(output_cols)
        dataset.missing_rate = pipeline.extracted.profile.missing_pct
        dataset.duplicate_rate = pipeline.extracted.profile.duplicate_pct
        dataset.status = DatasetStatus.PENDING_REVIEW
        dataset.approved_at = None
        dataset.approved_by_id = None

        job.dataset_version_id = processed_version.id
        job.dataset_version = processed_version
        job.status = JobStatus.COMPLETED
        job.current_stage = "complete"
        job.progress = 100
        job.rows_in = pipeline.transformation_log.get("rows_in", len(pipeline.extracted.dataframe))
        job.rows_out = pipeline.transformation_log.get("rows_out", len(pipeline.transformed.dataframe))
        job.completed_at = datetime.now(UTC)
        log_job(
            db,
            job,
            "complete",
            f"ETL completed as {processed_version.version_label}. Original and prior versions are retained; "
            "dataset is pending governance review.",
            rows_in=job.rows_in,
            rows_out=job.rows_out,
            duplicates_removed=pipeline.transformation_log.get("duplicates_removed", 0),
        )
        log_audit(
            db,
            action="etl.completed",
            resource_type="etl_job",
            resource_id=job.id,
            actor_id=actor.id,
            details={
                "dataset_id": dataset.id,
                "version_id": processed_version.id,
                "parent_version_id": version.id,
                "rows_in": job.rows_in,
                "rows_out": job.rows_out,
                "duplicates_removed": pipeline.transformation_log.get("duplicates_removed", 0),
                "verification_passed": verification.get("passed", False),
            },
            request=request,
        )
        db.commit()
        db.refresh(job)
        return job
    except Exception as exc:
        cleanup_error: Exception | None = None
        try:
            storage.discard_processed_version(dataset.id, processed_version_id)
        except Exception as error:
            cleanup_error = error
        message = "ETL failed. The original file and previous successful outputs remain available."
        if cleanup_error is not None:
            message += f" Partial processed artifacts could not be removed: {cleanup_error}"
        fail_job(db, job, exc, message=message)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"ETL processing failed: {exc}",
        ) from exc


def verify_processed_output(*, pipeline, processed_path: Path, storage: StorageService) -> dict[str, object]:
    from app.etl.duplicate_service import verify_no_exact_duplicates

    if not processed_path.exists():
        raise ValueError("Post-load verification failed: processed output file is missing")
    expected = pipeline.transformed.dataframe
    expected_columns = [str(column) for column in expected.columns]
    try:
        processed = pd.read_csv(processed_path, dtype=str, keep_default_na=False)
    except (OSError, pd.errors.ParserError) as error:
        raise ValueError(f"Post-load verification failed: processed output could not be read: {error}") from error

    internal_columns = [column for column in processed.columns if str(column).startswith("_")]
    if internal_columns:
        raise ValueError(
            f"Post-load verification failed: internal columns were written to the processed output: {internal_columns}"
        )
    if list(processed.columns) != expected_columns or len(processed) != len(expected):
        raise ValueError(
            "Post-load verification failed: processed output schema or row count does not match transformation result"
        )

    mismatches = 0
    for row_index, (_, row) in enumerate(expected.iterrows()):
        for column, value in row.items():
            expected_value = "" if value is None or pd.isna(value) else str(value)
            if str(processed.iloc[row_index][str(column)]) != expected_value:
                mismatches += 1
    if mismatches:
        raise ValueError(
            f"Post-load verification failed: {mismatches} processed value(s) "
            "differ from the transformation result"
        )

    etl_options = EtlOptions.from_dict(pipeline.transformation_log.get("etl_options") or {})
    persisted_missing = analyse_missing_values(processed, etl_options.missing_values)
    expected_missing = pipeline.missing_result.after
    if pipeline.transformation_log.get("majority_cleanup") is not None:
        expected_column_set = set(expected_columns)
        expected_missing = {
            **expected_missing,
            "totalColumns": len(expected_columns),
            "columns": [
                item
                for item in expected_missing["columns"]
                if item["column"] in expected_column_set
            ],
        }
    missing_statistics_match = (
        persisted_missing["totalMissingValues"] == expected_missing["totalMissingValues"]
        and persisted_missing["rowsWithMissing"] == expected_missing["rowsWithMissing"]
        and {
            item["column"]: item["missing"] for item in persisted_missing["columns"]
        }
        == {item["column"]: item["missing"] for item in expected_missing["columns"]}
    )
    if not missing_statistics_match:
        raise ValueError("Post-load verification failed: missing-value statistics differ from persisted output")
    duplicate_count = verify_no_exact_duplicates(processed, expected_columns)
    expected_remaining = 0 if etl_options.remove_duplicates else pipeline.transformed.duplicate_count
    if etl_options.remove_duplicates and duplicate_count:
        raise ValueError("Post-load verification failed: exact duplicates remain in processed output")
    if duplicate_count != expected_remaining:
        raise ValueError(
            "Post-load verification failed: duplicate count does not match the preservation policy"
        )
    resolved = storage.resolve(str(processed_path), kind="processed")
    checksum = sha256(processed_path.read_bytes()).hexdigest()
    return {
        "passed": True,
        "performedAt": datetime.now(UTC).isoformat(),
        "processedExists": processed_path.exists(),
        "storedPath": str(resolved),
        "checksumSha256": checksum,
        "rowCount": len(processed),
        "columnCount": len(processed.columns),
        "schemaMatches": list(processed.columns) == expected_columns,
        "rowOrderAndValuesMatch": mismatches == 0,
        "exactDuplicatesRemaining": duplicate_count,
        "expectedExactDuplicatesRemaining": expected_remaining,
        "deduplicationEnabled": etl_options.remove_duplicates,
        "medicalOnly": etl_options.medical_only,
        "missingValueStrategy": etl_options.missing_values.strategy,
        "missingStatisticsMatch": missing_statistics_match,
        "missingValuesInPersistedOutput": persisted_missing["totalMissingValues"],
        "missingValuesByColumn": {
            item["column"]: item["missing"] for item in persisted_missing["columns"]
        },
        "missingRepresentations": persisted_missing["representations"],
        "validValuesPreservedByMissingHandling": pipeline.missing_result.valid_values_preserved,
        "retainedColumnsVerified": expected_columns,
        "internalColumnsFound": internal_columns,
    }


def _verify_normalized_value(value):
    from app.etl.duplicate_service import normalize_duplicate_value

    return normalize_duplicate_value(value)
