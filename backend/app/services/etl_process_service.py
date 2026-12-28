from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pandas as pd
from fastapi import HTTPException, Request, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import SessionLocal
from app.etl.missing_values import MissingValueConfig
from app.etl.progress import (
    HEARTBEAT_INTERVAL_SECONDS,
    STAGE_DEFINITIONS,
    STAGE_LABELS as PROGRESS_STAGE_LABELS,
    EtlProgressReporter,
)
from app.etl.options import EtlOptions
from app.etl.pipeline import run_pipeline
from app.models.dataset import DatasetVersion
from app.models.enums import DatasetStatus, JobStatus
from app.models.etl import ETLJobLog
from app.models.etl_process import EtlProcessJob
from app.models.user import User
from app.schemas.dataset import DatasetMetadataInput, UploadResponse
from app.schemas.etl_process import (
    EtlProcessJobListItem,
    EtlProcessJobResponse,
    EtlProcessListResponse,
    EtlProcessLogResponse,
    EtlProcessOptionsInput,
    EtlProcessPreviewResponse,
    EtlProcessReportResponse,
    EtlProcessStageResponse,
)
from app.services.audit_service import log_audit
from app.services.dataset_service import current_version, to_summary
from app.services.storage_service import StorageService
from app.services.upload_service import create_upload
from app.utils.uploads import format_for_extension, validate_upload

logger = logging.getLogger(__name__)

STALLED_PROGRESS_FAIL_SECONDS = 900
AVAILABLE_DOWNLOAD_FORMATS = ["CSV"]
STAGE_ORDER = ("extract", "transform", "load", "verify")
STAGE_LABELS = {
    "extract": "Extract",
    "transform": "Transform",
    "load": "Load",
    "verify": "Verify",
}
STAGE_DETAILS = {
    "extract": "Source file extracted and checksum verified",
    "transform": "Cleaning, validation and column preservation",
    "load": "Processed copy published atomically",
    "verify": "Post-load verification and checksum check",
}

_executor: ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()
_active_lock = threading.Lock()


@dataclass
class ActiveJob:
    reporter: EtlProgressReporter
    stop_event: threading.Event
    thread: threading.Thread
    worker_pid: int


_active_jobs: dict[str, ActiveJob] = {}


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _executor_lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="etl-process")
        return _executor


def shutdown_executor(wait: bool = True) -> None:
    global _executor
    with _executor_lock:
        executor, _executor = _executor, None
    if executor is not None:
        executor.shutdown(wait=wait)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _checksum(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _parse_iso(value: str | datetime | None) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(value)
        except (TypeError, ValueError):
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _pid_alive(pid: int | None) -> bool | None:
    if not pid or pid <= 0:
        return None
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        process_query_limited_information = 0x1000
        still_active = 259
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid)
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def _activity(job: EtlProcessJob) -> tuple[str, str | None, bool | None]:
    if job.status == "Completed":
        return "completed", "ETL Process completed.", None
    if job.status == "Failed":
        return "failed", job.error_message or "ETL Process failed.", _pid_alive(job.worker_pid)
    with _active_lock:
        active = _active_jobs.get(job.id)
    if active is not None:
        if active.thread.is_alive() and active.worker_pid == os.getpid():
            snapshot = dict(job.progress_details_json or {})
            return "active", snapshot.get("message") or "Processing dataset.", True
        return "stalled", "The ETL worker stopped responding.", False
    pid_alive = _pid_alive(job.worker_pid)
    if pid_alive is False:
        return "stalled", "The ETL worker is no longer running.", False
    updated = _parse_iso(job.progress_last_updated_at) or _parse_iso(job.started_at) or _parse_iso(job.created_at)
    age = max(0.0, (_now() - updated).total_seconds()) if updated else 0.0
    if age < 15:
        return "active", "Processing dataset.", pid_alive
    if age < 60:
        return "waiting_for_persistence", "Waiting for ETL progress update.", pid_alive
    return (
        "stalled",
        f"No ETL progress update for {int(age)} seconds; waiting for the worker to respond.",
        pid_alive,
    )


