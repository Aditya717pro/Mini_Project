from __future__ import annotations

import json
from typing import Annotated, Any, Literal

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session, defer, selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import CurrentUser, get_app_settings, require_roles
from app.core.config import Settings
from app.db.session import get_db
from app.etl.extract import read_raw_frame
from app.etl.missing_values import (
    DEFAULT_TOKENS,
    STRATEGY_OPTIONS,
    MissingValueConfig,
    analyse_missing_values,
    apply_missing_values,
    preview_missing_values,
    validate_missing_value_config,
)
from app.etl.pdf import build_pdf
from app.etl.reports import (
    build_all_reports,
    comparison_csv,
    comparison_pdf_lines,
    comparison_report,
    data_quality_report,
    dataset_summary,
    duplicate_report,
    missing_value_report,
    transformation_history_report,
)
from app.models.enums import JobStatus, UserRole
from app.models.etl import ETLJob
from app.models.user import User
from app.schemas.etl import (
    EtlJobListItem,
    EtlJobResponse,
    EtlLogResponse,
    EtlStageResponse,
    JobDecisionInput,
    MappingApprovalInput,
    MappingDecisionInput,
    MappingSuggestionResponse,
    RunJobInput,
    RunJobResponse,
)
from app.services.audit_service import log_audit
from app.services.dataset_service import iso
from app.services.etl_service import run_etl
from app.services.job_service import retry_job
from app.services.mapping_service import approve_mappings, record_mapping_decisions
from app.services.profiling_service import profile_job
from app.services.storage_service import StorageService

router = APIRouter(prefix="/etl", tags=["etl"])


def _accessible_job(db: Session, job_id: str, user: User) -> ETLJob:
    job = db.scalar(
        select(ETLJob)
        .options(
            selectinload(ETLJob.dataset),
            selectinload(ETLJob.dataset_version),
            selectinload(ETLJob.logs),
            selectinload(ETLJob.mapping_decisions),
        )
        .where(ETLJob.id == job_id)
    )
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ETL job not found")
    if user.role != UserRole.ADMINISTRATOR and job.dataset.owner_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot view this ETL job")
    return job


def _stages(job: ETLJob, *, include_details: bool = True) -> list[EtlStageResponse]:
    states: dict[JobStatus, tuple[str, str, str, str]] = {
        JobStatus.QUEUED: ("Queued", "Queued", "Queued", "Queued"),
        JobStatus.PROFILING: ("Running", "Queued", "Queued", "Queued"),
        JobStatus.AWAITING_REVIEW: ("Completed", "Awaiting review", "Queued", "Queued"),
        JobStatus.APPROVED: ("Completed", "Completed", "Queued", "Queued"),
        JobStatus.RUNNING: ("Completed", "Running", "Queued", "Queued"),
        JobStatus.COMPLETED: ("Completed", "Completed", "Completed", "Completed"),
        JobStatus.FAILED: ("Completed", "Failed", "Queued", "Queued"),
        JobStatus.CANCELLED: ("Queued", "Queued", "Queued", "Queued"),
        JobStatus.REJECTED: ("Queued", "Queued", "Queued", "Queued"),
    }
    if include_details:
        issue_count = len((job.profile_json or {}).get("issues") or [])
        log = (job.dataset_version.transformation_log_json or {}) if job.dataset_version else {}
        report = log.get("etl_quality_report") or {}
        options = log.get("etl_options") or {}
        duplicates_removed = report.get("duplicatesRemoved", log.get("duplicates_removed", 0))
        duplicates_detected = report.get("duplicatesDetected", log.get("duplicate_count", 0))
        details = (
            f"{job.rows_in:,} rows extracted; {issue_count} profiling finding(s).",
            (
                f"{duplicates_removed} exact duplicate row(s) removed from processed output."
                if options.get("removeDuplicates")
                else f"{duplicates_detected} duplicate row(s) reported; all rows preserved."
            ),
            "Processed output published atomically; original upload retained unchanged.",
            (
                "Post-load verification checks processed output, counts, and duplicate absence."
                if options.get("removeDuplicates")
                else "Post-load verification checks processed output, counts, and preserved rows."
            ),
        )
    else:
        details = (
            f"{job.rows_in:,} rows extracted.",
            "Column mappings are governed by ETL review.",
            "Processed output is written atomically; the original upload stays unchanged.",
            "Post-load verification is recorded before publication.",
        )
    stage_states = states[job.status]
    if job.status == JobStatus.RUNNING and job.current_stage == "load":
        stage_states = ("Completed", "Completed", "Running", "Queued")
    return [
        EtlStageResponse(key=key, label=label, state=state, detail=detail)
        for key, label, state, detail in zip(
            ("extract", "transform", "load", "verify"),
            ("Extract", "Transform", "Load", "Verify"),
            stage_states,
            details,
            strict=True,
        )
    ]


def _mappings(job: ETLJob) -> list[MappingSuggestionResponse]:
    decisions = {decision.source: decision for decision in job.mapping_decisions}
    types = {
        str(column.get("name")): str(column.get("inferred_type", ""))
        for column in (job.profile_json or {}).get("columns", [])
    }
    result: list[MappingSuggestionResponse] = []
    for suggestion in job.suggested_mapping_json or []:
        source = str(suggestion.get("source", ""))
        decision = decisions.get(source)
        status_value = decision.decision if decision else str(suggestion.get("status", "Suggested"))
        if decision:
            target = decision.target if decision.decision == "Approved" else ""
        else:
            target = str(suggestion.get("target") or "")
        result.append(
            MappingSuggestionResponse(
                source=source,
                target=target,
                confidence=float(suggestion.get("confidence", 0.0)),
                status=status_value,
                note=decision.note if decision and decision.note else str(suggestion.get("note", "")),
                inferredType=types.get(source, ""),
                proposedTarget=str(suggestion.get("target") or ""),
                decision=decision.decision if decision else None,
                decidedBy=decision.decided_by.email if decision and decision.decided_by else None,
                decidedAt=iso(decision.decided_at) if decision and decision.decided_at else None,
            )
        )
    return result


def to_job_response(job: ETLJob) -> EtlJobResponse:
    summary = {}
    etl_quality_report = {}
    if job.dataset_version is not None:
        version_log = job.dataset_version.transformation_log_json or {}
        etl_quality_report = version_log.get("etl_quality_report") or {}
        summary = {
            "rowsIn": version_log.get("rows_in"),
            "rowsOut": version_log.get("rows_out"),
            "errors": version_log.get("error_counts", {}),
            "warnings": version_log.get("warning_counts", {}),
            "duplicates": version_log.get("duplicate_count"),
            "duplicatesRemoved": version_log.get("duplicates_removed"),
            "deduplicationReport": version_log.get("deduplication_report", {}),
            "etlQualityReport": etl_quality_report,
            "rowIssues": version_log.get("row_issues", []),
            "profileIssues": version_log.get("profile_issues", []),
            "preservation": version_log.get("preservation", {}),
            "etlOptions": version_log.get("etl_options", {}),
            "medicalFilter": version_log.get("medical_filter", {}),
        }
    return EtlJobResponse(
        id=job.id,
        datasetId=job.dataset_id,
        datasetTitle=job.dataset.title if job.dataset else "Unknown dataset",
        status=job.status,
        currentStage=job.current_stage,
        progress=job.progress,
        stages=_stages(job, include_details=True),
        logs=[
            EtlLogResponse(
                time=iso(log.created_at),
                level=log.level,
                stage=log.stage,
                message=log.message,
                details=log.details_json or {},
            )
            for log in sorted(job.logs, key=lambda value: value.created_at)
        ],
        startedAt=iso(job.started_at or job.created_at),
        finishedAt=iso(job.completed_at) if job.completed_at else None,
        rowsIn=job.rows_in,
        rowsOut=job.rows_out,
        mappings=_mappings(job),
        profile=job.profile_json or {},
        errorMessage=job.error_message,
        approvedAt=iso(job.approved_at) if job.approved_at else None,
        approvedBy=job.approver.email if job.approver else None,
        rejectionReason=job.rejection_reason,
        transformationSummary=summary,
        etlQualityReport=etl_quality_report,
    )


def to_job_list_item(job: ETLJob) -> EtlJobListItem:
    return EtlJobListItem(
        id=job.id,
        datasetId=job.dataset_id,
        datasetTitle=job.dataset.title if job.dataset else "Unknown dataset",
        status=job.status,
        currentStage=job.current_stage,
        progress=job.progress,
        stages=_stages(job, include_details=False),
        startedAt=iso(job.started_at or job.created_at),
        finishedAt=iso(job.completed_at) if job.completed_at else None,
        rowsIn=job.rows_in,
        rowsOut=job.rows_out,
        errorMessage=job.error_message,
        approvedAt=iso(job.approved_at) if job.approved_at else None,
        approvedBy=job.approver.email if job.approver else None,
        rejectionReason=job.rejection_reason,
    )