def _persist_progress(
    db: Session,
    job: EtlProcessJob,
    snapshot: dict[str, Any],
    *,
    persist: bool = True,
) -> None:
    previous_stage = job.current_stage
    if persist:
        job.current_stage = str(snapshot.get("stageKey") or job.current_stage)
        job.progress = max(0, min(99, int(round(float(snapshot.get("overallProgress") or 0)))))
        job.progress_stage_key = str(snapshot.get("stageKey") or "")
        job.progress_stage_label = str(snapshot.get("stageLabel") or "")
        job.progress_stage_status = str(snapshot.get("stageStatus") or "Running")
        job.progress_stage_started_at = _parse_iso(snapshot.get("startedAt"))
        job.progress_details_json = snapshot
        if previous_stage != job.current_stage and snapshot.get("message"):
            _append_log(job, job.current_stage, str(snapshot["message"]))
    job.progress_last_updated_at = _now()
    job.worker_pid = os.getpid()
    db.commit()


def _stage_snapshot(job: EtlProcessJob) -> dict[str, Any]:
    details = job.progress_details_json
    return details if isinstance(details, dict) else {}


def _options_as_dict(options: EtlProcessOptionsInput) -> dict[str, Any]:
    return {
        "medicalOnly": bool(options.medicalOnly),
        "removeDuplicates": bool(options.removeDuplicates),
        "deduplicateColumns": list(options.deduplicateColumns or []),
        "dropEmptyColumns": bool(options.dropEmptyColumns),
        "missingValues": options.missingValues or {"strategy": "preserve"},
    }


def _etl_options(payload: dict[str, Any]) -> EtlOptions:
    missing = payload.get("missingValues")
    return EtlOptions(
        medical_only=bool(payload.get("medicalOnly", False)),
        remove_duplicates=bool(payload.get("removeDuplicates", False)),
        deduplicate_columns=list(payload.get("deduplicateColumns") or []),
        drop_empty_columns=bool(payload.get("dropEmptyColumns", False)),
        missing_values=(
            MissingValueConfig.from_dict(missing)
            if isinstance(missing, dict)
            else MissingValueConfig()
        ),
    )


def _append_log(
    job: EtlProcessJob,
    stage: str,
    message: str,
    *,
    level: str = "INFO",
    details: dict[str, Any] | None = None,
) -> None:
    entries = list(job.logs_json or [])
    entries.append(
        {
            "time": _now().isoformat(),
            "level": level,
            "stage": stage,
            "message": message,
            "details": details or {},
        }
    )
    job.logs_json = entries


def _set_progress(
    db: Session,
    job: EtlProcessJob,
    stage: str,
    progress: int,
    message: str,
    *,
    level: str = "INFO",
    details: dict[str, Any] | None = None,
) -> None:
    job.current_stage = stage
    job.progress = max(0, min(100, int(progress)))
    _append_log(job, stage, message, level=level, details=details)
    db.commit()


def _fail_job(db: Session, job: EtlProcessJob, message: str) -> None:
    job.status = "Failed"
    job.current_stage = "failed"
    job.error_message = message[:2000]
    job.completed_at = _now()
    _append_log(job, "failed", message, level="ERROR")
    db.commit()


def _recover_stalled_job(db: Session, job: EtlProcessJob) -> bool:
    if job.status != "Processing":
        return False
    activity_state, _message, worker_alive = _activity(job)
    if activity_state != "stalled":
        return False
    updated = _parse_iso(job.progress_last_updated_at) or _parse_iso(job.started_at) or _parse_iso(job.created_at)
    age = max(0.0, (_now() - updated).total_seconds()) if updated else 0.0
    if worker_alive is not False and age < STALLED_PROGRESS_FAIL_SECONDS:
        return False
    stage = job.progress_stage_label or job.current_stage or "processing"
    reason = (
        "the background worker is no longer running"
        if worker_alive is False
        else f"no progress update for {int(age)} seconds"
    )
    message = (
        f"ETL Process stopped while {stage}: {reason}. "
        "The original uploaded file is unchanged; upload it again to retry."
    )
    logger.warning("ETL Process job %s failed: %s", job.id, message)
    _fail_job(db, job, message)
    return True


def _stages(job: EtlProcessJob) -> list[EtlProcessStageResponse]:
    snapshot = _stage_snapshot(job)
    recorded = snapshot.get("stages")
    if isinstance(recorded, list) and recorded:
        fallback = {key: label for key, label, _ in STAGE_DEFINITIONS}
        stages: list[EtlProcessStageResponse] = []
        for item in recorded:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or "")
            status = str(item.get("status") or "Queued")
            if job.status == "Completed":
                status = "Completed"
            stages.append(
                EtlProcessStageResponse(
                    key=key,
                    label=str(item.get("label") or fallback.get(key) or key),
                    state=status,
                    detail=str(item.get("message") or ""),
                )
            )
        if stages:
            return stages
    if job.status == "Completed":
        states = ("Completed", "Completed", "Completed", "Completed")
    elif job.status == "Failed":
        index = STAGE_ORDER.index(job.current_stage) if job.current_stage in STAGE_ORDER else 0
        states = tuple(
            "Failed" if position == index else ("Completed" if position < index else "Queued")
            for position in range(len(STAGE_ORDER))
        )
    else:
        index = STAGE_ORDER.index(job.current_stage) if job.current_stage in STAGE_ORDER else 0
        states = tuple(
            "Running" if position == index else ("Completed" if position < index else "Queued")
            for position in range(len(STAGE_ORDER))
        )
    return [
        EtlProcessStageResponse(
            key=key,
            label=STAGE_LABELS[key],
            state=state,
            detail=STAGE_DETAILS[key],
        )
        for key, state in zip(STAGE_ORDER, states, strict=True)
    ]


def _to_list_item(job: EtlProcessJob) -> EtlProcessJobListItem:
    snapshot = _stage_snapshot(job)
    activity_state, activity_message, worker_alive = _activity(job)
    return EtlProcessJobListItem(
        id=job.id,
        title=job.title,
        originalFilename=job.original_filename,
        fileFormat=job.file_format,
        status=job.status,
        currentStage=job.current_stage,
        progress=job.progress,
        rowsIn=job.rows_in,
        rowsOut=job.rows_out,
        columnsIn=job.columns_in,
        columnsOut=job.columns_out,
        startedAt=_iso(job.started_at or job.created_at) or "",
        finishedAt=_iso(job.completed_at),
        createdAt=_iso(job.created_at) or "",
        errorMessage=job.error_message,
        repositoryDatasetId=job.repository_dataset_id,
        availableFormats=list(AVAILABLE_DOWNLOAD_FORMATS) if job.status == "Completed" else [],
        stages=_stages(job),
        progressStageKey=job.progress_stage_key or snapshot.get("stageKey"),
        progressStageLabel=job.progress_stage_label or snapshot.get("stageLabel"),
        progressStageStatus=job.progress_stage_status or snapshot.get("stageStatus"),
        progressStageStartedAt=_iso(job.progress_stage_started_at),
        progressLastUpdatedAt=_iso(job.progress_last_updated_at),
        progressDetails=snapshot,
        activityState=activity_state,
        activityMessage=activity_message,
        workerAlive=worker_alive,
    )


def _to_response(job: EtlProcessJob) -> EtlProcessJobResponse:
    summary = dict(job.summary_json or {})
    quality = dict(summary.get("etl_quality_report") or {})
    logs = [
        EtlProcessLogResponse(
            time=str(item.get("time") or ""),
            level=str(item.get("level") or "INFO"),
            stage=str(item.get("stage") or ""),
            message=str(item.get("message") or ""),
            details=dict(item.get("details") or {}),
        )
        for item in (job.logs_json or [])
        if isinstance(item, dict)
    ]
    return EtlProcessJobResponse(
        **_to_list_item(job).model_dump(),
        checksumSha256=job.checksum_sha256,
        processedChecksumSha256=job.processed_checksum_sha256,
        options=dict(job.options_json or {}),
        logs=logs,
        summary=summary,
        etlQualityReport=quality,
    )


def _accessible_job(db: Session, job_id: str, user: User) -> EtlProcessJob:
    job = db.get(EtlProcessJob, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="ETL Process job not found")
    if job.owner_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You cannot access this ETL Process job")
    return job


def _heartbeat_loop(
    job_id: str,
    reporter: EtlProgressReporter,
    stop_event: threading.Event,
) -> None:
    while not stop_event.wait(HEARTBEAT_INTERVAL_SECONDS):
        try:
            reporter.heartbeat()
        except Exception:
            break


def _make_progress_callback(
    job_id: str,
    session_factory: Callable[[], Session],
    shared_db: Session | None = None,
) -> Callable[[dict[str, Any], bool], None]:
    def on_update(snapshot: dict[str, Any], persist: bool) -> None:
        local_db = shared_db if shared_db is not None else session_factory()
        try:
            job = local_db.get(EtlProcessJob, job_id)
            if job is not None and job.status == "Processing":
                _persist_progress(local_db, job, snapshot, persist=persist)
        except Exception:
            local_db.rollback()
        finally:
            if shared_db is None:
                local_db.close()

    return on_update