@router.get("/jobs", response_model=list[EtlJobListItem])
def list_jobs(
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> list[EtlJobListItem]:
    statement = select(ETLJob).options(
        selectinload(ETLJob.dataset),
        selectinload(ETLJob.approver),
        defer(ETLJob.profile_json),
        defer(ETLJob.suggested_mapping_json),
        defer(ETLJob.approved_mapping_json),
    )
    if user.role != UserRole.ADMINISTRATOR:
        statement = statement.join(ETLJob.dataset).where(ETLJob.dataset.has(owner_id=user.id))
    jobs = db.scalars(statement.order_by(ETLJob.created_at.desc())).unique()
    return [to_job_list_item(job) for job in jobs]


@router.get("/jobs/{job_id}", response_model=EtlJobResponse)
def get_job(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> EtlJobResponse:
    return to_job_response(_accessible_job(db, job_id, user))


def _job_log(job: ETLJob) -> dict[str, Any]:
    log = (job.dataset_version.transformation_log_json or {}) if job.dataset_version else {}
    if not log.get("etl_quality_report"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No ETL report is available until the job completes successfully",
        )
    return log


def _json_download(payload: dict[str, Any], filename: str) -> Response:
    body = json.dumps(payload, indent=2, default=str, ensure_ascii=False).encode("utf-8")
    return Response(
        content=body,
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def _job_report_payload(job: ETLJob) -> dict:
    log = _job_log(job)
    report = log.get("etl_quality_report") or {}
    payload = build_all_reports(log)
    return {
        "jobId": job.id,
        "datasetId": job.dataset_id,
        "datasetTitle": job.dataset.title if job.dataset else "",
        "status": job.status.value if hasattr(job.status, "value") else str(job.status),
        "originalRowCount": report.get("originalRowCount", report.get("rowsBefore")),
        "processedRowCount": report.get("processedRowCount", report.get("rowsAfter")),
        "originalColumnCount": report.get("originalColumnCount", report.get("columnsBefore")),
        "processedColumnCount": report.get("processedColumnCount", report.get("columnsAfter")),
        "missingValuesBefore": report.get("missingValuesBefore", report.get("missingBeforeByColumn")),
        "missingValuesAfter": report.get("missingValuesAfter", report.get("missingAfterByColumn")),
        "duplicateRecordsDetected": report.get("duplicateRecordsDetected", report.get("duplicatesDetected")),
        "recordsRemoved": report.get("recordsRemoved", report.get("rowsDropped")),
        "columnsRemoved": report.get("columnsRemoved", report.get("columnsDropped")),
        "dataQuality": report.get("dataQuality"),
        "validation": report.get("validation"),
        "deduplication": report.get("deduplication"),
        "normalizations": report.get("normalizations"),
        "unitConversions": report.get("unitConversions"),
        "lineage": report.get("lineage"),
        "transformationHistory": payload["transformationHistory"]["transformations"],
        "reports": {
            "datasetSummary": payload["datasetSummary"],
            "missingValueReport": payload["missingValueReport"],
            "duplicateReport": payload["duplicateReport"],
            "dataQualityReport": payload["dataQualityReport"],
            "comparisonReport": payload["comparisonReport"],
        },
        "etlQualityReport": report,
    }


@router.get("/jobs/{job_id}/report")
def download_job_quality_report(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> Response:
    job = _accessible_job(db, job_id, user)
    return _json_download(_job_report_payload(job), f"etl-quality-report-{job_id}.json")


@router.get("/jobs/{job_id}/transformation-history")
def download_job_transformation_history(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> Response:
    job = _accessible_job(db, job_id, user)
    payload = transformation_history_report(_job_log(job))
    return _json_download(
        {
            "jobId": job.id,
            "transformationHistory": payload["transformations"],
            **payload,
        },
        f"etl-transformation-history-{job_id}.json",
    )


@router.get("/jobs/{job_id}/reports/dataset-summary")
def download_dataset_summary_report(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> Response:
    job = _accessible_job(db, job_id, user)
    log = _job_log(job)
    return _json_download(
        {"jobId": job.id, **dataset_summary(log.get("etl_quality_report") or {}, log)},
        f"etl-dataset-summary-{job_id}.json",
    )


@router.get("/jobs/{job_id}/reports/missing-values")
def download_missing_value_report(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> Response:
    job = _accessible_job(db, job_id, user)
    return _json_download(
        {"jobId": job.id, **missing_value_report(_job_log(job).get("etl_quality_report") or {})},
        f"etl-missing-values-{job_id}.json",
    )


@router.get("/jobs/{job_id}/reports/duplicates")
def download_duplicate_report(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> Response:
    job = _accessible_job(db, job_id, user)
    return _json_download(
        {"jobId": job.id, **duplicate_report(_job_log(job).get("etl_quality_report") or {})},
        f"etl-duplicates-{job_id}.json",
    )


@router.get("/jobs/{job_id}/reports/data-quality")
def download_data_quality_report(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> Response:
    job = _accessible_job(db, job_id, user)
    return _json_download(
        {"jobId": job.id, **data_quality_report(_job_log(job).get("etl_quality_report") or {})},
        f"etl-data-quality-{job_id}.json",
    )


@router.get("/jobs/{job_id}/reports/comparison")
def download_comparison_report(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    format: Literal["json", "csv", "pdf"] = "json",
) -> Response:
    """Download the consolidated original-versus-processed comparison artifact."""
    job = _accessible_job(db, job_id, user)
    log = _job_log(job)
    comparison = comparison_report(log.get("etl_quality_report") or {}, log)
    if format == "csv":
        return Response(
            content=comparison_csv(comparison),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f"attachment; filename=etl-comparison-{job_id}.csv"
            },
        )
    if format == "pdf":
        return Response(
            content=build_pdf(comparison_pdf_lines(comparison)),
            media_type="application/pdf",
            headers={
                "Content-Disposition": f"attachment; filename=etl-comparison-{job_id}.pdf"
            },
        )
    return _json_download(
        {
            "jobId": job.id,
            "datasetId": job.dataset_id,
            "datasetTitle": job.dataset.title if job.dataset else "",
            **comparison,
        },
        f"etl-comparison-{job_id}.json",
    )


def _raw_frame_for_missing_values(job: ETLJob, settings: Settings) -> pd.DataFrame:
    """Read the original upload without computing a profile or mutating any file."""
    version = job.dataset_version
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Dataset version not found"
        )
    storage = StorageService(settings)
    try:
        raw_path = storage.resolve(version.raw_file_path, kind="raw")
        return read_raw_frame(raw_path, job.dataset.format)
    except (ValueError, FileNotFoundError) as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Original dataset file could not be read: {error}",
        ) from error


def _require_configurable_job(job: ETLJob) -> None:
    if job.status not in {JobStatus.AWAITING_REVIEW, JobStatus.APPROVED}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Missing-value handling can only be configured before the ETL job runs",
        )


def _analysis_response(
    job: ETLJob, frame: pd.DataFrame, config: MissingValueConfig
) -> dict[str, Any]:
    normalisation_only = MissingValueConfig(
        tokens=config.tokens,
        extra_tokens=config.extra_tokens,
        column_tokens=config.column_tokens,
        treat_empty_as_missing=config.treat_empty_as_missing,
        treat_whitespace_as_missing=config.treat_whitespace_as_missing,
    )
    result = apply_missing_values(frame, normalisation_only, enforce_approval=False)
    return {
        "jobId": job.id,
        "status": job.status.value if hasattr(job.status, "value") else str(job.status),
        "canConfigure": job.status in {JobStatus.AWAITING_REVIEW, JobStatus.APPROVED},
        "defaultTokens": list(DEFAULT_TOKENS),
        "strategyOptions": STRATEGY_OPTIONS,
        "config": config.as_dict(),
        "analysis": result.before,
        "normalisation": result.standardisation,
        "afterNormalisation": result.after_normalisation,
        "policy": (
            "Step 1: Normalize missing markers on the processed copy only. "
            "Step 2: Analyse missing values. "
            "Step 3: Handle missing values only with explicit researcher approval."
        ),
    }


@router.get("/jobs/{job_id}/missing-values")
def get_missing_value_workflow(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Return the dynamic missing-value analysis and researcher configuration options."""
    job = _accessible_job(db, job_id, user)
    pending = (job.profile_json or {}).get("pendingMissingValues")
    config = MissingValueConfig.from_dict(pending)
    last_run = None
    if job.status == JobStatus.COMPLETED:
        last_run = ((job.dataset_version.transformation_log_json or {}).get("etl_quality_report") or {}).get(
            "missingValues"
        )
        return {
            "jobId": job.id,
            "status": job.status.value,
            "canConfigure": False,
            "defaultTokens": list(DEFAULT_TOKENS),
            "strategyOptions": STRATEGY_OPTIONS,
            "config": config.as_dict(),
            "lastRun": last_run,
            "policy": (
                "Step 1: Normalize missing markers on the processed copy only. "
                "Step 2: Analyse missing values. "
                "Step 3: Handle missing values only with explicit researcher approval."
            ),
        }
    frame = _raw_frame_for_missing_values(job, settings)
    payload = _analysis_response(job, frame, config)
    payload["pendingConfig"] = config.as_dict()
    payload["lastRun"] = last_run
    return payload


@router.post("/jobs/{job_id}/missing-values/analyse")
def analyse_job_missing_values(
    job_id: str,
    payload: dict[str, Any] | None,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Recompute dynamic column-wise missing-value analysis for a proposed marker configuration."""
    job = _accessible_job(db, job_id, user)
    frame = _raw_frame_for_missing_values(job, settings)
    config = MissingValueConfig.from_dict(payload)
    return _analysis_response(job, frame, config)


@router.post("/jobs/{job_id}/missing-values/preview")
def preview_job_missing_values(
    job_id: str,
    payload: dict[str, Any] | None,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Preview the effect of a proposed handling strategy without modifying any stored file."""
    job = _accessible_job(db, job_id, user)
    frame = _raw_frame_for_missing_values(job, settings)
    config = MissingValueConfig.from_dict(payload)
    try:
        preview = preview_missing_values(frame, config)
    except ValueError as error:
        baseline = analyse_missing_values(frame, config)
        preview = {
            "strategy": config.strategy,
            "previewOnly": True,
            "canApply": False,
            "blockingIssues": [str(error)],
            "warnings": [],
            "before": baseline,
            "afterNormalisation": baseline,
            "after": baseline,
            "imputations": [],
            "summary": {
                "totalRecords": baseline["totalRecords"],
                "originalMissing": baseline["totalMissingValues"],
                "normalisedMarkers": baseline["normalisedMarkers"],
                "afterNormalisationMissing": baseline["totalMissingValues"],
                "imputedCells": 0,
                "deletedMissing": 0,
                "deletedRows": 0,
                "deletedColumns": [],
                "remainingMissing": baseline["totalMissingValues"],
                "approvalRequired": config.approval_required,
                "approvalObtained": config.approval_obtained,
                "canApply": False,
            },
        }
    preview["jobId"] = job.id
    preview["strategyOptions"] = STRATEGY_OPTIONS
    preview["config"] = config.as_dict()
    return preview


@router.post("/jobs/{job_id}/missing-values/approve")
def approve_job_missing_values(
    job_id: str,
    payload: dict[str, Any] | None,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, Any]:
    """Record an explicit, authenticated researcher approval for a handling plan."""
    job = _accessible_job(db, job_id, user)
    _require_configurable_job(job)
    frame = _raw_frame_for_missing_values(job, settings)
    config = MissingValueConfig.from_dict(payload)
    if config.approval_required:
        config = config.with_server_approval(user.email)
    try:
        validation = validate_missing_value_config(config, frame, enforce_approval=True)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Missing-value handling was not approved: {error}",
        ) from error
    if validation["blockingIssues"]:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Missing-value handling was not approved: "
            + "; ".join(validation["blockingIssues"]),
        )
    profile = dict(job.profile_json or {})
    profile["pendingMissingValues"] = config.as_dict()
    job.profile_json = profile
    flag_modified(job, "profile_json")
    log_audit(
        db,
        action="etl.missing_values_approved",
        resource_type="etl_job",
        resource_id=job.id,
        actor_id=user.id,
        details={
            "strategy": config.strategy,
            "approvedBy": config.approved_by,
            "approvedAt": config.approved_at,
            "columnImputations": sorted(config.column_imputations),
            "removeColumns": list(config.remove_columns),
            "indicatorColumns": config.indicator_columns,
            "approvalNote": config.approval_note,
        },
    )
    db.commit()
    db.refresh(job)
    preview = preview_missing_values(frame, config)
    preview["jobId"] = job.id
    preview["strategyOptions"] = STRATEGY_OPTIONS
    preview["config"] = config.as_dict()
    preview["approvalRecorded"] = True
    preview["validation"] = {
        key: value
        for key, value in validation.items()
        if key != "rules"
    }
    return preview


@router.post("/jobs/{job_id}/profile", response_model=EtlJobResponse)
def start_profiling(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> EtlJobResponse:
    job = profile_job(db, settings=settings, job=_accessible_job(db, job_id, user))
    return to_job_response(job)


@router.post("/jobs/{job_id}/mappings", response_model=EtlJobResponse)
def save_mapping_decisions(
    job_id: str,
    decisions: list[MappingDecisionInput],
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> EtlJobResponse:
    job = record_mapping_decisions(db, job=_accessible_job(db, job_id, user), decisions=decisions, actor=user)
    return to_job_response(job)


@router.post("/jobs/{job_id}/approve", response_model=EtlJobResponse)
def approve_mapping_set(
    job_id: str,
    payload: MappingApprovalInput | None,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> EtlJobResponse:
    job = approve_mappings(
        db,
        job=_accessible_job(db, job_id, user),
        actor=user,
        note=payload.note if payload else "",
    )
    return to_job_response(job)


@router.post("/jobs/{job_id}/run", response_model=RunJobResponse)
def run_job(
    job_id: str,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_app_settings)],
    payload: RunJobInput | None = None,
) -> RunJobResponse:
    job = _accessible_job(db, job_id, user)
    mapping = job.approved_mapping_json or {}
    if not mapping:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Mappings must be reviewed and approved before ETL can run",
        )
    requested_missing = (
        payload.missingValues
        if payload and payload.missingValues is not None
        else (job.profile_json or {}).get("pendingMissingValues")
    )
    from_payload = bool(payload and payload.missingValues is not None)
    missing_values: dict[str, Any] | None = None
    if requested_missing is not None:
        config = MissingValueConfig.from_dict(requested_missing)
        if config.approval_required and from_payload:
            config = config.with_server_approval(user.email)
        frame = _raw_frame_for_missing_values(job, settings)
        try:
            validation = validate_missing_value_config(config, frame, enforce_approval=True)
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Missing-value handling was not approved: {error}",
            ) from error
        if validation["blockingIssues"]:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Missing-value handling was not approved: "
                + "; ".join(validation["blockingIssues"]),
            )
        missing_values = config.as_dict()
    run_etl(
        db,
        settings=settings,
        job=job,
        actor=user,
        approved_mapping=mapping,
        research_task=payload.task if payload else None,
        missing_values=missing_values,
        request=request,
    )
    return RunJobResponse(
        jobId=job.id,
        status=JobStatus.COMPLETED.value,
        message="ETL completed; dataset is pending governance review.",
    )


@router.post("/jobs/{job_id}/retry", response_model=EtlJobResponse)
def retry_failed_job(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> EtlJobResponse:
    job = retry_job(db, _accessible_job(db, job_id, user))
    return to_job_response(job)


@router.post("/jobs/{job_id}/cancel", response_model=EtlJobResponse)
def cancel_job(
    job_id: str,
    db: Annotated[Session, Depends(get_db)],
    user: CurrentUser,
) -> EtlJobResponse:
    job = _accessible_job(db, job_id, user)
    cancellable = {
        JobStatus.QUEUED,
        JobStatus.PROFILING,
        JobStatus.AWAITING_REVIEW,
        JobStatus.APPROVED,
        JobStatus.FAILED,
    }
    if job.status not in cancellable:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Jobs in status {job.status.value} cannot be cancelled",
        )
    result = db.execute(
        update(ETLJob)
        .where(ETLJob.id == job.id, ETLJob.status.in_(cancellable))
        .values(status=JobStatus.CANCELLED, current_stage="cancelled")
    )
    if result.rowcount != 1:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Job status changed concurrently")
    log_audit(db, action="etl.cancelled", resource_type="etl_job", resource_id=job.id, actor_id=user.id)
    db.commit()
    db.refresh(job)
    return to_job_response(job)


@router.post("/jobs/{job_id}/reject", response_model=EtlJobResponse)
def reject_job(
    job_id: str,
    payload: JobDecisionInput | None,
    db: Annotated[Session, Depends(get_db)],
    user: Annotated[User, Depends(require_roles(UserRole.ADMINISTRATOR))],
) -> EtlJobResponse:
    job = _accessible_job(db, job_id, user)
    if job.status in {JobStatus.RUNNING, JobStatus.COMPLETED}:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Completed or running jobs cannot be rejected")
    job.status = JobStatus.REJECTED
    job.current_stage = "rejected"
    job.rejection_reason = payload.reason if payload else ""
    log_audit(
        db,
        action="etl.rejected",
        resource_type="etl_job",
        resource_id=job.id,
        actor_id=user.id,
        details={"reason": job.rejection_reason},
    )
    db.commit()
    db.refresh(job)
    return to_job_response(job)