def _execute_job(
    job_id: str,
    settings: Settings,
    session_factory: Callable[[], Session],
    *,
    close_session: bool = True,
) -> None:
    db = session_factory()
    stop_event = threading.Event()
    active: ActiveJob | None = None
    reporter: EtlProgressReporter | None = None
    try:
        job = db.get(EtlProcessJob, job_id)
        if job is None or job.status != "Processing":
            return
        storage = StorageService(settings)
        reporter = EtlProgressReporter(
            job.file_size_bytes or 0,
            on_update=_make_progress_callback(job_id, session_factory, db if settings.etl_process_inline else None),
        )
        job.worker_pid = os.getpid()
        job.progress_last_updated_at = _now()
        job.progress_stage_key = "uploading"
        job.progress_stage_label = PROGRESS_STAGE_LABELS["uploading"]
        job.progress_stage_status = "Completed"
        job.progress_details_json = reporter.snapshot()
        db.commit()
        if not settings.etl_process_inline:
            heartbeat = threading.Thread(
                target=_heartbeat_loop,
                args=(job_id, reporter, stop_event),
                name=f"etl-process-heartbeat-{job_id[:8]}",
                daemon=True,
            )
            active = ActiveJob(reporter, stop_event, heartbeat, os.getpid())
            with _active_lock:
                _active_jobs[job_id] = active
            heartbeat.start()
        try:
            raw_path = storage.resolve(job.raw_file_path, kind="raw")
            options = _etl_options(dict(job.options_json or {}))
            pipeline = run_pipeline(
                raw_path=raw_path,
                file_format=job.file_format,
                approved_mapping={},
                storage=storage,
                dataset_id=job.id,
                version_id=str(uuid4()),
                source_checksum=job.checksum_sha256,
                options=options,
                reporter=reporter,
            )
            reporter.start_stage(
                "updating_database",
                message="Recording processed dataset, checksum and ETL report.",
                indeterminate=True,
            )
            processed_content = pipeline.processed_path.read_bytes()
            processed_checksum = _checksum(processed_content)
            summary = dict(pipeline.transformation_log)
            quality = dict(summary.get("etl_quality_report") or {})
            verification = dict(summary.get("load_verification") or {})
            quality["verificationPassed"] = bool(verification.get("passed"))
            quality["processedChecksumSha256"] = processed_checksum
            summary["etl_quality_report"] = quality
            job.processed_file_path = storage.relative_path(pipeline.processed_path, kind="processed")
            job.processed_checksum_sha256 = processed_checksum
            job.report_file_path = storage.relative_path(pipeline.log_path, kind="processed")
            job.rows_in = int(summary.get("rows_in") or 0)
            job.rows_out = int(summary.get("rows_out") or 0)
            job.columns_in = int(summary.get("columns_in") or 0)
            job.columns_out = int(summary.get("columns_out") or 0)
            job.summary_json = summary
            job.error_message = None
            reporter.complete_stage(
                "updating_database",
                message="Database records updated; original source file retained unchanged.",
            )
            reporter.start_stage(
                "completing",
                message="Finalising ETL Process job.",
                indeterminate=True,
            )
            _append_log(
                job,
                "complete",
                (
                    f"ETL Process completed: {job.rows_in} rows in, {job.rows_out} rows out, "
                    f"{job.columns_in} columns in, {job.columns_out} columns out. "
                    "Original file unchanged; processed copy and ETL report persisted."
                ),
                details={"processedChecksumSha256": processed_checksum},
            )
            log_audit(
                db,
                action="etl_process.completed",
                resource_type="etl_process_job",
                resource_id=job.id,
                actor_id=job.owner_id,
                details={
                    "rows_in": job.rows_in,
                    "rows_out": job.rows_out,
                    "processed_checksum": processed_checksum,
                    "verification_passed": bool(verification.get("passed")),
                },
            )
            db.commit()
            final_snapshot = reporter.finish()
            final_snapshot["overallProgress"] = 100.0
            job.status = "Completed"
            job.current_stage = "complete"
            job.progress = 100
            job.progress_stage_key = "completing"
            job.progress_stage_label = PROGRESS_STAGE_LABELS["completing"]
            job.progress_stage_status = "Completed"
            job.progress_details_json = final_snapshot
            job.completed_at = _now()
            job.error_message = None
            db.commit()
        except Exception as error:
            message = str(error) or "ETL Process failed"
            if reporter is not None:
                reporter.fail_stage(reporter.current_stage_key(), message)
            db.rollback()
            refreshed = db.get(EtlProcessJob, job_id)
            if refreshed is not None and refreshed.status == "Processing":
                _fail_job(db, refreshed, message)
    finally:
        stop_event.set()
        with _active_lock:
            _active_jobs.pop(job_id, None)
        if close_session:
            db.close()


def recover_stale_jobs(session_factory: Callable[[], Session] = SessionLocal) -> int:
    db = session_factory()
    try:
        stuck = list(db.scalars(select(EtlProcessJob).where(EtlProcessJob.status == "Processing")))
        for job in stuck:
            _fail_job(db, job, "Processing was interrupted by a service restart. Upload the file again.")
        return len(stuck)
    finally:
        db.close()


def create_job(
    db: Session,
    *,
    settings: Settings,
    user: User,
    filename: str,
    content: bytes,
    title: str | None = None,
    options: EtlProcessOptionsInput | None = None,
    request: Request | None = None,
    session_factory: Callable[[], Session] = SessionLocal,
) -> EtlProcessJob:
    if user.role not in {"Contributor", "Administrator"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only contributors can run ETL processes")
    if not content:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="The uploaded file is empty")
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds the {settings.max_upload_bytes // (1024 * 1024)} MB upload limit",
        )
    try:
        file_format = format_for_extension(filename)
        validate_upload(filename, content, settings.max_upload_bytes)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error
    checksum = _checksum(content)
    job_id = str(uuid4())
    safe_filename = Path(filename).name
    display_title = (title or Path(safe_filename).stem).strip()[:250] or "ETL Process"
    options = options or EtlProcessOptionsInput()
    options_dict = _options_as_dict(options)
    storage = StorageService(settings)
    raw_path = storage.save_raw(job_id, "v1.0", safe_filename, content)
    raw_relative_path = storage.relative_path(raw_path, kind="raw")

    job = EtlProcessJob(
        id=job_id,
        owner_id=user.id,
        title=display_title,
        original_filename=safe_filename,
        file_format=file_format,
        checksum_sha256=checksum,
        file_size_bytes=len(content),
        raw_file_path=raw_relative_path,
        status="Processing",
        current_stage="uploading",
        progress=0,
        progress_stage_key="uploading",
        progress_stage_label=PROGRESS_STAGE_LABELS["uploading"],
        progress_stage_status="Completed",
        progress_stage_started_at=_now(),
        progress_last_updated_at=_now(),
        worker_pid=os.getpid(),
        options_json=options_dict,
        started_at=_now(),
    )
    _append_log(
        job,
        "extract",
        (
            "Original file retained unchanged. Extracted "
            f"{safe_filename} ({file_format.value}, SHA-256 {checksum[:16]}...)."
        ),
        details={"fileSizeBytes": len(content), "fileFormat": file_format.value},
    )
    _append_log(
        job,
        "transform",
        "Preservation policy: all source rows, columns, order and valid values kept by default; "
        "no automatic dropping, deduplication, imputation or synthetic generation.",
        details={"options": options_dict},
    )
    db.add(job)
    log_audit(
        db,
        action="etl_process.created",
        resource_type="etl_process_job",
        resource_id=job.id,
        actor_id=user.id,
        details={"filename": safe_filename, "format": file_format.value, "checksum": checksum},
        request=request,
    )
    db.commit()
    db.refresh(job)

    if settings.etl_process_inline:
        _execute_job(job.id, settings, lambda: db, close_session=False)
        db.refresh(job)
    else:
        _get_executor().submit(_execute_job, job.id, settings, session_factory)
    return job


def list_jobs(
    db: Session,
    *,
    user: User,
    search: str = "",
    status_filter: str | None = None,
    sort: str = "newest",
    page: int = 1,
    page_size: int = 10,
) -> EtlProcessListResponse:
    statement = select(EtlProcessJob).where(EtlProcessJob.owner_id == user.id)
    if status_filter in {"Processing", "Completed", "Failed"}:
        statement = statement.where(EtlProcessJob.status == status_filter)
    term = (search or "").strip()
    if term:
        pattern = f"%{term}%"
        statement = statement.where(
            or_(EtlProcessJob.title.ilike(pattern), EtlProcessJob.original_filename.ilike(pattern))
        )
    total = len(db.scalars(statement).all())
    if sort == "oldest":
        statement = statement.order_by(EtlProcessJob.created_at.asc(), EtlProcessJob.id.asc())
    elif sort == "title":
        statement = statement.order_by(EtlProcessJob.title.asc(), EtlProcessJob.created_at.desc())
    elif sort == "rows":
        statement = statement.order_by(EtlProcessJob.rows_out.desc(), EtlProcessJob.created_at.desc())
    else:
        statement = statement.order_by(EtlProcessJob.created_at.desc(), EtlProcessJob.id.desc())
    safe_page = max(1, int(page))
    safe_size = max(1, min(50, int(page_size)))
    jobs = db.scalars(statement.offset((safe_page - 1) * safe_size).limit(safe_size)).all()
    for job in jobs:
        _recover_stalled_job(db, job)
    return EtlProcessListResponse(
        items=[_to_list_item(job) for job in jobs],
        total=total,
        page=safe_page,
        pageSize=safe_size,
    )


def get_job_detail(db: Session, job_id: str, user: User) -> EtlProcessJobResponse:
    job = _accessible_job(db, job_id, user)
    _recover_stalled_job(db, job)
    return _to_response(job)


def get_latest_job(db: Session, user: User) -> EtlProcessJobResponse | None:
    job = db.scalar(
        select(EtlProcessJob)
        .where(EtlProcessJob.owner_id == user.id)
        .order_by(EtlProcessJob.created_at.desc(), EtlProcessJob.id.desc())
        .limit(1)
    )
    if job is None:
        return None
    _recover_stalled_job(db, job)
    return _to_response(job)


def get_report(db: Session, job_id: str, user: User) -> EtlProcessReportResponse:
    job = _accessible_job(db, job_id, user)
    summary = dict(job.summary_json or {})
    return EtlProcessReportResponse(
        jobId=job.id,
        title=job.title,
        originalFilename=job.original_filename,
        fileFormat=job.file_format,
        status=job.status,
        createdAt=_iso(job.created_at) or "",
        finishedAt=_iso(job.completed_at),
        checksumSha256=job.checksum_sha256,
        processedChecksumSha256=job.processed_checksum_sha256,
        options=dict(job.options_json or {}),
        summary=summary,
        etlQualityReport=dict(summary.get("etl_quality_report") or {}),
        logs=[
            EtlProcessLogResponse(
                time=str(item.get("time") or ""),
                level=str(item.get("level") or "INFO"),
                stage=str(item.get("stage") or ""),
                message=str(item.get("message") or ""),
                details=dict(item.get("details") or {}),
            )
            for item in (job.logs_json or [])
            if isinstance(item, dict)
        ],
    )


def _resolved_processed_path(settings: Settings, job: EtlProcessJob) -> Path:
    if job.status != "Completed" or not job.processed_file_path:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Processed output is not available until ETL Process completes",
        )
    try:
        path = StorageService(settings).resolve(job.processed_file_path, kind="processed")
    except (ValueError, FileNotFoundError, OSError) as error:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Processed file not found on disk") from error
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Processed file not found on disk")
    return path


def get_preview(db: Session, settings: Settings, job_id: str, user: User, limit: int = 10) -> EtlProcessPreviewResponse:
    job = _accessible_job(db, job_id, user)
    path = _resolved_processed_path(settings, job)
    try:
        frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    except (OSError, pd.errors.ParserError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error
    safe_limit = max(1, min(100, int(limit)))
    columns = [str(column) for column in frame.columns]
    rows = [
        dict(zip(columns, [str(value) for value in row], strict=True))
        for _, row in frame.head(safe_limit).iterrows()
    ]
    return EtlProcessPreviewResponse(
        columns=columns,
        rows=rows,
        rowCount=int(len(frame)),
        columnCount=len(columns),
        truncated=len(frame) > safe_limit,
    )


def get_download(db: Session, settings: Settings, job_id: str, user: User) -> tuple[bytes, str, str]:
    job = _accessible_job(db, job_id, user)
    path = _resolved_processed_path(settings, job)
    try:
        content = path.read_bytes()
    except OSError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Processed file could not be read") from error
    if job.processed_checksum_sha256 and _checksum(content) != job.processed_checksum_sha256:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Processed file checksum mismatch")
    filename = f"{Path(job.original_filename).stem}-processed.csv"
    return content, filename, "text/csv; charset=utf-8"


def publish_to_repository(
    db: Session,
    *,
    settings: Settings,
    user: User,
    job_id: str,
    metadata: DatasetMetadataInput,
    request: Request | None = None,
) -> UploadResponse:
    job = _accessible_job(db, job_id, user)
    if job.status != "Completed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only completed ETL Process jobs can be published",
        )
    if job.repository_dataset_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Already published to repository dataset {job.repository_dataset_id}",
        )
    processed_path = _resolved_processed_path(settings, job)
    try:
        processed_content = processed_path.read_bytes()
    except OSError as error:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Processed file could not be read") from error
    if job.processed_checksum_sha256 and _checksum(processed_content) != job.processed_checksum_sha256:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Processed file checksum mismatch")

    processed_filename = f"{Path(job.original_filename).stem}-processed.csv"
    validate_upload(processed_filename, processed_content, settings.max_upload_bytes)
    provenance = {
        "ingestionPath": "etl-process",
        "etlProcessJobId": job.id,
        "sourceFilename": job.original_filename,
        "sourceChecksumSha256": job.checksum_sha256,
        "processedChecksumSha256": job.processed_checksum_sha256,
        "etlOptions": dict(job.options_json or {}),
        "storage": "independent-copy",
    }
    dataset, created_job = create_upload(
        db,
        settings=settings,
        user=user,
        filename=processed_filename,
        content=processed_content,
        metadata=metadata,
        origin="Processed",
        provenance_json=provenance,
        metadata_source="etl-process",
        request=request,
    )
    version: DatasetVersion | None = current_version(dataset)
    if version is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Repository dataset version was not created")
    storage = StorageService(settings)
    targets = storage.publish_processed_batch(
        dataset.id,
        version.id,
        [("processed.csv", processed_content, lambda path: None)],
    )
    version.processed_file_path = storage.relative_path(targets["processed.csv"], kind="processed")
    version.transformation_log_json = dict(job.summary_json or {})
    version.checksum_sha256 = job.processed_checksum_sha256 or _checksum(processed_content)
    dataset.status = DatasetStatus.PENDING_REVIEW
    dataset.record_count = job.rows_out
    dataset.column_count = job.columns_out
    quality = dict((job.summary_json or {}).get("etl_quality_report") or {})
    data_quality = dict(quality.get("dataQuality") or {})
    if isinstance(data_quality.get("missingAfterByColumn"), dict):
        total_missing = sum(
            int(item.get("missing", 0))
            for item in data_quality["missingAfterByColumn"].values()
            if isinstance(item, dict)
        )
        total_cells = max(job.rows_out * max(job.columns_out, 1), 1)
        dataset.missing_rate = round((total_missing / total_cells) * 100, 4)
    dataset.duplicate_rate = round((int(quality.get("duplicateCount") or 0) / max(job.rows_out, 1)) * 100, 4)
    created_job.status = JobStatus.COMPLETED
    created_job.current_stage = "complete"
    created_job.progress = 100
    created_job.rows_in = job.rows_in
    created_job.rows_out = job.rows_out
    created_job.completed_at = _now()
    db.add(
        ETLJobLog(
            job_id=created_job.id,
            stage="complete",
            level="INFO",
            message=(
                "Registered from completed ETL Process job without re-running transformation. "
                "The persisted processed artifact was reused and verified; dataset is pending governance review."
            ),
            details_json={"etlProcessJobId": job.id, "checksumSha256": job.processed_checksum_sha256},
        )
    )
    job.repository_dataset_id = dataset.id
    log_audit(
        db,
        action="etl_process.published_to_repository",
        resource_type="etl_process_job",
        resource_id=job.id,
        actor_id=user.id,
        details={
            "dataset_id": dataset.id,
            "etl_job_id": created_job.id,
            "checksum_sha256": job.processed_checksum_sha256,
        },
        request=request,
    )
    db.commit()
    db.refresh(dataset)
    db.refresh(job)
    return UploadResponse(
        dataset=to_summary(dataset),
        jobId=created_job.id,
        message="Processed dataset registered in My Repository without re-running ETL; awaiting governance review.",
    )
